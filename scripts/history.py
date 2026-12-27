"""Native OpenCode session queries and durable Markdown reports."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

import service
import storage


def visible(parts):
    return "\n\n".join(p["text"] for p in parts if isinstance(p, dict) and p.get("type") == "text"
                       and not p.get("synthetic") and not p.get("ignored") and isinstance(p.get("text"), str))


def parse(data, sid):
    if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
        raise ValueError("OpenCode export has no messages")
    if (data.get("info") or {}).get("id", sid) != sid:
        raise ValueError("OpenCode returned another session")
    messages, tools = [], []
    turn = 0
    for index, message in enumerate(data["messages"]):
        info = message.get("info") or message
        role = info.get("role") or info.get("type")
        if role not in ("user", "assistant"):
            continue
        turn += role == "user"
        parts = message.get("parts") or message.get("content") or []
        body = visible(parts) or message.get("text")
        if isinstance(body, str) and body:
            messages.append(dict(index=index, turn=turn, role=role, text=body))
        for part in parts:
            if not isinstance(part, dict) or part.get("type") != "tool":
                continue
            state = part.get("state") or {}
            tools.append(dict(index=index, turn=turn, call_id=part.get("callID") or part.get("id"),
                              tool=part.get("name") or part.get("tool"), status=state.get("status"),
                              input=state.get("input"), error=state.get("error"),
                              output=state.get("output") or visible(state.get("content") or [])))
    return messages, tools


def page(rows, args):
    start, size = args.get("offset", 0), args.get("limit", 10)
    query = args.get("query", "").casefold()
    matches = [r for r in rows if all(r.get(k) == args[k] for k in ("role", "turn", "call_id") if k in args)
               and (not query or query in json.dumps(r, ensure_ascii=False).casefold())]
    items = []
    budget = 32000
    for row in matches[start:start + size]:
        item = {}
        for key, val in row.items():
            if key == "output" and not args.get("include_output"):
                continue
            if key in ("input", "output", "error", "text") and val is not None:
                text = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
                cap = 300 if key == "input" and not args.get("call_id") else 12000
                if len(text) > cap or args.get("char_offset"):
                    offset = args.get("char_offset", 0)
                    val = text[offset:offset + cap]
                    item[key + "_length"] = len(text)
            item[key] = val
        # Bound total response size even when a caller asks for 100 long messages.
        size_bytes = len(json.dumps(item, ensure_ascii=False).encode("utf8"))
        if items and size_bytes > budget:
            break
        budget -= size_bytes
        items.append(item)
    end = start + len(items)
    return dict(count=len(matches), items=items, next_offset=end if end < len(matches) else None)


def label_speakers(messages, raw, state):
    """Match native reply IDs to dispatches, even for tool-only first replies."""
    hosts = {t["reply_id"]: t["host"] for t in [*state.get("turns", []), state]
             if t.get("reply_id") and t.get("host")}
    visible_rows = {row["index"]: row for row in messages}
    prompt = None
    for index, message in enumerate(raw):
        info = message.get("info") or message
        role = info.get("role") or info.get("type")
        if role == "user":
            prompt = visible_rows.get(index)
        elif role == "assistant":
            host = hosts.get(info.get("id"))
            if prompt and host:
                prompt["speaker"] = host
            prompt = None
            model = info.get("model")
            if index in visible_rows and isinstance(model, dict) and model.get("id"):
                visible_rows[index]["speaker"] = "OpenCode · " + model["id"]


def report(root, sid, messages, mode, task=None):
    if mode == "answer":
        if not messages or messages[-1]["role"] != "assistant":
            raise ValueError("No final visible assistant answer in this session")
        messages = messages[-1:]
    if not messages:
        raise ValueError("No visible messages in this session")
    title = task or sid
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value) for value in (title, sid)):
        raise ValueError("Invalid task or session identifier")
    body = f"# OpenCode · {title}\n\nSession \x60{sid}\x60\n"
    for msg in messages:
        speaker = msg.get("speaker", "User" if msg["role"] == "user" else "OpenCode")
        body += f"\n## {msg['turn']} · {speaker}\n\n{msg['text']}\n"
    # Best effort only. Reports must still be reviewed before sharing.
    body, n = re.subn(r"(?i)(\b(?:bearer\s+|(?:api[_-]?key|password|access[_-]?token|secret)[\"']?\s*[:=]\s*[\"']?))[^\s,\"'\x60]+",
                      r"\1[REDACTED]", body)
    body, extra = re.subn(r"\b(?:sk-[\w-]{12,}|gh[pousr]_[\w]{20,})", "[REDACTED]", body)
    if n + extra:
        body += "\n_Some possible credentials were redacted._\n"
    raw = body.encode("utf8")
    folder = root / "reports"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.resolve() != root.resolve() / "reports":
        raise ValueError("Reports directory must not redirect outside the state root")
    key = hashlib.sha256(raw).hexdigest()[:20]
    path = folder / f"{title}-{mode}-{key}.md"
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as file:
        temp = Path(file.name)
        file.write(raw)
    try:
        try:
            os.link(temp, path)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != raw:
                raise ValueError("Existing report modified; preserving the user's file")
    finally:
        temp.unlink(missing_ok=True)
    path = path.resolve()
    return dict(session_id=sid, mode=mode, report_path=str(path), uri=path.as_uri(),
                size_bytes=len(raw), redactions=n + extra, temporary=False)


def query(action, args, task, state):
    sid = args.get('session_id') or state.get('session_id')
    if not sid:
        raise ValueError('No session recorded; inspect status and local diagnostics')
    backend = service.validate_backend(state['backend']) if state.get('backend') else {'kind':'service'}
    result = service.cli(['session', 'export', *service.backend_flags(backend), sid], 120,
                 use_live_service=backend['kind'] == 'service')
    raw = result['stdout']
    if action == 'export':
        pos = args.get('char_offset', 0)
        return dict(export=raw[pos:pos+32000], truncated=len(raw) > pos+32000, length=len(raw))
    data = json.loads(raw)
    messages, tools = parse(data, sid)
    if action == 'report':
        label_speakers(messages, data["messages"], state)
        return report(storage.STATE_ROOT, sid, messages, args.get('mode', 'conversation'), task)
    if action == 'events':
        # A native transcript is not a replay of CLI timing or stderr.
        items = sorted(messages + tools, key=lambda item: item['index'])
        if 'turn' in args:
            items = [item for item in items if item['turn'] == args['turn']]
        recent = items[-args.get('tail_lines', 20):]
        window = page(recent[::-1], {'limit': 100})
        tail = json.dumps(window['items'][::-1], ensure_ascii=False)
        return dict(source='session', total_lines=len(items), tail=tail[-32000:], truncated=window['next_offset'] is not None or len(tail)>32000)
    return page(messages if action == 'messages' else tools, args)
