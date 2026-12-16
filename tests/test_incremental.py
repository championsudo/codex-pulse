"""Synthetic regressions for bounded, incremental native rollout scans."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
from unittest.mock import patch

from test_usage import RolloutTestCase, complete, legacy, meta, modern, parse_rollout, row, tokens


def encoded(*rows):
    return b"".join(json.dumps(item).encode("utf-8") + b"\n" for item in rows)


def append(path, data):
    with path.open("ab") as stream:
        stream.write(data)


@contextmanager
def count_reads(path, before_read=None, after_read=None):
    original_open = Path.open
    sizes = []

    class MeasuredStream:
        def __init__(self, stream):
            self.stream = stream

        def __getattr__(self, name):
            return getattr(self.stream, name)

        def read(self, size):
            if before_read is not None and not sizes:
                before_read(self.stream)
            data = self.stream.read(size)
            sizes.append(len(data))
            if after_read is not None and len(sizes) == 1:
                after_read(self.stream)
            return data

    @contextmanager
    def measured_open(target, mode="r", *args, **kwargs):
        measured = target == path and mode == "rb"
        if measured and (before_read is not None or after_read is not None):
            mode = "r+b"
        with original_open(target, mode, *args, **kwargs) as stream:
            yield MeasuredStream(stream) if measured else stream

    with patch.object(Path, "open", measured_open):
        yield sizes


class IncrementalTests(RolloutTestCase):
    def setUp(self):
        super().setUp()
        self.home = self.index.home

    def scan(self, path):
        self.index.last_scan = 0
        with self.index.lock:
            self.index.scan()
        return self.index.cache[path][1]

    def assert_matches_full(self, path):
        record = self.scan(path)
        self.assertEqual(record, parse_rollout(path))
        return record

    def test_large_append_reads_only_new_rows_and_bounded_guards(self):
        padding = row("response_item", {"text": "x" * 260_000})
        path = self.write("large.jsonl", [meta(), modern("first", tokens(110, 25)), padding, padding])
        with count_reads(path) as sizes:
            self.scan(path)
        self.assertGreaterEqual(sum(sizes), path.stat().st_size)
        with count_reads(path) as sizes:
            self.scan(path)
        self.assertEqual(sizes, [])

        added = encoded(modern("second", tokens(70, 20)))
        append(path, added)
        with count_reads(path) as sizes:
            record = self.scan(path)
        self.assertLessEqual(sum(sizes), len(added) + 8192)
        self.assertEqual(record, parse_rollout(path))
        self.assertEqual([item["key"] for item in record["events"]], [("response", "first"), ("response", "second")])

    def test_partial_tail_is_replayed_from_last_lf_with_live_turn_state(self):
        path = self.write("turn.jsonl", [meta(), row("event_msg", {"type": "task_started", "turn_id": "t"}),
                                      row("turn_context", {"turn_id": "t", "model": "m"})])
        response = encoded(row("response_item", {"text": "x" * 80_000}, "2026-10-22T02:00:01Z"))
        append(path, response[:-1])
        first = self.assert_matches_full(path)
        self.assertEqual(len(first["live_turns"][0]["activities"]), 3)
        request = encoded(modern("response", tokens(15, 6), turn="t", at="2026-10-22T02:00:02Z"))
        append(path, b"\n" + request[:-10])
        second = self.assert_matches_full(path)
        self.assertEqual(second["events"], [])
        self.assertEqual(len(second["live_turns"][0]["activities"]), 4)
        append(path, request[-10:] + b'{"type":"event_msg", broken}\n'
               + encoded(complete("t", None, at="2026-10-22T02:00:05Z")))
        final = self.assert_matches_full(path)
        self.assertEqual(final["events"][0]["model"], "m")
        self.assertEqual(final["completed"][0]["seconds"], 5)
        self.assertEqual(len(final["live_turns"][0]["terminal_at"]), 1)
        self.assertEqual(final["malformed"], 1)

    def test_legacy_fork_and_reset_yield_to_first_valid_modern_row(self):
        path = self.write("fork.jsonl", [meta("fork", forked_from_id="main"),
                                      legacy(tokens(100, 10), at="2026-10-22T01:59:00Z")])
        self.assertEqual(self.assert_matches_full(path)["events"], [])
        append(path, encoded(legacy(tokens(150, 30)), legacy(tokens(150, 30))))
        self.assertEqual([event["total_tokens"] for event in self.assert_matches_full(path)["events"]], [70])
        append(path, encoded(legacy(tokens(30, 5), last=tokens(5, 3))))
        reset = self.assert_matches_full(path)
        self.assertEqual(reset["resets"], 1)
        self.assertEqual(reset["events"][-1]["total_tokens"], 8)
        append(path, encoded(modern("malformed", {"input_tokens": "unknown"}, sid="fork")))
        self.assertEqual(self.assert_matches_full(path)["resets"], 1)
        append(path, encoded(modern("context-absent", {}, sid="fork"), legacy(tokens(2, 1))))
        modern_only = self.assert_matches_full(path)
        self.assertEqual(modern_only["events"], [])
        self.assertEqual(modern_only["resets"], 0)
        self.assertEqual(modern_only["_context_unrecorded_usage"][0][1], "fork")
        append(path, encoded(modern("usable", tokens(13, 4), sid="fork")))
        self.assertEqual(self.assert_matches_full(path)["events"][0]["total_tokens"], 17)

    def test_late_metadata_reconciles_earlier_usage_and_fork_baselines(self):
        path = self.write("unidentified.jsonl", [modern(None, tokens(10, 8), sid=None), modern("unknown-input", {}, sid=None)])
        self.assertEqual(self.assert_matches_full(path)["events"][0]["thread_id"], "unidentified")
        append(path, encoded(meta("true-owner"), meta("copied-owner")))
        identified = self.assert_matches_full(path)
        self.assertEqual(identified["events"][0]["key"][1], "true-owner")
        self.assertEqual(identified["_context_unrecorded_usage"][0][1], "true-owner")

        fork = self.write("not-yet-a-fork.jsonl", [legacy(tokens(50, 20), at="2026-10-22T01:59:00Z")])
        self.assertEqual(len(self.assert_matches_full(fork)["events"]), 1)
        append(fork, encoded(meta("fork", forked_from_id="main"), legacy(tokens(55, 22))))
        self.assertEqual([event["total_tokens"] for event in self.assert_matches_full(fork)["events"]], [7])

    def test_destructive_changes_rebuild_previous_metrics(self):
        original = encoded(meta("old"), modern("old", tokens(98, 1), sid="old"))
        new = encoded(meta("new"), modern("new", tokens(44, 5), sid="new"))
        padding = encoded(row("response_item", {"text": "x" * 50_000}))
        for change in ("replace", "truncate", "same-size", "prefix-rewrite-and-grow", "boundary-rewrite-and-grow"):
            with self.subTest(change=change):
                path = self.write(change + ".jsonl", [])
                path.write_bytes(original + padding + original)
                before = path.stat()
                self.assertEqual(self.assert_matches_full(path)["id"], "old")
                if change == "replace":
                    sibling = path.with_suffix(".tmp")
                    sibling.write_bytes(new + padding + new)
                    sibling.replace(path)
                elif change == "truncate":
                    path.write_bytes(new)
                elif change == "same-size":
                    self.assertEqual(len(original), len(new))
                    path.write_bytes(new + padding + new)
                    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns - 2_000_000_000))
                elif change == "prefix-rewrite-and-grow":
                    path.write_bytes(new + padding + original + padding)
                else:
                    path.write_bytes(original + padding + new + padding)
                record = self.assert_matches_full(path)
                self.assertIn(("response", "new"), [event["key"] for event in record["events"]])
                path.unlink()
                self.snapshot()
                self.assertNotIn(path, self.index.cache)

    def test_append_during_scan_is_read_at_next_descriptor_version(self):
        path = self.write("racing.jsonl", [meta(), modern("first", tokens(20, 5))])
        initial_size = path.stat().st_size
        added = encoded(modern("second", tokens(10, 4)))

        def append_during_scan(stream):
            position = stream.tell()
            stream.seek(0, os.SEEK_END)
            stream.write(added)
            stream.seek(position)

        with count_reads(path, before_read=append_during_scan):
            first = self.scan(path)
        self.assertEqual(len(first["events"]), 1)
        self.assertEqual(self.index.cache[path][0][0], initial_size)
        self.assertEqual(len(self.assert_matches_full(path)["events"]), 2)

    def test_rewrite_after_read_cannot_fingerprint_unparsed_bytes(self):
        path = self.write("rewritten.jsonl", [meta("old"), modern("old", tokens(20, 5), sid="old")])
        replacement = encoded(meta("new"), modern("new", tokens(7, 4), sid="new"),
                              modern("added", tokens(3, 1), sid="new"))

        def rewrite_during_scan(stream):
            stream.seek(0)
            stream.truncate()
            stream.write(replacement)

        with count_reads(path, after_read=rewrite_during_scan):
            self.assertEqual(self.scan(path)["id"], "old")
        fresh = self.assert_matches_full(path)
        self.assertEqual(fresh["id"], "new")
        self.assertEqual([event["key"] for event in fresh["events"]], [("response", "new"), ("response", "added")])

    def test_path_swap_before_open_uses_the_open_file_version(self):
        path = self.write("swapped.jsonl", [meta("old")])
        self.scan(path)
        append(path, encoded(modern("old", tokens(10, 4), sid="old")))
        replacement = path.with_suffix(".tmp")
        replacement.write_bytes(encoded(meta("replacement")))
        original_open = Path.open

        def replace_then_open(target, mode="r", *args, **kwargs):
            if target == path and mode == "rb":
                replacement.replace(path)
            return original_open(target, mode, *args, **kwargs)

        with patch.object(Path, "open", replace_then_open):
            self.assertEqual(self.scan(path)["id"], "replacement")
        stat = path.stat()
        self.assertEqual(self.index.cache[path][0], (stat.st_size, stat.st_mtime_ns, stat.st_ino))
        with count_reads(path) as sizes:
            self.scan(path)
        self.assertEqual(sizes, [])
