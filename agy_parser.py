"""Read Antigravity transcript usage and corroborate timing with local step metadata."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from providers import end_turn, event, record, start_turn, timestamp


_KINDS = {"USER_INPUT": 14, "PLANNER_RESPONSE": 15, "CHECKPOINT": 23}
_STATUSES = {"DONE": 3, "CANCELED": 6, "ERROR": 7}


def timing_db(path):
    # <home>/brain/<cascade>/.system_generated/logs/transcript[_full].jsonl
    path = Path(path)
    return path.parents[4] / "conversations" / (path.parents[2].name + ".db")


def _fields(data):
    """Read scalar and length-delimited protobuf fields, skipping fixed-width fields."""
    def varint():
        nonlocal pos
        result = 0
        for shift in range(0, 64, 7):
            if pos >= len(data):
                break
            byte = data[pos]
            pos += 1
            result |= (byte & 127) << shift
            if byte < 128 and result < 1 << 64:
                return result
        raise ValueError("invalid varint")

    if not isinstance(data, bytes):
        raise ValueError("invalid protobuf")
    pos = 0
    result = {}
    while pos < len(data):
        field, wire = divmod(varint(), 8)
        if not field or wire not in (0, 1, 2, 5):
            raise ValueError("unsupported protobuf field")
        if wire == 0:
            result[field] = varint()
        else:
            size = varint() if wire == 2 else (8 if wire == 1 else 4)
            if size > len(data) - pos:
                raise ValueError("truncated protobuf field")
            if wire == 2:
                result[field] = data[pos:pos + size]
            pos += size
    return result


def _time(data):
    fields = _fields(data)
    seconds, nanos = fields.get(1), fields.get(2, 0)
    if not isinstance(seconds, int) or seconds > 253402214399 or not isinstance(nanos, int) or nanos >= 10**9:
        raise ValueError("invalid Timestamp")
    return seconds + nanos / 10**9


def _step_times(path):
    """Extract only the fields needed to verify a transcript step and time it."""
    db = timing_db(path)
    if not db.is_file():
        return {}
    uri = db.resolve().as_uri() + "?mode=ro"
    if not db.with_suffix(".db-wal").exists():
        uri += "&immutable=1"
    steps = {}
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=0.2)) as conn:
            query = "SELECT idx, step_type, status, metadata FROM steps WHERE step_type IN (14, 15, 23)"
            for idx, kind, status, data in conn.execute(query):
                try:
                    # agy's CortexStepMetadata: created_at=1, completed_at=8,
                    # model_usage=9, source_trajectory_step_info=20.
                    meta = _fields(data)
                    owner = _fields(meta.get(20, b"")).get(4)
                    created = _time(meta[1])
                    # Cortex marks the planner GENERATING (8) before JSONL contains its response.
                    completed = _time(meta[8]) if kind != 14 and status != 8 else None
                    # ModelUsageStats: input, output, cache write/read, thinking,
                    # response output and response ID. Never select step_payload.
                    usage = _fields(meta.get(9, b""))
                    counts = tuple(usage.get(k, 0) for k in (2, 5, 3))
                    thinking, visible = usage.get(9, 0), usage.get(10, 0)
                    write = usage.get(4, 0)
                    if not all(isinstance(v, int) for v in (*counts, thinking, visible, write)):
                        continue
                    known = (9 in usage or 10 in usage) and thinking + visible == counts[2]
                    steps[idx] = {
                        "kind": kind, "status": status, "created": created, "completed": completed,
                        "model_id": usage.get(1),
                        "owner": owner, "counts": counts, "write": write,
                        "thinking": thinking if known else None, "rid": usage.get(11, b"").decode(),
                    }
                except (KeyError, ValueError, AttributeError):
                    continue
    except sqlite3.Error:
        return {}
    return steps


def parse_antigravity(path):
    """One transcript per cascade. A missing timing DB never discards logged usage."""
    path = Path(path).absolute()
    if len(path.parents) < 5 or path.suffix != ".jsonl":
        raise ValueError("unsupported Antigravity transcript")
    native = path.parents[2].name
    result = record("antigravity", native)
    steps = _step_times(path)
    live = last = None
    verified = False
    system_start = False
    last_idx = -1
    seen = set()
    model_names = {}
    unnamed = []
    recognized = False
    with path.open("rb") as stream:
        for raw in stream:
            try:
                row = json.loads(raw)
            except ValueError:
                if not raw.endswith(b"\n"):
                    # The writer may still be appending this step.
                    break
                row = None
            if not isinstance(row, dict) or type(row.get("step_index")) is not int:
                result["malformed"] += 1
                live = None
                system_start = False
                continue
            idx, kind, status = row["step_index"], row.get("type"), row.get("status")
            ts = timestamp(row.get("created_at"))
            last_idx = idx
            # Orca can resume a finished exchange many times in the same transcript.
            # A system notice during an open turn must not reset its timer.
            if kind == "SYSTEM_MESSAGE" and status == "DONE" and live is None:
                system_start = True
            if kind == "ERROR_MESSAGE" or (status in ("CANCELED", "CANCELLED") and kind not in ("PLANNER_RESPONSE", "CHECKPOINT")):
                system_start = False
                live = None
                continue
            if not isinstance(kind, str) or kind not in _KINDS:
                if live and kind == "GENERIC" and ts is not None and ts >= live["started_at"]:
                    live["activities"].append(ts)
                continue
            recognized = True
            first_plan = system_start and kind == "PLANNER_RESPONSE"
            system_start = False
            if ts is None:
                result["malformed"] += 1
                live = None
                continue
            if live and kind == "PLANNER_RESPONSE" and status == "RUNNING":
                live["activities"].append(ts)
                if isinstance(row.get("model"), str):
                    live["model_contexts"].append((ts, row["model"]))
                continue
            if not isinstance(status, str) or status not in _STATUSES:
                live = None
                continue
            step = steps.get(idx)
            # The transcript rounds created_at down to whole seconds.
            if step and (int(step["created"]) != int(ts) or step["kind"] != _KINDS[kind]
                         or step["status"] != _STATUSES[status]):
                step = None
            if step and step["owner"] and step["owner"] != native.encode():
                # A fork contains a copy of its source cascade's earlier steps.
                result.setdefault("_inherited_steps", []).append(idx)
                live = None
                continue
            if kind == "USER_INPUT":
                live = None
                if status == "DONE":
                    verified = bool(step)
                    last = step["created"] if step else ts
                    live = start_turn(result, f"user-{idx}", last)
                continue
            counts = (row.get("input_tokens"), row.get("cache_read_tokens", 0), row.get("output_tokens"))
            if not all(type(v) is int and 0 <= v < 1 << 64 for v in counts):
                result["malformed"] += 1
                live = None
                continue
            inp, cached, out = counts
            rid = row.get("response_id")
            rid = rid if isinstance(rid, str) else None
            timed = (step is not None and step["counts"] == counts and step["completed"] >= step["created"]
                     and (not rid or not step["rid"] or rid == step["rid"]))
            if timed:
                ts, thinking = step["completed"], step["thinking"]
                rid = rid or step["rid"]
                inp += step["write"]
                if first_plan and status == "DONE":
                    # System-led tasks have no user timestamp. The first verified
                    # planning step anchors live estimates, never historical speed.
                    last = step["created"]
                    live = start_turn(result, f"plan-{idx}", last)
                    live["observed_start"] = True
                    verified = False
                if live and step["created"] < last:
                    live = None
                last = ts
            else:
                result["_timing_unavailable"] = True
                thinking = None
                verified = False
                if step or steps or (live and ts < last):
                    # A mismatched DB row can belong to a replaced transcript.
                    live = None
                last = ts
            key = ("response", rid) if rid else ("step", idx)
            if key in seen or not (inp + cached + out):
                if status != "DONE" or (kind == "PLANNER_RESPONSE" and not row.get("tool_calls")):
                    live = None
                continue
            seen.add(key)
            model = row.get("model")
            item = event("antigravity", native, idx, ts, model if isinstance(model, str) else None,
                         live["turn_id"] if live else None, inp + cached, out, cached,
                         thinking, known=thinking is not None)
            item["_step_index"] = idx
            if not timed:
                item["_creation_time_only"] = True
            elif isinstance(step["model_id"], int) and step["model_id"] > 0:
                # Checkpoints may omit the name. Only trust verified, unambiguous
                # ModelUsageStats.model IDs in this transcript, never proximity.
                names = model_names.setdefault(step["model_id"], set())
                if item["model"] == "unknown":
                    unnamed.append((item, names))
                else:
                    names.add(item["model"])
            if rid:
                item["key"] = ("antigravity", "response", rid)
            result["events"].append(item)
            if live:
                live["activities"].append(ts)
                if item["model"] != "unknown":
                    live["model_contexts"].append((ts, item["model"]))
            if status != "DONE":
                live = None
            elif kind == "PLANNER_RESPONSE" and not row.get("tool_calls"):
                if verified:
                    end_turn(result, live, ts)
                elif live and live.get("observed_start") and ts > live["started_at"]:
                    # Keep the last measured segment visible between polls, without
                    # treating it as a complete user turn in historical statistics.
                    result.setdefault("_observed_completions", []).append({
                        "turn_id": live["turn_id"], "timestamp": ts,
                        "seconds": ts - live["started_at"], "observed_start": True})
                live = None
    pending = steps.get(last_idx + 1)
    if (pending and pending["kind"] == 15 and pending["status"] == 8
            and (not pending["owner"] or pending["owner"] == native.encode())):
        if live:
            live["activities"].append(pending["created"])
        elif system_start:
            live = start_turn(result, f"plan-{last_idx + 1}", pending["created"])
            live["observed_start"] = True
            recognized = True
        if live:
            last_idx += 1
    if not recognized:
        raise ValueError("unsupported Antigravity transcript")
    for item, names in unnamed:
        if len(names) == 1:
            item["model"] = next(iter(names))
    result["live_turns"] = [live] if live else []
    result["_last_step"] = last_idx
    return result


def merge_mirrors(copies):
    """Resolve native and Orca copies of one cascade without changing the file cache."""
    if len(copies) == 1:
        return copies[0]
    # Use the furthest transcript for live state, never an earlier open turn.
    latest = max(copies, key=lambda r: (r["_last_step"], not r.get("_timing_unavailable"),
                                         not r["live_turns"], len(r["events"])))
    result = dict(latest)
    inherited = {idx for r in copies for idx in r.get("_inherited_steps", [])}
    steps = {}
    for copy in copies:
        for item in copy["events"]:
            idx = item["_step_index"]
            if idx in inherited:
                continue
            # One copy may have obtained a response ID and precise counts from its DB.
            if idx not in steps or steps[idx].get("_creation_time_only"):
                steps[idx] = item
    result["events"] = list(steps.values())
    result["_timing_unavailable"] = any(e.get("_creation_time_only") for e in steps.values())
    closed = set()
    for field in ("completed", "_observed_completions"):
        done = {c["turn_id"]: c for r in copies for c in r.get(field, [])}
        result[field] = list(done.values())
        closed.update(done)
    result["live_turns"] = [turn for turn in latest["live_turns"] if turn["turn_id"] not in closed]
    return result
