"""Read usage from Gemini CLI chat recordings without retaining conversation data."""
from __future__ import annotations

import json
from pathlib import Path

from providers import end_turn, event, finite_token, record, start_turn, timestamp


def _rows(path):
    with path.open("rb") as stream:
        if path.suffix == ".json":
            yield json.load(stream)
            return
        for line in stream:
            if not line.endswith(b"\n") or not line.strip():
                continue
            try:
                yield json.loads(line)
            except ValueError:
                yield None


def _content_flags(message, content):
    parts = content if isinstance(content, list) else [content]
    # The CLI records tool results as synthetic user messages in JSONL.
    message["tool_result"] = any(isinstance(p, dict) and "functionResponse" in p for p in parts)
    message["has_text"] = False
    for part in parts:
        if isinstance(part, dict):
            part = None if part.get("thought") else part.get("text")
        if isinstance(part, str) and part.strip():
            message["has_text"] = True
            break


def _patch(messages, patch):
    # A tool-result patch only changes the body, never usage.
    updates = patch.get("updates", [])
    if isinstance(updates, list):
        for update in [patch, *updates]:
            if not isinstance(update, dict) or not isinstance(update.get("id"), str):
                continue
            if update["id"] in messages and "content" in update:
                _content_flags(messages[update["id"]], update["content"])
    for field in ("removeIds", "orderIds"):
        ids = patch.get(field)
        if isinstance(ids, list):
            for mid in ids:
                if isinstance(mid, str) and mid in messages:
                    message = messages.pop(mid)
                    if field == "orderIds":
                        messages[mid] = message


def _read(path):
    # Mirror chatRecordingService's ordered message map. A repeated ID is a
    # snapshot (e.g. updated usage or tool status), never a second request.
    messages = {}
    native = parent = None
    subagent = False
    for row in _rows(path):
        if not isinstance(row, dict):
            row = {}
        if isinstance(row.get("$rewindTo"), str):
            # Rewind discards the named message and everything after it.
            if row["$rewindTo"] in messages:
                while messages.popitem()[0] != row["$rewindTo"]:
                    pass
            continue
        if isinstance(row.get("$patch"), dict):
            _patch(messages, row["$patch"])
            continue
        if "id" not in row and ("sessionId" in row or isinstance(row.get("$set"), dict)):
            meta = row["$set"] if isinstance(row.get("$set"), dict) else row
            native = meta.get("sessionId", native)
            subagent = meta.get("kind") == "subagent" or subagent
            agent = meta.get("subagentMetadata")
            if isinstance(agent, dict) and isinstance(agent.get("parentSessionId"), str):
                parent = agent["parentSessionId"]
            if "messages" not in meta:
                continue
            rows = meta["messages"]
            if not isinstance(rows, list):
                raise ValueError("Invalid Gemini messages")
            if "$set" in row:
                messages.clear()
        else:
            rows = [row]
        for item in rows:
            if (not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]
                    or not isinstance(item.get("type"), str)):
                # Mark the gap in place. A later user message can still start a timed turn.
                messages[object()] = None
                continue
            message = {k: item.get(k) for k in ("id", "type", "timestamp", "model", "tokens")}
            message["has_tools"] = bool(item.get("toolCalls"))
            _content_flags(message, item.get("content"))
            messages[item["id"]] = message
    if not isinstance(native, str) or not native:
        raise ValueError("Missing Gemini session ID")
    if subagent and not parent and path.parent.parent.name == "chats":
        parent = path.parent.name
    result = record("gemini", native, parent)
    result["is_subagent"] |= subagent
    return result, messages.values()


def _tokens(tokens):
    if not isinstance(tokens, dict):
        return None
    values = (tokens.get("input"), tokens.get("output"), tokens.get("cached", 0),
              tokens.get("thoughts", 0), tokens.get("tool", 0))
    if not all(finite_token(v) and int(v) == v for v in values):
        return None
    prompt, candidates, cached, thoughts, tool = map(int, values)
    # Gemini UsageMetadata counts cached tokens inside promptTokenCount.
    # Tool prompts and generated thoughts are separate, additive buckets.
    total = prompt + tool + candidates + thoughts
    if cached > prompt or not total:
        return None
    if "total" in tokens and (not finite_token(tokens["total"]) or tokens["total"] != total):
        return None
    return prompt + tool, candidates + thoughts, cached, thoughts, "thoughts" in tokens


def parse_gemini(path):
    """Count recorded requests. Only time a full user-to-final-text exchange."""
    result, messages = _read(Path(path))
    native = result["meta"]["native_session_id"]
    turn = tid = last = finish = None
    pending_usage = False
    for message in messages:
        if message is None:
            result["malformed"] += 1
            turn = tid = None
            continue
        role = message["type"]
        ts = timestamp(message["timestamp"])
        if pending_usage and role in ("user", "gemini"):
            # A new request followed a snapshot that never acquired usage.
            # Retain known tokens, but don't time a partially recorded exchange.
            turn = None
            pending_usage = False
            result["malformed"] += 1
        if role == "user":
            if message["tool_result"]:
                if turn and ts is not None and ts >= last:
                    turn["activities"].append(ts)
                finish = None
                continue
            if turn and finish is not None:
                end_turn(result, turn, finish)
            tid = message["id"]
            last, finish = ts, None
            if ts is None:
                result["malformed"] += 1
            turn = start_turn(result, tid, ts) if ts is not None else None
            continue
        if role in ("error", "cancelled", "canceled", "interrupted"):
            turn = None
        if role != "gemini":
            continue
        model = message["model"] if isinstance(message["model"], str) else "unknown"
        if turn and ts is not None and ts >= last:
            turn["activities"].append(ts)
            if model != "unknown":
                turn["model_contexts"].append((ts, model))
            if message["tokens"] is None and not message["has_text"]:
                # Usage may follow in a replacement snapshot with the same ID.
                pending_usage = True
                finish = None
                last = ts
                continue
        counts = _tokens(message["tokens"])
        if ts is None or counts is None:
            turn = None
            result["malformed"] += 1
            continue
        result["events"].append(event("gemini", native, message["id"], ts, model, tid, *counts))
        if turn and ts < last:
            turn = None
        last = ts
        finish = ts if message["has_text"] and not message["has_tools"] and counts[1] > counts[3] else None
    if turn and finish is not None:
        end_turn(result, turn, finish)
    # Only the last open exchange is eligible for the activity window.
    result["live_turns"] = [turn] if turn and finish is None else []
    return result
