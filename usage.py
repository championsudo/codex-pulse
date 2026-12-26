"""Read-only Codex rollout analytics. No prompts or responses leave the parser."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import statistics
import sqlite3
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import cache
from pathlib import Path
from zoneinfo import ZoneInfo
from providers import PROVIDERS, identity, model_group, parse_claude, parse_opencode, parse_zcode, parse_zcode_live, paseo_links, orca_links, timestamp as stamp
from gemini import parse_gemini
from agy_parser import merge_mirrors, parse_antigravity, timing_db

FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens")
SPEED_NOTE = ("平均轮次速度 = 已完成轮次的输出 token 总和 ÷ 轮次耗时之和；合计吞吐 = 同一批轮次的输出 token 总和 ÷ 时间区间并集秒数。"
              "时间重叠只计一次、空闲间隙不计；两者均为历史统计，包含思考、工具执行和等待，不是实时速度或纯模型解码速度。"
              "token 按用量事件日期统计，速度按轮次完成日期统计，跨日期或筛选边界的轮次保留完整输出及耗时。"
              "缺少完成记录的轮次不计速度；已有完成记录但完成日期在范围外的轮次只计范围内用量。"
              "首 Token 等待取日志中的轮次级记录，不等同于每次请求的延迟。")
SCOPES = {"task": "主对话与子代理（不含自动审批）", "all": "全部线程（含自动审批）",
          "main": "仅主对话", "agent": "仅子代理", "review": "仅自动审批"}
CODEX_CLIENTS = {
    "codex_tui": "cli", "codex_cli": "cli", "codex_exec": "exec",
    "codex_desktop": "desktop", "codex_vscode": "vscode", "vscode": "vscode",
    "orca_desktop": "orca",
}


def codex_client(originator, source):
    """Keep a known client label only. Several clients share source=vscode."""
    if isinstance(originator, str):
        name = originator.strip().lower().replace("-", "_").replace(" ", "_")
        if name in CODEX_CLIENTS:
            return CODEX_CLIENTS[name]
    if source in ("cli", "exec", "desktop"):
        return source
    return None


def finite_number(value, minimum=None):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and (minimum is None or value >= minimum))


def usage(value):
    value = value if isinstance(value, dict) else {}
    result = {k: max(0, int(value.get(k, 0) or 0)) for k in FIELDS}
    # Cached and reasoning tokens are subsets, never additional tokens.
    result["total_tokens"] = result["input_tokens"] + result["output_tokens"]
    result["cached_input_tokens"] = min(result["input_tokens"], result["cached_input_tokens"])
    result["reasoning_output_tokens"] = min(result["output_tokens"], result["reasoning_output_tokens"])
    return result


def signature(value):
    return tuple(value[k] for k in FIELDS)


class _Rollout:
    """Fold each complete row into the metrics needed by the dashboard."""

    def __init__(self, path, known_meta=None):
        self.meta = {}
        self.fallback_id = path.stem
        self.known_meta = known_meta is not None
        self.set_identity(known_meta or {})
        self.model = "unknown"
        self.turn = None
        self.starts = {}
        self.live_turns = {}
        self.completed = []
        self.events = []
        self.unrecorded_context = []
        self.has_modern = False
        self.previous = usage({})
        self.malformed = 0
        self.resets = 0

    def set_identity(self, meta):
        self.sid = meta.get("id") or self.fallback_id
        self.forked_at = stamp(meta.get("timestamp")) if meta.get("forked_from_id") else None

    def activity(self, tid, ts, model=None):
        live = self.live_turns.get(tid)
        if live is not None and ts is not None:
            live["activities"].append(ts)
            if model:
                live["model_contexts"].append((ts, model))

    def append_usage(self, key, owner, tid, ts, model, counts, *, root=None, context_known=False):
        self.events.append({"key": key, "thread_id": owner, "root_id": root, "turn_id": tid, "timestamp": ts,
                            "model": model_group(model), "provider": "codex", "reasoning_known": True,
                            "_context_input_known": context_known, **counts})

    def modern(self, p, ts):
        raw_usage = p.get("usage")
        if not isinstance(raw_usage, dict):
            raise ValueError("invalid usage record")
        context_known = finite_number(raw_usage.get("input_tokens"), 0)
        counts = usage(raw_usage)
        # Even a valid empty snapshot switches formats. Malformed usage does not.
        if not self.has_modern:
            self.events.clear()
            self.resets = 0
            self.has_modern = True
        tid = p.get("turn_id") or self.turn
        owner = p.get("thread_id") or self.sid
        rid = p.get("response_id")
        key = ("response", rid) if rid else ("modern", owner, tid, ts, signature(counts))
        model = p.get("model") or self.model
        if counts["total_tokens"]:
            self.append_usage(key, owner, tid, ts, model, counts, root=p.get("session_id"), context_known=context_known)
        elif not context_known:
            self.unrecorded_context.append((key, owner, tid, ts))
        if not p.get("thread_id") or p["thread_id"] == self.meta.get("id"):
            self.activity(tid, ts, model)

    def legacy(self, info, ts):
        raw_total = info.get("total_token_usage")
        raw_last = info.get("last_token_usage")
        total = usage(raw_total) if isinstance(raw_total, dict) else None
        last = usage(raw_last) if isinstance(raw_last, dict) else None
        if self.has_modern or total is None or signature(total) == signature(self.previous):
            return
        if total["total_tokens"] < self.previous["total_tokens"]:
            self.resets += 1
            counts = last or usage({})
        else:
            counts = usage({k: max(0, total[k] - self.previous[k]) for k in FIELDS})
        self.previous = total
        # A fork can embed historical counters that only establish a baseline.
        if counts["total_tokens"] and (self.forked_at is None or ts >= self.forked_at):
            key = ("legacy", self.sid, ts, signature(total), signature(counts))
            model = info.get("model")
            self.append_usage(key, self.sid, self.turn, ts, model if isinstance(model, str) and model else self.model, counts)

    def event(self, p, ts):
        typ = p.get("type")
        if typ == "task_started":
            self.turn = p.get("turn_id") or f"legacy-{ts}"
            started = stamp(p.get("started_at"))
            self.starts[self.turn] = ts or started
            if started is None:
                started = ts
            self.live_turns[self.turn] = {"turn_id": self.turn, "started_at": started, "start_event_at": ts,
                                         "activities": [], "model_contexts": [], "terminal_at": []}
            self.activity(self.turn, ts if ts is not None else started)
        elif typ == "task_complete":
            tid = p.get("turn_id") or self.turn
            end = ts or stamp(p.get("completed_at"))
            if tid in self.live_turns:
                self.live_turns[tid]["terminal_at"].append(end or 0)
            duration = p.get("duration_ms")
            if duration is None and self.starts.get(tid) is not None and end is not None:
                duration = (end - self.starts[tid]) * 1000
            if end is not None and finite_number(duration) and duration > 0:
                seconds = duration / 1000
                interval_start = end - seconds
                if finite_number(seconds) and seconds > 0 and finite_number(interval_start) and interval_start < end:
                    ttft = p.get("time_to_first_token_ms")
                    self.completed.append({"turn_id": tid, "timestamp": end, "seconds": seconds,
                                           "interval_start": interval_start, "started_at": self.starts.get(tid),
                                           "ttft_ms": ttft if finite_number(ttft, 0) else None})
        elif typ == "turn_aborted":
            tid = p.get("turn_id") or self.turn
            if tid in self.live_turns:
                self.live_turns[tid]["terminal_at"].append(ts or 0)
        elif typ == "token_count" and ts is not None and isinstance(p.get("info"), dict):
            self.legacy(p["info"], ts)
        self.activity(p.get("turn_id") or self.turn, ts)

    def consume(self, raw):
        # Huge tool outputs and conversation text need not be deserialized.
        head = raw[:200]
        if b'"response_item"' in head:
            match = re.search(rb'^\s*\{\s*"timestamp"\s*:\s*"([^"\\]+)"', head)
            if match:
                self.activity(self.turn, stamp(match[1].decode("ascii", errors="ignore")))
            return
        if not any(x in head for x in (b'"session_meta"', b'"turn_context"', b'"token_usage_record"', b'"event_msg"', b'"item_completed"')):
            return
        try:
            e = json.loads(raw)
            if not isinstance(e, dict):
                raise ValueError("invalid rollout row")
            p = e.get("payload")
            if not isinstance(p, dict):
                raise ValueError("invalid payload")
            ts = stamp(e.get("timestamp"))
            kind = e.get("type")
            # Do not let a damaged identity become a dict key during aggregation.
            fields = ("turn_id",)
            if kind == "token_usage_record":
                fields = ("turn_id", "thread_id", "session_id", "response_id", "model")
            elif kind == "turn_context":
                fields = ("turn_id", "model")
            elif kind == "session_meta":
                fields = ("id", "parent_thread_id")
            if any(p.get(k) is not None and not isinstance(p[k], str) for k in fields):
                raise ValueError("invalid rollout identity")
            if kind == "session_meta" and not self.meta:
                self.meta = {k: p.get(k) for k in ("id", "timestamp", "source", "parent_thread_id", "forked_from_id")}
                self.meta["client"] = codex_client(p.get("originator"), p.get("source"))
                # Earlier usage may have used the fallback owner or a fork's inherited baseline.
                if not self.known_meta and (self.events or self.unrecorded_context):
                    return self.meta
                self.set_identity(self.meta)
            elif kind == "turn_context":
                self.turn = p.get("turn_id") or self.turn
                self.model = p.get("model") or self.model
                self.activity(self.turn, ts, self.model)
            elif kind == "token_usage_record":
                if ts is None:
                    raise ValueError("invalid usage timestamp")
                self.modern(p, ts)
            elif kind == "item_completed":
                self.activity(p.get("turn_id") or e.get("turn_id") or self.turn, ts)
            elif kind == "event_msg":
                self.event(p, ts)
        except (ValueError, TypeError, KeyError, OverflowError):
            self.malformed += 1

    def record(self):
        meta = {**self.meta, "provider": "codex", "native_session_id": self.sid}
        source = meta.get("source")
        return {"id": self.sid, "meta": meta, "events": self.events, "completed": self.completed,
                "live_turns": list(self.live_turns.values()), "is_subagent": isinstance(source, dict) and "subagent" in source,
                "_context_unrecorded_usage": self.unrecorded_context, "malformed": self.malformed, "resets": self.resets}


@dataclass
class _RolloutCheckpoint:
    rollout: _Rollout
    stat: os.stat_result
    offset: int
    guard: bytes


_ROLLOUT_GUARD_BYTES = 4096
_ROLLOUT_READ_BYTES = 65536


def _rollout_version(stat, *, path_lookup=False):
    ctime = stat.st_ctime_ns
    if path_lookup and os.name == "nt":
        # Windows path stat can report creation time as ctime, unlike fstat.
        ctime = getattr(stat, "st_birthtime_ns", ctime)
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, ctime


def _rollout_windows(stream, offset):
    """Read the beginning and end of the consumed range."""
    stream.seek(0)
    prefix = stream.read(min(offset, _ROLLOUT_GUARD_BYTES))
    if offset <= _ROLLOUT_GUARD_BYTES:
        return prefix, prefix
    stream.seek(offset - _ROLLOUT_GUARD_BYTES)
    return prefix, stream.read(_ROLLOUT_GUARD_BYTES)


def _rollout_guard(prefix, boundary):
    guard = hashlib.blake2b(prefix, digest_size=16)
    guard.update(boundary)
    return guard.digest()


def _read_rollout_lines(stream, rollout, offset, end, prefix=b"", boundary=b""):
    stream.seek(offset)
    partial = bytearray()
    recent = boundary
    while offset < end:
        chunk = stream.read(min(end - offset, _ROLLOUT_READ_BYTES))
        if not chunk:
            raise OSError("Rollout truncated while reading")
        offset += len(chunk)
        prefix += chunk[:_ROLLOUT_GUARD_BYTES - len(prefix)]
        prior = recent
        recent = (prior + chunk[-_ROLLOUT_GUARD_BYTES:])[-_ROLLOUT_GUARD_BYTES:]
        lines = chunk.split(b"\n")
        if len(lines) == 1:
            partial.extend(chunk)
            continue
        # Derive the fingerprint from the bytes we actually parse. A separate
        # read after parsing could see bytes from a concurrent rewrite instead.
        complete = len(chunk) - len(lines[-1])
        boundary = (prior + chunk[max(0, complete - _ROLLOUT_GUARD_BYTES):complete])[-_ROLLOUT_GUARD_BYTES:]
        if partial:
            partial.extend(lines[0])
            lines[0] = partial
        for raw in lines[:-1]:
            late_meta = rollout.consume(raw)
            if late_meta is not None:
                return None, None, late_meta
        partial = bytearray(lines[-1])
    offset -= len(partial)
    return offset, _rollout_guard(prefix[:offset], boundary), None


def _read_rollout(path, previous=None):
    with path.open("rb", buffering=0) as stream:
        stat = os.fstat(stream.fileno())
        resume = None
        if (previous and stat.st_dev == previous.stat.st_dev and stat.st_ino == previous.stat.st_ino
                and stat.st_size > previous.stat.st_size):
            prefix, boundary = _rollout_windows(stream, previous.offset)
            if _rollout_guard(prefix, boundary) == previous.guard:
                resume = previous.offset
        if resume is None:
            rollout = _Rollout(path)
            offset, guard, late_meta = _read_rollout_lines(stream, rollout, 0, stat.st_size)
        else:
            rollout = previous.rollout
            offset, guard, late_meta = _read_rollout_lines(stream, rollout, resume, stat.st_size, prefix, boundary)
        if late_meta is not None:
            rollout = _Rollout(path, late_meta)
            offset, guard, _ = _read_rollout_lines(stream, rollout, 0, stat.st_size)
            if rollout.meta != late_meta:
                raise OSError("Rollout metadata changed while reading")
        after = os.fstat(stream.fileno())
        if _rollout_version(after) != _rollout_version(stat):
            if after.st_size <= stat.st_size or (
                resume is not None and _rollout_guard(*_rollout_windows(stream, resume)) != previous.guard
            ):
                raise OSError("Rollout changed while reading")
        return _RolloutCheckpoint(rollout, stat, offset, guard)


def parse_rollout(path):
    """Keep only metadata, usage and timing. Tolerate a live, incomplete tail."""
    return _read_rollout(Path(path)).rollout.record()


def blank():
    return {**usage({}), "request_count": 0, "active_seconds": 0.0,
            "speed_output_tokens": 0, "speed_samples": 0, "reasoning_known_requests": 0, "reasoning_unknown_requests": 0,
            "_intervals": [], "_ttfts": [], "_observed": set(), "_excluded": set(), "_mixed": set(), "_outside": set()}


def add(target, event):
    for k in FIELDS:
        target[k] += event[k]
    target["request_count"] += 1
    target["reasoning_known_requests" if event.get("reasoning_known", True) else "reasoning_unknown_requests"] += 1


def union_seconds(intervals):
    """Wall time covered by at least one completed turn; gaps do not count."""
    total = 0.0; current_start = None; current_end = None
    for start, end in sorted(intervals):
        if current_start is None:
            current_start, current_end = start, end
        elif start <= current_end:
            current_end = max(current_end, end)
        else:
            total += current_end - current_start
            current_start, current_end = start, end
    if current_start is not None:
        total += current_end - current_start
    return total


def add_speed(target, completion, output):
    target["active_seconds"] += completion["seconds"]
    target["speed_output_tokens"] += output
    target["speed_samples"] += 1
    target["_intervals"].append((completion["interval_start"], completion["timestamp"]))
    if completion["ttft_ms"] is not None:
        target["_ttfts"].append(completion["ttft_ms"])


def merge(target, source):
    for field in (*FIELDS, "request_count", "active_seconds", "speed_output_tokens", "speed_samples", "reasoning_known_requests", "reasoning_unknown_requests"):
        target[field] += source[field]
    for field in ("_intervals", "_ttfts"):
        target[field].extend(source[field])
    for field in ("_observed", "_excluded", "_mixed", "_outside"):
        target[field].update(source[field])


def finish(target, turn_limit=100):
    target["reasoning_coverage"] = ("partial" if target["reasoning_unknown_requests"] else "full") if target["reasoning_known_requests"] else "none"
    target["uncached_input_tokens"] = target["input_tokens"] - target["cached_input_tokens"]
    target["cache_hit_rate"] = round(target["cached_input_tokens"] / target["input_tokens"] * 100, 2) if target["input_tokens"] else 0
    wall = union_seconds(target.pop("_intervals"))
    target["average_turn_tps"] = round(target["speed_output_tokens"] / target["active_seconds"], 2) if target["active_seconds"] else None
    target["output_tps"] = target["average_turn_tps"]  # v1 compatibility
    target["combined_tps"] = round(target["speed_output_tokens"] / wall, 2) if wall else None
    target["parallelism"] = round(target["active_seconds"] / wall, 3) if wall else None
    target["active_wall_seconds"] = round(wall, 3)
    target["active_seconds"] = round(target["active_seconds"], 3)
    ttfts = target.pop("_ttfts")
    target["ttft_median_ms"] = round(statistics.median(ttfts), 2) if ttfts else None
    target["ttft_samples"] = len(ttfts)
    target["observed_turn_count"] = len(target.pop("_observed"))
    target["excluded_turn_count"] = len(target.pop("_excluded"))
    target["mixed_model_excluded_turn_count"] = len(target.pop("_mixed"))
    target["outside_range_turn_count"] = len(target.pop("_outside"))
    if "_turns" in target:
        turns = sorted(target.pop("_turns"), key=lambda t: (t["completed_at"], t["thread_id"], str(t["id"])), reverse=True)
        target["turns_total"] = len(turns)
        target["turns"] = turns if turn_limit is None else turns[:turn_limit]
    return target


def calculate_speed_factors(completions, turns, now_ts, in_range, scope_matches, provider_for, origin_for, provider, origin, model):
    # Integrate the number of observed completed turns over all half-open intervals.
    edges = defaultdict(int)
    pool = [c for c in completions.values() if c["timestamp"] <= now_ts]
    for c in pool:
        edges[c["interval_start"]] += 1
        edges[c["timestamp"]] -= 1
    # Convert the existing float endpoints to exact integer ticks.  This avoids
    # cancellation in prefix differences and preserves even short overlaps.
    ratios = {point: float(point).as_integer_ratio() for point in edges}
    scale = max((denominator for _, denominator in ratios.values()), default=1)
    ticks = {point: numerator * (scale // denominator) for point, (numerator, denominator) in ratios.items()}
    area = {}; count = 0; integral = 0; previous = None
    for point, change in sorted(edges.items()):
        tick = ticks[point]
        if previous is not None: integral += count * (tick - previous)
        area[point] = integral; count += change; previous = tick
    concurrent_bins = [("solo", "单独（1）"), ("1_2", "大于1、小于2"), ("2_4", "2至小于4"), ("4_plus", "4及以上")]
    context_bins = [("0_32k", "0–<32k"), ("32_128k", "32k–<128k"), ("128_256k", "128k–<256k"), ("256k_plus", "256k及以上")]
    groups = {}; mixed = unknown = context_unknown = 0
    for key, c in completions.items():
        sid, _ = key
        if c["timestamp"] > now_ts or not in_range(c["timestamp"]) or not scope_matches(sid): continue
        if provider != "all" and provider_for(sid) != provider: continue
        if origin != "all" and origin_for(sid) != origin: continue
        turn = turns.get(key)
        if not turn or (model != "all" and model not in turn["models"]): continue
        if len(turn["models"]) != 1:
            mixed += 1; continue
        name = next(iter(turn["models"]))
        if not name or name == "unknown":
            unknown += 1; continue
        group = groups.setdefault((provider_for(sid), name), {"samples": 0, "context_known_samples": 0,
            "concurrency": [[] for _ in concurrent_bins], "context": [[] for _ in context_bins]})
        group["samples"] += 1
        tps = turn["output"] / c["seconds"]
        sample = (tps, c["ttft_ms"])
        overlap = area[c["timestamp"]] - area[c["interval_start"]]
        width = ticks[c["timestamp"]] - ticks[c["interval_start"]]
        index = 0 if overlap == width else 1 if overlap < 2 * width else 2 if overlap < 4 * width else 3
        group["concurrency"][index].append(sample)
        if turn["context_known"]:
            peak = turn["context_peak"]
            index = 0 if peak < 32000 else 1 if peak < 128000 else 2 if peak < 256000 else 3
            group["context"][index].append(sample); group["context_known_samples"] += 1
        else: context_unknown += 1
    def rows(bins, buckets):
        medians = [statistics.median(t for t, _ in bucket) if bucket else None for bucket in buckets]
        base = medians[0]
        result = []
        for (key, label), bucket, median in zip(bins, buckets, medians):
            ttfts = [v for _, v in bucket if v is not None]
            delta = round((median - base) / base * 100, 2) if len(buckets[0]) >= 5 and len(bucket) >= 5 and base > 0 else None
            result.append({"key": key, "label": label, "samples": len(bucket),
                "median_tps": round(median, 2) if median is not None else None, "baseline_delta_pct": delta,
                "ttft_median_ms": round(statistics.median(ttfts), 2) if ttfts else None, "ttft_samples": len(ttfts)})
        return result
    result = []
    for (provider_name, model_name), group in groups.items():
        result.append({"provider": provider_name, "model": model_name, "samples": group["samples"],
            "context_known_samples": group["context_known_samples"],
            "concurrency": rows(concurrent_bins, group["concurrency"]), "context": rows(context_bins, group["context"])})
    return {"min_comparison_samples": 5, "concurrency_pool_samples": len(pool),
            "eligible_samples": sum(row["samples"] for row in result), "excluded_mixed_model_samples": mixed,
            "excluded_unknown_model_samples": unknown, "context_unknown_samples": context_unknown, "groups": result}


class UsageIndex:
    def __init__(self, home, tz="Asia/Shanghai", *, paseo_home=None, claude_home=None, opencode_home=None, opencode_db=None, zcode_home=None, zcode_db=None, gemini_home=None, orca_home=None):
        self.home = Path(home).expanduser().resolve()
        self.tz = ZoneInfo(tz)
        self.paseo_home = Path(paseo_home or os.environ.get("PASEO_HOME") or Path.home() / ".paseo").expanduser().resolve()
        self.claude_home = Path(claude_home or os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser().resolve()
        self.opencode_home = Path(opencode_home or Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "opencode").expanduser().resolve()
        self.opencode_db = Path(opencode_db).expanduser().resolve() if opencode_db else self.opencode_home / "opencode.db"
        self.zcode_home = Path(zcode_home or Path.home() / ".zcode").expanduser().resolve()
        self.zcode_db = Path(zcode_db).expanduser().resolve() if zcode_db else self.zcode_home / "cli" / "db" / "db.sqlite"
        self.zcode_log_dir = (self.zcode_db.parent.parent / "log" if self.zcode_db.parent.name == "db" and self.zcode_db.parent.parent.name == "cli" else None) if zcode_db else self.zcode_home / "cli" / "log"
        # Keep isolated imports isolated when a custom Codex root is supplied.
        default_home = self.home == Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
        self.gemini_home = Path(gemini_home).expanduser().resolve() if gemini_home else (Path.home() / ".gemini" if default_home else None)
        config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config").expanduser().resolve()
        self.orca_home = Path(orca_home).expanduser().resolve() if orca_home else (config_home / "orca" if default_home else None)
        self.orca_associations = {}
        self.paseo_associations = {}
        self.cache = {}
        self.rollout_checkpoints = {}
        self.zcode_live_cache = {}
        self.lock = threading.Lock()
        self.last_scan = 0
        self.scan_warnings = []

    def scan(self):
        if time.monotonic() - self.last_scan < 1:
            return
        files = []; warnings = []
        try:
            for folder in ("sessions", "archived_sessions"):
                base = self.home / folder
                if base.exists(): files.extend((path, "codex") for path in base.rglob("*.jsonl"))
            base = self.claude_home / "projects"
            if base.exists(): files.extend((path, "claude") for path in base.rglob("*.jsonl"))
        except OSError:
            warnings.append("部分代理日志目录无法读取。")
        self.orca_associations = {}
        orca_files = set()
        if self.orca_home:
            self.orca_associations, notices = orca_links(self.orca_home)
            warnings.extend(notices)
        try:
            brains = []
            if self.gemini_home:
                tmp = self.gemini_home / "tmp"
                for path in tmp.glob("*/chats/session-*.json"):
                    if not path.with_suffix(".jsonl").is_file():
                        files.append((path, "gemini"))
                for pattern in ("*/chats/session-*.jsonl", "*/chats/*/*.jsonl"):
                    files.extend((path, "gemini") for path in tmp.glob(pattern))
                brains.append((self.gemini_home / "antigravity" / "brain", False))
            if self.orca_home:
                router = self.orca_home.parent / "orca-claude" / "router"
                for path in router.glob("*/projects/**/*.jsonl"):
                    files.append((path, "claude"))
                    orca_files.add(path)
                brains.extend((path, True) for path in (self.orca_home / "agy-sessions").glob("*/brain"))
            for brain, via_orca in brains:
                for logs in sorted(brain.glob("*/.system_generated/logs")):
                    path = logs / "transcript_full.jsonl"
                    if not path.is_file():
                        path = logs / "transcript.jsonl"
                    if path.is_file():
                        files.append((path, "antigravity"))
                        if via_orca:
                            orca_files.add(path)
        except OSError:
            warnings.append("部分 Gemini CLI、Antigravity 或 Orca IDE 日志目录无法读取。")
        present = set()
        parsers = {"claude": parse_claude, "gemini": parse_gemini, "antigravity": parse_antigravity}
        for path, provider in files:
            present.add(path)
            try:
                stat = path.stat()
                version = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
                if provider == "antigravity":
                    db = timing_db(path)
                    for source in (db, Path(str(db) + "-wal")):
                        try:
                            info = source.stat()
                            version += (info.st_size, info.st_mtime_ns, info.st_ino)
                        except FileNotFoundError:
                            version += (None,)
                if provider == "codex":
                    previous = self.rollout_checkpoints.get(path)
                    if (previous is None or _rollout_version(stat, path_lookup=True)
                            != _rollout_version(previous.stat, path_lookup=True)):
                        checkpoint = _read_rollout(path, previous)
                        self.rollout_checkpoints[path] = checkpoint
                        stat = checkpoint.stat
                        self.cache[path] = ((stat.st_size, stat.st_mtime_ns, stat.st_ino), checkpoint.rollout.record())
                elif path not in self.cache or self.cache[path][0] != version:
                    self.cache[path] = (version, parsers[provider](path))
                if path in orca_files:
                    self.orca_associations.setdefault((provider, self.cache[path][1]["meta"]["native_session_id"]), None)
            except (OSError, ValueError, TypeError) as exc:
                self.cache.pop(path, None)
                self.rollout_checkpoints.pop(path, None)
                warnings.append(f"有代理日志无法读取（{type(exc).__name__}），统计可能不完整。")
        self.cache = {p: v for p, v in self.cache.items() if p in present}
        self.rollout_checkpoints = {p: v for p, v in self.rollout_checkpoints.items() if p in present}
        # Reopen read-only every scan so WAL updates and replacements remain visible.
        if self.opencode_db.exists():
            records, notices = parse_opencode(self.opencode_db); warnings.extend(notices)
            for i, rec in enumerate(records): self.cache[("opencode", i)] = (None, rec)
        if self.zcode_db.exists():
            records, notices = parse_zcode(self.zcode_db); warnings.extend(notices)
            for i, rec in enumerate(records): self.cache[("zcode", i)] = (None, rec)
        self.paseo_associations, notices = paseo_links(self.paseo_home); warnings.extend(notices)
        if any(record.get("_timing_unavailable") for record in self.records()):
            warnings.append("部分 Antigravity 请求缺少匹配的步骤信息，按创建时间统计用量，不计历史速度，分支历史可能重复。")
        self.scan_warnings = list(dict.fromkeys(warnings))
        self.last_scan = time.monotonic()

    def records(self):
        records = []
        mirrors = defaultdict(list)
        for _, record in self.cache.values():
            if record["meta"].get("provider") == "antigravity":
                mirrors[record["id"]].append(record)
            else:
                records.append(record)
        records.extend(merge_mirrors(copies) for copies in mirrors.values())
        return records

    def linked_title(self, sid, provider):
        # A retained child can refer to a parent whose log is no longer present.
        native = sid if provider == "codex" else sid.removeprefix(provider + ":")
        key = (provider, native)
        return self.paseo_associations.get(key, {}).get("title") or self.orca_associations.get(key)

    def record_context(self, records, metadata):
        meta = {r["id"]: r for r in records}
        parents = {}; roots = {}
        for owning_only in (True, False):
            for r in records:
                for event in r["events"]:
                    owner = event["thread_id"]; candidate = event.get("root_id")
                    if candidate and candidate != owner and (not owning_only or owner == r["id"]): roots.setdefault(owner, candidate)
        for sid, r in meta.items():
            m = r["meta"]; source = m.get("source") or {}; sub = source.get("subagent") if isinstance(source, dict) else None
            spawn = sub.get("thread_spawn") if isinstance(sub, dict) else None
            parent = m.get("parent_thread_id") or (spawn.get("parent_thread_id") if isinstance(spawn, dict) else None)
            if not parent:
                parent = roots.get(sid)
            if isinstance(parent, str) and parent and parent != sid: parents[sid] = parent
        for sid, parent in roots.items(): parents.setdefault(sid, parent)
        def root_for(sid):
            current = sid; seen = set()
            while current not in seen:
                seen.add(current)
                if current not in parents: return current
                current = parents[current]
            return sid
        def provider_for(sid): return meta.get(sid, {}).get("meta", {}).get("provider", "codex")
        @cache
        def origin_for(sid):
            current = sid; seen = set()
            client = "other"
            while current not in seen:
                seen.add(current); m = meta.get(current, {}).get("meta", {})
                provider = m.get("provider", provider_for(sid)); native = m.get("native_session_id", current.removeprefix(provider + ":") if provider != "codex" else current)
                if (provider, native) in self.paseo_associations: return "paseo"
                if (provider, native) in self.orca_associations: return "orca"
                # A parent identifies the interface that started a subagent.
                # An actual association anywhere in the chain still takes priority.
                if provider == "codex":
                    client = m.get("client") or metadata.get(current, {}).get("client") or client
                if current not in parents: break
                current = parents[current]
            return client
        return meta, root_for, provider_for, origin_for

    @staticmethod
    def validate_sources(provider, origin):
        if provider not in {"all", *PROVIDERS}: raise ValueError("代理工具筛选无效")
        if origin not in {"all", "paseo", "other", *CODEX_CLIENTS.values()}: raise ValueError("会话来源筛选无效")

    def metadata(self):
        result = {}
        # Metadata only: never select first_user_message, preview, auth, or config.
        databases = sorted(self.home.glob("state_*.sqlite"), key=lambda p: int(p.stem.split('_')[-1]) if p.stem.split('_')[-1].isdigit() else 0, reverse=True)
        for path in databases[:1]:
            conn = None
            try:
                conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)
                columns = {r[1] for r in conn.execute("PRAGMA table_info(threads)")}
                if "id" not in columns:
                    continue
                selected = [c for c in ("id", "title", "model", "agent_path", "agent_nickname", "archived",
                                        "originator", "source") if c in columns]
                for row in conn.execute("SELECT " + ",".join(selected) + " FROM threads"):
                    d = dict(zip(selected, row))
                    d["client"] = codex_client(d.pop("originator", None), d.pop("source", None))
                    result[d["id"]] = d
            except sqlite3.Error:
                pass
            finally:
                if conn:
                    conn.close()
        # The app's short sidebar titles supersede SQLite's original prompt title.
        latest_titles = {}
        index_path = self.home / "session_index.jsonl"
        if index_path.exists():
            try:
                with index_path.open("rb") as stream:
                    for line in stream:
                        try:
                            record = json.loads(line)
                            sid = record.get("id"); title = record.get("thread_name")
                            updated = stamp(record.get("updated_at"))
                            if isinstance(sid, str) and isinstance(title, str) and title.strip() and updated is not None:
                                if sid not in latest_titles or updated >= latest_titles[sid][0]:
                                    latest_titles[sid] = (updated, title.strip())
                        except (ValueError, TypeError, AttributeError):
                            continue
                for sid, (_, title) in latest_titles.items():
                    result.setdefault(sid, {"id": sid})["title"] = title
            except OSError:
                pass
        return result

    def snapshot(self, days="7", now=None, scope="task", model="all", start=None, end=None, turn_limit=100, provider="all", origin="all"):
        self.validate_sources(provider, origin)
        if days not in ("1", "3", "7", "30", "90", "all", "custom"):
            raise ValueError("日期范围必须为 1、3、7、30、90、all 或 custom")
        self.validate_sources(provider, origin)
        if scope not in SCOPES:
            raise ValueError("统计范围必须为 task、all、main、agent 或 review")
        if not isinstance(model, str) or not model or len(model) > 200:
            raise ValueError("模型筛选无效")
        model = model_group(model)
        now = now or datetime.now(timezone.utc)
        today = now.astimezone(self.tz).date()
        if days == "custom":
            try:
                if not all(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) for value in (start, end)):
                    raise ValueError
                start_date = date.fromisoformat(start); end_date = date.fromisoformat(end)
            except ValueError:
                raise ValueError("自定义日期需填写 YYYY-MM-DD 格式的开始和结束日期") from None
            if start_date > end_date:
                raise ValueError("开始日期不能晚于结束日期")
            if end_date > today:
                raise ValueError("自定义日期不能晚于今天")
            if (end_date - start_date).days >= 366:
                raise ValueError("自定义日期最多支持 366 天")
        else:
            start_date = end_date = None
        with self.lock:
            self.scan()
            return self.aggregate(days, now, scope, model, start_date, end_date, turn_limit, provider, origin)

    def terminal_turns(self):
        """Read only status keys; old inProgress rows are not proof of activity."""
        result = set()
        paths = sorted(self.home.glob("thread_history_*.sqlite"),
                       key=lambda p: int(p.stem.split("_")[-1]) if p.stem.split("_")[-1].isdigit() else 0,
                       reverse=True)
        for path in paths[:1]:
            conn = None
            try:
                conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)
                columns = {row[1] for row in conn.execute("PRAGMA table_info(thread_turns)")}
                if {"thread_id", "turn_id", "status"} <= columns:
                    result.update(conn.execute("SELECT thread_id,turn_id FROM thread_turns "
                                               "WHERE status IN ('completed','failed','interrupted')"))
            except sqlite3.Error:
                pass
            finally:
                if conn:
                    conn.close()
        return result

    def live_snapshot(self, scope="task", model="all", now=None, provider="all", origin="all"):
        """Recent unclosed turns, using completed-response usage as live samples.

        A fresh log is evidence of recent activity, not a guaranteed process
        heartbeat. Missing endings age into uncertain, then hidden stale state.
        """
        self.validate_sources(provider, origin)
        if scope not in SCOPES:
            raise ValueError("统计范围必须为 task、all、main、agent 或 review")
        if not isinstance(model, str) or not model or len(model) > 200:
            raise ValueError("模型筛选无效")
        model = model_group(model)
        with self.lock:
            self.scan()
            now = now or datetime.now(timezone.utc)
            now_ts = now.timestamp()
            records = self.records()
            zcode_records = {record["id"]: record for record in records if record["meta"].get("provider") == "zcode"}
            for log_record in parse_zcode_live(self.zcode_log_dir, now, self.zcode_live_cache) if self.zcode_log_dir else []:
                original = zcode_records.get(log_record["id"])
                if original is None:
                    records.append(log_record)
                else:
                    merged = {**original, "live_turns": log_record["live_turns"]}
                    for turn in merged["live_turns"]:
                        for tid, ended in original.get("_terminal_turns", []):
                            if turn["turn_id"] == tid:
                                turn["terminal_at"].append(ended if ended is not None else 0)
                    records[records.index(original)] = merged
            metadata = self.metadata()
            terminal = self.terminal_turns()
            warnings = list(self.scan_warnings)

            # Only a thread's own ledger proves live output; copied parent
            # histories in forks must never make the new thread look active.
            meta = {}; events = defaultdict(list); seen = set(); latest = {}; parsed_terminal = set()
            for record in records:
                sid = record["id"]
                meta[sid] = record
                created = stamp(record["meta"].get("timestamp"))
                for event in record["events"]:
                    if event["thread_id"] != sid or event["timestamp"] > now_ts or event["key"] in seen:
                        continue
                    if created is not None and event["timestamp"] < created:
                        continue
                    seen.add(event["key"])
                    events[sid].append(event)
                for turn in record.get("live_turns", []):
                    if any(ended <= now_ts for ended in turn["terminal_at"]):
                        parsed_terminal.add((sid, turn["turn_id"]))
                    started = turn["started_at"]
                    start_event = turn.get("start_event_at")
                    identity_time = start_event if start_event is not None else started
                    if started is None or started > now_ts or (identity_time is not None and identity_time > now_ts):
                        continue
                    if created is not None and identity_time is not None and identity_time < created:
                        continue
                    previous = latest.get(sid)
                    if previous is None or started >= previous["started_at"]:
                        latest[sid] = turn
            _, root_for, provider_for, origin_for = self.record_context(records, metadata)

            def short_title(sid, category=None, provider=None):
                info = metadata.get(sid, {})
                record_meta = meta.get(sid, {}).get("meta", {})
                provider = provider or provider_for(sid)
                title = self.linked_title(sid, provider) or ((info.get("agent_path") or info.get("agent_nickname")) if category == "agent" else None)
                title = title or info.get("title") or record_meta.get("title") or f"对话 {sid.removeprefix(provider + ':')[:8]}"
                title = " ".join(str(title).split())
                return title if len(title) <= 120 else title[:119] + "…"

            # Short exchanges may finish entirely between two 10-second polls.
            # Keep them separate from active counts and use their final duration.
            recent = []
            for sid, rec in meta.items():
                tool = provider_for(sid)
                if tool not in {"gemini", "antigravity"} or provider not in {"all", tool}:
                    continue
                if origin != "all" and origin_for(sid) != origin:
                    continue
                category = "agent" if rec.get("is_subagent") or root_for(sid) != sid else "main"
                if scope not in ("all", "task", category):
                    continue
                for done in rec["completed"] + rec.get("_observed_completions", []):
                    if not 0 <= now_ts - done["timestamp"] < 60:
                        continue
                    samples = [e for e in events[sid] if e["turn_id"] == done["turn_id"]]
                    models = sorted({e["model"] for e in samples})
                    if not samples or (model != "all" and models != [model]):
                        continue
                    output = sum(e["output_tokens"] for e in samples)
                    recent.append({"provider": tool, "origin": origin_for(sid),
                        "observed_start": done.get("observed_start", False),
                        "title": short_title(sid, category), "model": ", ".join(models),
                        "completed_at": datetime.fromtimestamp(done["timestamp"], self.tz).isoformat(),
                        "output_tokens": output, "seconds": round(done["seconds"], 3),
                        "average_tps": round(output / done["seconds"], 2)})
            recent.sort(key=lambda row: row["completed_at"], reverse=True)
            rows = []; stale_count = 0; pending_model_count = 0
            for sid, turn in latest.items():
                if (provider != "all" and provider_for(sid) != provider) or (origin != "all" and origin_for(sid) != origin): continue
                tid = turn["turn_id"]
                if (sid, tid) in terminal or (sid, tid) in parsed_terminal:
                    continue
                started = turn["started_at"]
                ledger = [event for event in events[sid] if event["turn_id"] == tid and event["timestamp"] >= started]
                contexts = [(ts, name) for ts, name in turn["model_contexts"] if ts <= now_ts]
                # Later contexts win when their timestamps tie with task_started.
                current_model = max(enumerate(contexts), key=lambda item: (item[1][0], item[0]))[1][1] if contexts else metadata.get(sid, {}).get("model") or "unknown"
                current_model = model_group(current_model)
                models = {event["model"] for event in ledger}
                if contexts and current_model != "unknown":
                    models.add(current_model)
                if not models:
                    models.add(current_model)
                record = meta.get(sid, {})
                source = record.get("meta", {}).get("source")
                subsource = source.get("subagent") if isinstance(source, dict) else None
                rid = root_for(sid)
                if "codex-auto-review" in models or (isinstance(subsource, dict) and subsource.get("other") == "guardian"):
                    category = "review"
                else:
                    category = "agent" if rid != sid or record.get("is_subagent", False) else "main"
                if not (scope == "all" or (scope == "task" and category != "review") or scope == category):
                    continue
                activities = [ts for ts in turn["activities"] if started <= ts <= now_ts]
                last_activity = max([started, *activities, *(event["timestamp"] for event in ledger)])
                age = max(0.0, now_ts - last_activity)
                if model != "all" and model not in models:
                    if not ledger and models == {"unknown"} and age <= 300:
                        pending_model_count += 1
                    continue
                if age > 86400:
                    stale_count += 1
                    continue
                status = "active" if age <= 300 else "uncertain"
                matched = ledger if model == "all" else [event for event in ledger if event["model"] == model]
                elapsed = max(0.0, now_ts - started)
                window = min(60.0, elapsed)
                output = sum(event["output_tokens"] for event in matched)
                # The ledger already includes the start of this turn. Only the
                # 60-second cutoff is exclusive, even with coarse timestamps.
                cutoff = now_ts - 60
                rolling_output = sum(e["output_tokens"] for e in matched if e["timestamp"] > cutoff)
                if any(e.get("_creation_time_only") and e["timestamp"] <= cutoff and e["output_tokens"]
                       for e in matched):
                    # A response started before the cutoff but may have finished inside it.
                    rolling_output = None
                mixed = len(models) > 1
                can_measure = bool(matched) and status == "active"
                average = output / elapsed if can_measure and elapsed > 0 and not (mixed and model != "all") else None
                rolling = rolling_output / window if can_measure and window > 0 and rolling_output is not None else None
                last_usage = max((event["timestamp"] for event in matched), default=None)
                iso = lambda ts: datetime.fromtimestamp(ts, self.tz).isoformat()
                rows.append({"thread_id": sid, "turn_id": tid, "root_id": rid, "provider": provider_for(sid), "origin": origin_for(sid),
                    "title": short_title(sid, category), "root_title": short_title(rid, provider=provider_for(sid)), "category": category,
                    "model": ", ".join(sorted(models)) if model == "all" else model, "models": sorted(models),
                    **({"observed_start": True} if turn.get("observed_start") else {}),
                    "status": status, "started_at": iso(started), "last_activity_at": iso(last_activity),
                    "last_usage_at": iso(last_usage) if last_usage is not None else None,
                    "elapsed_seconds": round(elapsed, 3), "activity_age_seconds": round(age, 3),
                    "output_tokens": output, "reasoning_output_tokens": sum(e["reasoning_output_tokens"] for e in matched), "request_count": len(matched),
                    "reasoning_known_requests": sum(e.get("reasoning_known", True) for e in matched), "reasoning_unknown_requests": sum(not e.get("reasoning_known", True) for e in matched),
                    "reasoning_coverage": "full" if matched and all(e.get("reasoning_known", True) for e in matched) else "partial" if any(e.get("reasoning_known", True) for e in matched) else "none",
                    "average_tps": round(average, 2) if average is not None else None,
                    "rolling_tps": round(rolling, 2) if rolling is not None else None,
                    "rolling_output_tokens": rolling_output, "window_seconds": round(window, 3), "mixed_model": mixed})
            rows.sort(key=lambda row: (row["status"] != "active", -stamp(row["last_activity_at"]), row["thread_id"]))
            if any(record["malformed"] for record in records):
                warnings.append("部分日志行无法解析，实时统计可能不完整。")
            return {"generated_at": now.astimezone(self.tz).isoformat(), "timezone": str(self.tz),
                "poll_seconds": 10, "window_seconds": 60, "fresh_seconds": 300,
                "filters": {"scope": scope, "model": model, "provider": provider, "origin": origin},
                "active_count": sum(row["status"] == "active" for row in rows),
                "uncertain_count": sum(row["status"] == "uncertain" for row in rows),
                "pending_model_count": pending_model_count,
                "stale_count": stale_count, "recent": recent, "threads": rows, "warnings": warnings}

    def aggregate(self, days, now=None, scope="task", model="all", start=None, end=None, turn_limit=100, provider="all", origin="all"):
        now = now or datetime.now(timezone.utc)
        today = now.astimezone(self.tz).date()
        records = self.records()
        metadata = self.metadata()
        meta = {}; seen = set(); events = []; turns = {}; completions = {}
        # Prefer the owning file over its copied history, then recover orphaned copies.
        for record in records:
            meta[record["id"]] = record
            for event in record["events"]:
                if event["thread_id"] == record["id"] and event["key"] not in seen:
                    seen.add(event["key"]); events.append(event)
            for completion in record["completed"]:
                completions[(record["id"], completion["turn_id"])] = completion
        for record in records:
            for event in record["events"]:
                if event["key"] not in seen:
                    seen.add(event["key"]); events.append(event)
        events = [event for event in events if event["timestamp"] <= now.timestamp()]
        _, root_for, provider_for, origin_for = self.record_context(records, metadata)

        # Count the deduplicated local ledger before applying any saved filters.
        midnight = datetime.combine(today, datetime.min.time(), self.tz).timestamp()
        today_all = today_all_cached = 0
        thread_models = defaultdict(set)
        for event in events:
            thread_models[event["thread_id"]].add(event["model"])
            if event["timestamp"] >= midnight:
                today_all += event["total_tokens"]
                today_all_cached += event["cached_input_tokens"]
        def category_for(sid):
            source = meta.get(sid, {}).get("meta", {}).get("source")
            subsource = source.get("subagent") if isinstance(source, dict) else None
            if "codex-auto-review" in thread_models[sid] or (isinstance(subsource, dict) and subsource.get("other") == "guardian"):
                return "review"
            return "agent" if root_for(sid) != sid or meta.get(sid, {}).get("is_subagent", False) else "main"
        categories = {event["thread_id"]: category_for(event["thread_id"]) for event in events}
        def scope_matches(sid):
            category = categories.get(sid, "main")
            return scope == "all" or (scope == "task" and category != "review") or scope == category
        scoped_events = [event for event in events if scope_matches(event["thread_id"])
            and (provider == "all" or provider_for(event["thread_id"]) == provider)
            and (origin == "all" or origin_for(event["thread_id"]) == origin)]
        available_models = {event["model"] for event in scoped_events}
        matched_events = [event for event in scoped_events if model == "all" or event["model"] == model]
        coverage_dates = [datetime.fromtimestamp(event["timestamp"], self.tz).date() for event in matched_events]
        if days == "all":
            # The independent trend picker must see the full history of other models.
            first = min((e["timestamp"] for e in scoped_events), default=now.timestamp())
            start_date = datetime.fromtimestamp(first, self.tz).date()
        else:
            start_date = start if days == "custom" else today - timedelta(days=int(days) - 1)
        end_date = end if days == "custom" else today
        def in_range(timestamp):
            return start_date <= datetime.fromtimestamp(timestamp, self.tz).date() <= end_date
        summary = blank(); sessions = {}; daily = {}; models = {}
        speed_all = {}; speed_models = defaultdict(dict)
        hourly = [{"hour": hour, **usage({}), "request_count": 0} for hour in range(24)]
        local_now = now.astimezone(self.tz)
        monday = today - timedelta(days=today.weekday())
        def local_boundary(value):
            # Round-trip normalizes local times skipped by a daylight-saving transition.
            candidate = value.replace(tzinfo=self.tz, fold=0)
            return datetime.fromtimestamp(candidate.timestamp(), self.tz)
        current_start = local_boundary(datetime.combine(monday, datetime.min.time()))
        previous_start = local_boundary(datetime.combine(monday - timedelta(days=7), datetime.min.time()))
        previous_end = local_boundary(local_now.replace(tzinfo=None) - timedelta(days=7))
        windows = [(current_start, local_now, blank()), (previous_start, previous_end, blank())]
        def week_target(timestamp):
            return next((target for lower, upper, target in windows
                         if lower.timestamp() <= timestamp <= upper.timestamp()), None)
        def ensure_session(sid, timestamp, model_name):
            if sid in sessions:
                session = sessions[sid]
                session["first_seen"] = min(session["first_seen"], timestamp)
                session["last_seen"] = max(session["last_seen"], timestamp)
                return session
            info = metadata.get(sid, {}); record = meta.get(sid, {}); session_meta = record.get("meta", {})
            sessions[sid] = {"id": sid, "provider": provider_for(sid), "origin": origin_for(sid), "title": self.linked_title(sid, provider_for(sid)) or info.get("title") or session_meta.get("title") or f"对话 {session_meta.get('native_session_id', sid)[:8]}",
                "model": info.get("model") or model_name, "models": set(),
                "first_seen": timestamp, "last_seen": timestamp,
                "is_subagent": record.get("is_subagent", False), "parent_id": session_meta.get("parent_thread_id"),
                "archived": bool(info.get("archived")), "category": categories.get(sid, "main") + "_tokens",
                "_turns": [], **blank()}
            return sessions[sid]
        def ensure_model(model_name):
            if model_name not in models:
                models[model_name] = {"model": model_name, **blank()}
            return models[model_name]
        for i in range(max(0, (end_date - start_date).days + 1)):
            day = str(start_date + timedelta(days=i))
            daily[day] = {"date": day, **blank(), "_sessions": set()}
        # Complete turn output is assembled before applying dates or model filters.
        for event in scoped_events:
            key = (event["thread_id"], event["turn_id"])
            turn = turns.setdefault(key, {"output": 0, "models": set(), "known": 0, "unknown": 0, "context_known": True, "context_peak": 0})
            turn["output"] += event["output_tokens"]
            turn["context_known"] &= event.get("_context_input_known", True)
            turn["context_peak"] = max(turn["context_peak"], event["input_tokens"])
            turn["known" if event.get("reasoning_known", True) else "unknown"] += 1
            turn["models"].add(event["model"])
        for record in records:
            for sid, tid, ts in record.get("_context_unknown_turns", []):
                if ts <= now.timestamp() and (sid, tid) in turns: turns[(sid, tid)]["context_known"] = False
        # Zero-token records are absent from the ledger; preserve unknown input
        # only when no selected ledger event already owns the response key.
        context_seen = set(seen)
        for owner_only in (True, False):
            for record in records:
                for event_key, sid, tid, ts in record.get("_context_unrecorded_usage", []):
                    if event_key in context_seen or (owner_only and sid != record["id"]): continue
                    context_seen.add(event_key)
                    if ts <= now.timestamp() and (sid, tid) in turns: turns[(sid, tid)]["context_known"] = False
        # A Codex file can contain copied completions predating its creation.
        # Exclude these only from the new factor pool and cohorts.
        factor_completions = {}
        for key, completion in completions.items():
            record_meta = meta.get(key[0], {}).get("meta", {})
            created = stamp(record_meta.get("timestamp"))
            if record_meta.get("provider") == "codex" and created is not None and completion["timestamp"] < created:
                continue
            factor_completions[key] = completion
        speed_factors = calculate_speed_factors(factor_completions, turns, now.timestamp(), in_range, scope_matches, provider_for, origin_for, provider, origin, model)
        today_tokens = today_cached = 0
        model_totals = defaultdict(int)
        tool_model_totals = defaultdict(int)
        for event in scoped_events:
            # Rank before applying the model selection so choosing one doesn't reorder the menu.
            event_time = datetime.fromtimestamp(event["timestamp"], self.tz)
            selected_date = start_date <= event_time.date() <= end_date
            name = event["model"]
            if days == "all" or selected_date:
                model_totals[name] += event["total_tokens"]
                tool_model_totals[provider_for(event["thread_id"]), name] += event["total_tokens"]
            if model != "all" and name != model:
                continue
            if event_time.date() == today:
                today_tokens += event["total_tokens"]
                today_cached += event["cached_input_tokens"]
            week = week_target(event["timestamp"])
            if week is not None:
                add(week, event)
            if not selected_date:
                continue
            hour = hourly[event_time.hour]
            for field in FIELDS:
                hour[field] += event[field]
            hour["request_count"] += 1
            sid = event["thread_id"]; key = (sid, event["turn_id"])
            session = ensure_session(sid, event["timestamp"], event["model"])
            session["models"].add(event["model"])
            day = daily[str(event_time.date())]
            day["_sessions"].add(root_for(sid))
            for target in (summary, session, day, ensure_model(event["model"])):
                add(target, event)
                target["_observed"].add(key)
                completion = completions.get(key)
                if completion is None or completion["timestamp"] > now.timestamp():
                    target["_excluded"].add(key)
                elif not in_range(completion["timestamp"]):
                    target["_outside"].add(key)
                elif target is day and str(datetime.fromtimestamp(completion["timestamp"], self.tz).date()) != day["date"]:
                    target["_outside"].add(key)
        for key, completion in completions.items():
            sid, tid = key
            if not scope_matches(sid) or completion["timestamp"] > now.timestamp():
                continue
            turn = turns.get(key)
            if not turn:
                continue
            turn_models = turn["models"]
            if in_range(completion["timestamp"]):
                speed_day = str(datetime.fromtimestamp(completion["timestamp"], self.tz).date())
                add_speed(speed_all.setdefault(speed_day, blank()), completion, turn["output"])
                if len(turn_models) == 1:
                    model_days = speed_models[next(iter(turn_models))]
                    add_speed(model_days.setdefault(speed_day, blank()), completion, turn["output"])
            if model != "all" and model not in turn_models:
                continue
            week = week_target(completion["timestamp"])
            if week is not None and (model == "all" or len(turn_models) == 1):
                add_speed(week, completion, turn["output"])
            if not in_range(completion["timestamp"]):
                continue
            visible_models = turn_models if model == "all" else {model}
            session = ensure_session(sid, completion["timestamp"], next(iter(visible_models)))
            session["models"].update(visible_models)
            day = daily[str(datetime.fromtimestamp(completion["timestamp"], self.tz).date())]
            day["_sessions"].add(root_for(sid))
            targets = [summary, session, day]
            for target in targets:
                target["_observed"].add(key)
            # A model's partial output cannot be divided by a whole mixed-model turn.
            if len(turn_models) != 1:
                for model_name in visible_models:
                    model_target = ensure_model(model_name)
                    model_target["_observed"].add(key)
                    model_target["_mixed"].add(key)
                if model != "all":
                    for target in targets:
                        target["_mixed"].add(key)
                    continue
            else:
                model_target = ensure_model(next(iter(turn_models)))
                model_target["_observed"].add(key)
                targets.append(model_target)
            for target in targets:
                add_speed(target, completion, turn["output"])
            session["_turns"].append({"id": tid, "thread_id": sid, "provider": provider_for(sid), "origin": origin_for(sid), "reasoning_coverage": ("partial" if turn["unknown"] else "full") if turn["known"] else "none", "reasoning_known_requests": turn["known"], "reasoning_unknown_requests": turn["unknown"], "category": categories.get(sid, "main"),
                "model": ", ".join(sorted(turn_models)),
                "completed_at": datetime.fromtimestamp(completion["timestamp"], self.tz).isoformat(),
                "output_tokens": turn["output"], "duration_seconds": round(completion["seconds"], 3),
                "output_tps": round(turn["output"] / completion["seconds"], 2), "ttft_ms": completion["ttft_ms"]})
        grouped = {}
        breakdown = {"main_tokens": 0, "agent_tokens": 0, "review_tokens": 0}
        for sid, thread in sessions.items():
            rid = root_for(sid); info = metadata.get(rid, {})
            group = grouped.setdefault(rid, {"id": rid, "provider": provider_for(sid), "origin": origin_for(sid),
                "title": self.linked_title(rid, provider_for(sid)) or info.get("title") or (sessions.get(rid) or {}).get("title") or meta.get(rid, {}).get("meta", {}).get("title") or f"对话 {rid.removeprefix(provider_for(sid) + chr(58))[:8]}",
                "models": set(), "first_seen": thread["first_seen"], "last_seen": thread["last_seen"],
                "is_subagent": False, "parent_id": None, "child_count": 0, "origins": set(),
                "main_tokens": 0, "agent_tokens": 0, "review_tokens": 0, "_turns": [], **blank()})
            group["origins"].add(thread["origin"])
            group["models"].update(thread["models"])
            group["first_seen"] = min(group["first_seen"], thread["first_seen"])
            group["last_seen"] = max(group["last_seen"], thread["last_seen"])
            group["child_count"] += int(sid != rid)
            group["_turns"].extend(thread["_turns"])
            merge(group, thread)
            category = thread["category"]
            group[category] += thread["total_tokens"]
            breakdown[category] += thread["total_tokens"]
        for group in grouped.values():
            group["origins"] = sorted(group["origins"])
            group["origin"] = group["origins"][0] if len(group["origins"]) == 1 else "mixed"
        for collection in (sessions, grouped):
            for session in collection.values():
                session["models"] = sorted(session["models"])
                session["model"] = ", ".join(m for m in session["models"] if m != "codex-auto-review") or ", ".join(session["models"])
                session["turn_count"] = len(session["_observed"])
                for field in ("first_seen", "last_seen"):
                    session[field] = datetime.fromtimestamp(session[field], self.tz).isoformat()
                finish(session, turn_limit)
        for day in daily.values():
            day["session_count"] = len(day.pop("_sessions")); finish(day)
        for model_row in models.values():
            finish(model_row)
        def speed_series(days):
            rows = []
            for date, target in sorted(days.items()):
                finish(target)
                rows.append({"date": date, **{field: target[field] for field in
                    ("average_turn_tps", "combined_tps", "speed_samples")}})
            return rows
        available_models = sorted(available_models, key=lambda name: (-model_totals[name], name))
        speed_factors["groups"].sort(key=lambda row: (
            -tool_model_totals[row["provider"], row["model"]], row["model"], row["provider"]))
        speed_trends = {"all": speed_series(speed_all),
                        "models": {name: speed_series(days) for name, days in speed_models.items()}}
        summary.update(session_count=len(grouped), thread_count=len(sessions), today_tokens=today_tokens,
                       today_cached_input_tokens=today_cached, today_all_tokens=today_all,
                       today_all_cached_input_tokens=today_all_cached, **breakdown)
        finish(summary)
        week_rows = []
        week_fields = ("total_tokens", "output_tokens", "request_count", "speed_output_tokens",
                       "active_seconds", "speed_samples", "average_turn_tps")
        for lower, upper, target in windows:
            finish(target)
            week_rows.append({"start_at": lower.isoformat(), "end_at": upper.isoformat(),
                              **{field: target[field] for field in week_fields}})
        current_week, previous_week = week_rows
        changes = {}
        for field in ("total_tokens", "output_tokens", "average_turn_tps"):
            current_value, previous_value = current_week[field], previous_week[field]
            changes[field] = (round((current_value - previous_value) / previous_value * 100, 2)
                              if current_value is not None and previous_value is not None and previous_value > 0 else None)
        week_over_week = {"basis": "calendar_week_to_date", "date_range_applies": False,
                          "current": current_week, "previous": previous_week, "change_pct": changes}
        warnings = list(self.scan_warnings)
        if not records:
            warnings.append("未找到本机 Codex 会话日志。可以用 --codex-home 指定日志目录。")
        if any(record["malformed"] for record in records):
            warnings.append("部分日志行无法解析，已跳过；正在写入的未完成尾行会在下次刷新读取。")
        if any(record["resets"] for record in records):
            warnings.append("检测到旧版累计计数重置，重置处按 last_token_usage 计入，可能缺少日志间隙中的用量。")
        if summary["mixed_model_excluded_turn_count"]:
            warnings.append(f"有 {summary['mixed_model_excluded_turn_count']} 个完成轮次包含多个模型；筛选模型后仅计入其用量，不计入速度。")
        provider_counts = dict.fromkeys(("codex", "claude", "opencode", "zcode"), 0)
        for _, rec in self.cache.values():
            name = rec["meta"].get("provider", "codex")
            provider_counts[name] = provider_counts.get(name, 0) + 1
        return {"generated_at": now.astimezone(self.tz).isoformat(), "timezone": str(self.tz),
                "range": {"start": str(start_date), "end": str(end_date), "days": days},
                "filters": {"scope": scope, "scope_label": SCOPES[scope], "model": model, "provider": provider, "origin": origin,
                            "available_models": available_models, "days": days, "start": str(start_date), "end": str(end_date)},
                "source": {"path": str(self.home), "providers": {name: {"files": count} for name, count in sorted(provider_counts.items())},
                           **({"orca": True} if self.orca_associations else {}), "files": len(self.cache), "sessions": len(meta),
                    "warnings": warnings, "speed_note": SPEED_NOTE,
                    "coverage": {"earliest_date": str(min(coverage_dates)) if coverage_dates else None,
                                 "latest_date": str(max(coverage_dates)) if coverage_dates else None,
                                 "matched_threads": len({event["thread_id"] for event in matched_events}), "scope": scope}},
                "summary": summary, "daily": list(daily.values()), "speed_trends": speed_trends, "speed_factors": speed_factors, "hourly": hourly, "week_over_week": week_over_week,
                "sessions": sorted(grouped.values(), key=lambda s: s["total_tokens"], reverse=True),
                "threads": sorted(sessions.values(), key=lambda s: s["total_tokens"], reverse=True),
                "models": sorted(models.values(), key=lambda m: (-m["total_tokens"], m["model"]))}
