"""Synthetic Antigravity transcript and CortexStepMetadata fixtures only."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from agy_parser import parse_antigravity, timing_db

T = 1793016000
SECRET = "PRIVATE_BODY_SENTINEL"


def varint(n):
    if n < 128:
        return bytes([n])
    return bytes([128 | (n & 127)]) + varint(n >> 7)


def field(number, value):
    if isinstance(value, int):
        return varint(number * 8) + varint(value)
    return varint(number * 8 + 2) + varint(len(value)) + value


def metadata(start, end=None, owner=b"session", thinking=3, model_id=None):
    data = field(1, field(1, T + start) + field(2, 250000000)) + field(20, field(4, owner))
    if end is not None:
        usage = (field(2, 10) + field(3, 20) + field(5, 150) + field(9, thinking)
                 + field(10, 17) + field(11, f"r{start}".encode()))
        if model_id is not None:
            usage += field(1, model_id)
        data += field(8, field(1, T + end)) + field(9, usage)
    return data


def response(idx, **kw):
    return dict({"step_index": idx, "type": "PLANNER_RESPONSE", "source": "MODEL",
                 "created_at": T + idx, "status": "DONE", "input_tokens": 10, "output_tokens": 20,
                 "cache_read_tokens": 150, "model": "test-model", "response_id": f"r{idx}",
                 "thinking": SECRET, "content": SECRET}, **kw)


USER = {"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT",
        "status": "DONE", "created_at": "2026-10-26T12:00:00Z", "content": SECRET}


class AntigravityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "brain/session/.system_generated/logs/transcript_full.jsonl"
        self.path.parent.mkdir(parents=True)
        self.db = self.root / "conversations/session.db"
        self.assertEqual(timing_db(self.path), self.db)

    def write(self, *rows):
        self.path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def database(self, rows):
        self.db.parent.mkdir()
        conn = sqlite3.connect(self.db)
        self.addCleanup(conn.close)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE steps(idx INTEGER PRIMARY KEY,step_type,status,metadata,step_payload)")
        conn.executemany("INSERT INTO steps VALUES(?,?,?,?,?)", [(*row, SECRET) for row in rows])
        conn.commit()
        return conn

    def test_wal_timing_tool_calls_reasoning_and_privacy(self):
        self.write(USER, response(1, tool_calls=[SECRET]), {"step_index": 2, "type": "GENERIC"},
                   response(3, response_id=None))
        self.database([(0, 14, 3, metadata(0)), (1, 15, 3, metadata(1, 2)), (3, 15, 3, metadata(3, 10))])
        result = parse_antigravity(self.path)
        self.assertEqual(result["id"], "antigravity:session")
        self.assertEqual([e["timestamp"] for e in result["events"]], [T + 2, T + 10])
        self.assertEqual(len(result["completed"]), 1)
        self.assertEqual(result["completed"][0]["seconds"], 9.75)
        for item in result["events"]:
            self.assertEqual(item["turn_id"], result["completed"][0]["turn_id"])
            self.assertEqual((item["input_tokens"], item["cached_input_tokens"], item["output_tokens"],
                              item["total_tokens"], item["reasoning_output_tokens"]), (160, 150, 20, 180, 3))
            self.assertTrue(item["reasoning_known"])
        self.assertNotIn(SECRET, json.dumps(result))
        self.assertEqual(result["live_turns"], [])

    def test_checkpoint_requires_unique_verified_model_id(self):
        db = self.database([(0, 14, 3, metadata(0)), (1, 15, 3, metadata(1, 2, model_id=42)),
                            (3, 23, 3, metadata(3, 4, model_id=42)), (5, 15, 3, metadata(5, 6, model_id=42))])
        plan = response(1, model="gemini-4-neon-high", tool_calls=["tool"])
        checkpoint = response(3, type="CHECKPOINT", model=None)
        self.write(USER, plan, checkpoint, response(5, model="gemini-4-neon-xhigh"))
        result = parse_antigravity(self.path)
        self.assertEqual([e["model"] for e in result["events"]], ["gemini-4-neon"] * 3)
        self.assertEqual(sum(e["output_tokens"] for e in result["events"]), 60)
        self.write(USER, plan, checkpoint, response(5, model="other"))
        self.assertEqual(parse_antigravity(self.path)["events"][1]["model"], "unknown")
        self.write(USER, plan, checkpoint)
        for code in (None, 0, 43):
            db.execute("UPDATE steps SET metadata=? WHERE idx=3", (metadata(3, 4, model_id=code),))
            db.commit()
            self.assertEqual(parse_antigravity(self.path)["events"][1]["model"], "unknown")

    def test_plain_transcript_duplicate_requests_and_errors(self):
        self.path = self.path.with_name("transcript.jsonl")
        self.write(USER, response(1), response(2, response_id="r1"), response(3, status="ERROR"),
                   response(4, status="CANCELED"), response(5, status="RUNNING"),
                   response(6, type="CHECKPOINT", model=None, response_id=None))
        result = parse_antigravity(self.path)
        self.assertEqual([e["timestamp"] for e in result["events"]], [T + 1, T + 3, T + 4, T + 6])
        self.assertEqual(result["events"][-1]["model"], "unknown")
        self.assertTrue(result["_timing_unavailable"])
        self.assertFalse(any(e["reasoning_known"] for e in result["events"]))
        self.assertEqual(result["completed"], [])
        self.assertFalse(self.db.exists())

    def test_fork_and_unreliable_turn_boundaries(self):
        self.write(USER, response(1), response(2, tool_calls=[SECRET]))
        conn = self.database([(0, 14, 3, metadata(0)), (1, 15, 3, metadata(1, 2, owner=b"source")),
                              (2, 15, 3, metadata(2, 3, thinking=12))])
        result = parse_antigravity(self.path)
        self.assertEqual(len(result["events"]), 1)
        self.assertFalse(result["events"][0]["reasoning_known"])
        self.assertEqual(result["completed"], [])
        for bad in [b"\x0a\x80", b"\x0a\xff\x02", metadata(9, 10)]:
            conn.execute("UPDATE steps SET metadata=? WHERE idx=1", (bad,))
            conn.commit()
            result = parse_antigravity(self.path)
            self.assertEqual(len(result["events"]), 2)
            self.assertEqual(result["events"][0]["timestamp"], T + 1)
            self.assertEqual(result["completed"], [])

    def test_incomplete_or_mismatched_requests_never_supply_turn_speed(self):
        self.database([(0, 14, 3, metadata(0)), (1, 15, 3, metadata(1, 2)),
                       (2, 15, 6, metadata(2, 3)), (3, 15, 3, metadata(3, 4))])
        for last in (response(2, status="CANCELED"), response(3, output_tokens=21),
                     response(3, response_id="replaced"), response(3, tool_calls=[SECRET])):
            self.write(USER, response(1, tool_calls=[SECRET]), last)
            result = parse_antigravity(self.path)
            self.assertEqual(len(result["events"]), 2)
            self.assertEqual(result["completed"], [])
            if last.get("tool_calls"):
                live, = result["live_turns"]
                self.assertEqual(live["activities"], [T + .25, T + 2, T + 4])
            else:
                self.assertEqual(result["live_turns"], [])

    def test_system_led_session_measures_only_observed_activity(self):
        self.database([(1, 15, 3, metadata(1, 2)), (3, 15, 3, metadata(3, 4))])
        system = dict(USER, type="SYSTEM_MESSAGE")
        plan = response(1, tool_calls=[SECRET])
        self.write(system, plan)
        result = parse_antigravity(self.path)
        turn, = result["live_turns"]
        self.assertTrue(turn["observed_start"])
        self.assertEqual(turn["started_at"], T + 1.25)
        self.assertEqual(turn["turn_id"], result["events"][0]["turn_id"])
        self.write(system, plan, response(3))
        result = parse_antigravity(self.path)
        self.assertFalse(result["live_turns"])
        self.assertFalse(result["completed"])

    def test_invalid_counts_or_unrecognized_schema(self):
        self.write(USER, response(1, input_tokens=True), response(2, cache_read_tokens=-1),
                   response(3, output_tokens=1.5), response(4, created_at="bad"))
        result = parse_antigravity(self.path)
        self.assertEqual(result["malformed"], 4)
        self.assertEqual(result["events"], [])
        self.write({"unsupported": SECRET})
        with self.assertRaises(ValueError):
            parse_antigravity(self.path)
