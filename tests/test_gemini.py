"""Synthetic Gemini CLI recordings only."""
import json
import tempfile
import unittest
from pathlib import Path

from gemini import parse_gemini


SECRET = "PRIVATE_GEMINI_BODY"
META = {"sessionId": "s", "projectHash": "project", "summary": SECRET}
TOKENS = {"input": 10, "cached": 7, "tool": 3, "output": 4, "thoughts": 2, "total": 19}


def user(mid="u", ts=100):
    return {"id": mid, "type": "user", "timestamp": ts, "content": [{"text": SECRET}]}


def reply(mid="a", ts=105, **changes):
    row = {"id": mid, "type": "gemini", "timestamp": ts, "content": SECRET,
           "model": "gemini-flash", "tokens": TOKENS, "thoughts": [{"text": SECRET}]}
    return {**row, **changes}


class GeminiTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def jsonl(self, *rows, header=META, tail=""):
        path = self.root / "session-x.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in (header, *rows)) + tail)
        return parse_gemini(path)

    def test_legacy_json_accounting_and_privacy(self):
        path = self.root / "session-old.json"
        rows = [user(ts="2026-01-01T01:20:00Z"), reply(ts="2026-01-01T01:20:07.500Z")]
        original = json.dumps({**META, "messages": rows}, indent=2)
        path.write_text(original)
        result = parse_gemini(path)
        self.assertEqual(path.read_text(), original)
        self.assertNotIn(SECRET, json.dumps(result))
        self.assertEqual(result["id"], "gemini:s")
        event, = result["events"]
        self.assertEqual(event["key"], ("gemini", "s", "a"))
        self.assertEqual((event["input_tokens"], event["cached_input_tokens"],
                          event["output_tokens"], event["reasoning_output_tokens"],
                          event["total_tokens"]), (13, 7, 6, 2, 19))
        self.assertTrue(event["reasoning_known"])
        turn, = result["completed"]
        self.assertEqual((turn["turn_id"], turn["seconds"], turn["ttft_ms"]), ("u", 7.5, None))
        self.assertFalse(result["live_turns"])

    def test_latest_snapshot_and_synthetic_tool_result_stay_in_turn(self):
        tool = {"id": "tool", "args": {"query": SECRET}, "result": SECRET}
        partial = reply(tokens=None)
        call = reply(toolCalls=[tool])
        tool_result = {**user("synthetic", 110), "content": [{"functionResponse": {"response": SECRET}}]}
        final = reply("b", 120, model="gemini-pro")
        result = self.jsonl(user(), partial, call, tool_result, final, call,
                            {"$set": {"lastUpdated": "2026-01-01T07:30:00Z"}},
                            tail='{"id":"unfinished"')
        self.assertEqual([(e["turn_id"], e["model"]) for e in result["events"]],
                         [("u", "gemini-flash"), ("u", "gemini-pro")])
        self.assertEqual([c["seconds"] for c in result["completed"]], [20])
        self.assertEqual(result["malformed"], 0)
        self.assertNotIn(SECRET, json.dumps(result))

    def test_duplicate_rewind_does_not_delete_unrelated_messages(self):
        result = self.jsonl(user(), reply(), user("temp"), reply("discard"),
                            {"$rewindTo": "temp"}, {"$rewindTo": "temp"})
        self.assertEqual([e["key"][-1] for e in result["events"]], ["a"])
        self.assertEqual(len(result["completed"]), 1)

    def test_checkpoint_rewind_and_patches(self):
        result = self.jsonl(user("old"), reply("old-answer"), {"$set": {"messages": [user(), reply()]}},
                            user("temp"), reply("discard"), {"$rewindTo": "temp"},
                            reply("deleted"), reply("end", 130), user("next", 120),
                            {"$patch": {"removeIds": ["deleted"], "orderIds": ["next", "end"],
                                        "updates": [{"id": "end", "content": [{"text": SECRET}]}]}})
        self.assertEqual([e["key"][-1] for e in result["events"]], ["a", "end"])
        self.assertEqual([c["seconds"] for c in result["completed"]], [5, 10])

    def test_no_speed_for_orphans_errors_tool_only_or_bad_time(self):
        result = self.jsonl(reply("orphan", 95), user(), reply(toolCalls=[{"id": "t"}]),
                            user("u2", 110), reply("b", 115), {"type": "error", "id": "err"},
                            user("u3", 120), reply("c", 118), user("u4", 130), reply("d", 132, content=""),
                            user("u5", 140), reply("e", 145), user("u6", 150))
        self.assertEqual(len(result["events"]), 6)
        self.assertEqual([c["turn_id"] for c in result["completed"]], ["u5"])
        self.assertEqual([t["turn_id"] for t in result["live_turns"]], ["u6"])
        self.assertEqual(result["live_turns"][0]["activities"], [150])

    def test_missing_reasoning_and_invalid_usage(self):
        for bad in (None, {"output": 3}, {**TOKENS, "input": False}, {**TOKENS, "tool": -1},
                    {**TOKENS, "cached": 11}, {**TOKENS, "total": 99}, {**TOKENS, "output": 1.5}):
            with self.subTest(tokens=bad):
                result = self.jsonl(user(), reply(tokens=bad),
                                    reply("b", 110, tokens={"input": 3, "output": 2}, model=None))
                event, = result["events"]
                self.assertEqual((event["model"], event["total_tokens"]), ("unknown", 5))
                self.assertFalse(event["reasoning_known"])
                self.assertFalse(result["completed"])
                self.assertEqual(result["malformed"], 1)

    def test_corrupt_row_does_not_bridge_turns(self):
        tail = "bad\n" + "".join(json.dumps(row) + "\n" for row in
                                [reply(), user("next", 110), reply("b", 115)])
        result = self.jsonl(user(), tail=tail)
        self.assertEqual(result["malformed"], 1)
        self.assertEqual([e["turn_id"] for e in result["events"]], [None, "next"])
        self.assertEqual([c["turn_id"] for c in result["completed"]], ["next"])
        with self.assertRaises(ValueError):
            self.jsonl(user(), reply(), header={})

    def test_subagent_parent_and_redaction(self):
        result = self.jsonl(user(), reply(), {"$set": {"subagentMetadata": {
            "parentSessionId": "parent", "objective": SECRET}}}, header={**META, "kind": "subagent"})
        self.assertEqual(result["meta"]["parent_thread_id"], "gemini:parent")
        self.assertTrue(result["is_subagent"])
        self.assertNotIn(SECRET, json.dumps(result))
