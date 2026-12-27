"""Task records, locks, usage and local file management."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import secrets
import threading
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

import processes


def _default_state_root() -> Path:
    """Resolve the state root without assuming a Codex host.

    Precedence: OC_DELEGATE_STATE, $CODEX_HOME/opencode-delegate/state, an already-existing
    ~/.codex/opencode-delegate/state (adopted so existing installs keep their tasks), then a
    neutral ~/.opencode-delegate/state for hosts that have no Codex home at all.
    """
    override = os.environ.get('OC_DELEGATE_STATE')
    if override:
        return Path(override)
    codex_home = os.environ.get('CODEX_HOME')
    if codex_home:
        return Path(codex_home) / 'opencode-delegate' / 'state'
    legacy = Path.home() / '.codex' / 'opencode-delegate' / 'state'
    if legacy.exists():
        return legacy
    return Path.home() / '.opencode-delegate' / 'state'


STATE_ROOT = _default_state_root()

TASK_PATTERN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")
RESERVED_TASK = re.compile(r"(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])")

def utc_now() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def age_seconds(timestamp: Optional[str]) -> Optional[float]:
    """Return the age of a timestamp in seconds, tolerating naive or malformed values."""
    if not timestamp:
        return None
    try:
        moment = datetime.datetime.fromisoformat(timestamp)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return round((datetime.datetime.now(datetime.timezone.utc) - moment).total_seconds(), 1)


def write_json(path: Path, value: object) -> None:
    """Atomically write JSON so readers never observe a partial state file."""
    temporary = path.with_name(path.name + "." + secrets.token_hex(8) + ".tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        deadline = time.monotonic() + 2
        while True:
            try:
                temporary.replace(path)
                break
            except PermissionError:
                # Windows readers/antivirus may briefly deny delete sharing on the old file.
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.02)
    finally:
        temporary.unlink(missing_ok=True)


def workspace_key(workspace: object) -> str:
    return hashlib.sha256(os.path.normcase(str(Path(str(workspace)).resolve())).encode("utf-8")).hexdigest()[:24]


def bridge_dir(state_dir: Path, workspace: object) -> Path:
    return Path(state_dir) / "bridge" / workspace_key(workspace)


class StateStore:
    """Serialise concurrent state updates to one atomic JSON file."""

    def __init__(self, path: Path, record: dict):
        self.path = path
        self._record = record
        self._lock = threading.Lock()

    def update(self, **fields: object) -> None:
        with self._lock:
            self._record.update(fields)
            self._record["updated_at"] = utc_now()
            write_json(self.path, self._record)

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._record)


def validate_task(task: str) -> None:
    """Reject invalid or Windows-reserved task names."""
    if not TASK_PATTERN.fullmatch(task):
        raise ValueError("Task must contain 1-64 letters, digits, hyphens or underscores")
    if RESERVED_TASK.fullmatch(task):
        raise ValueError("Task name is reserved on Windows")


def read_lock(lock_path: Path) -> Optional[dict]:
    """Read a lock file; returns None for empty, legacy or corrupt content."""
    try:
        data = read_json(lock_path)
        return data if isinstance(data, dict) else None
    except (ValueError, OSError):
        return None


def write_lock(lock_path: Path) -> str:
    """Create an exclusive lock owned by this process; returns the ownership token."""
    token = secrets.token_hex(8)
    descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump({"pid": os.getpid(), "token": token, "created_at": utc_now()}, handle)
    return token


def release_lock(lock_path: Path, token: str) -> None:
    """Remove the lock only when this process still owns it (never another owner's lock)."""
    info = read_lock(lock_path)
    if info and info.get("token") == token:
        lock_path.unlink(missing_ok=True)


def acquire_lock(lock_path: Path, record: Optional[dict], allow_stale: bool) -> str:
    """Acquire an exclusive lock, optionally clearing a confirmed-dead stale lock.

    A live lock owner, a live recorded child/wrapper process, or an unverifiable legacy lock all
    fail closed. A stale lock is only removed after a compare-and-delete against the content read.
    """
    if lock_path.exists():
        info = read_lock(lock_path)
        owner = info.get("pid") if info else None
        owner_alive = processes.pid_alive(owner)
        pids = [record.get("wrapper_pid"), record.get("child_pid")] if record else []
        pids_known = any(pid is not None for pid in pids)
        record_alive = any(processes.pid_alive(pid) for pid in pids)
        owner_known_dead = owner is not None and not owner_alive
        # Adequate stale evidence: a lock record naming a dead owner, or a legacy lock whose
        # recorded wrapper/child are known and confirmed dead. Never clear on an unknown lock.
        stale_evidence = owner_known_dead or (info is None and pids_known)
        confirmed_no_processes = (not owner_alive) and (not record_alive) and stale_evidence
        if not (allow_stale and confirmed_no_processes):
            raise ValueError("Task has an active or unverified lock; inspect before recovery")
        current = read_lock(lock_path)
        if lock_path.exists() and current != info:
            raise ValueError("Lock changed while inspecting; retry")
        lock_path.unlink(missing_ok=True)
    try:
        return write_lock(lock_path)
    except FileExistsError as exc:
        raise ValueError("Task is already running or locked; wait or inspect its state") from exc


def read_json(state_path: Path) -> dict:
    """Load a task state record from disk."""
    try:
        raw = state_path.read_text(encoding="utf-8")
    except PermissionError:
        # A Windows replace can briefly deny another process a read handle.
        time.sleep(.05)
        raw = state_path.read_text(encoding="utf-8")
    return json.loads(raw)


def state_file(task):
    validate_task(task)
    return STATE_ROOT / (task + '.json')


def read_state(task):
    return read_json(state_file(task))


@contextmanager
def file_lock(path, timeout=10):
    """OS-held cross-process lock; a crash releases it without unsafe stale-file deletion."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as stream:
        stream.seek(0, 2)
        if stream.tell() == 0:
            stream.write(b'\0')
            stream.flush()
        deadline = time.monotonic() + timeout
        while True:
            try:
                stream.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (OSError, BlockingIOError):
                if time.monotonic() >= deadline:
                    raise RuntimeError('Another operation owns this task/workspace; retry after it finishes')
                time.sleep(.05)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == 'nt':
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def event_usage(paths):
    totals = {'turns_with_usage': 0, 'steps': 0, 'context_tokens_estimate': 0,
              'output_tokens_total': 0, 'session_cost_usd': 0.0}
    for path in paths:
        steps = 0
        with path.open(encoding='utf-8', errors='replace') as stream:
            for line in stream:
                if 'step-finish' not in line:
                    continue
                try:
                    part = json.loads(line).get('part') or {}
                    if part.get('type') != 'step-finish':
                        continue
                    tok = part.get('tokens') or {}
                    totals['context_tokens_estimate'] = max(totals['context_tokens_estimate'],
                        int(tok.get('input') or 0) + int((tok.get('cache') or {}).get('read') or 0))
                    totals['output_tokens_total'] += int(tok.get('output') or 0) + int(tok.get('reasoning') or 0)
                    totals['session_cost_usd'] += float(part.get('cost') or 0)
                    steps += 1
                except (ValueError, TypeError, AttributeError, OverflowError):
                    continue
        totals['steps'] += steps
        totals['turns_with_usage'] += bool(steps)
    totals['session_cost_usd'] = round(totals['session_cost_usd'], 6)
    return totals


def release_logs(turn, files, persist, remove):
    """Persist usage and detach scratch paths before attempting any unlink.

    A failed unlink leaves a retryable file. The stored summary takes precedence.
    """
    updates = {}
    for path in files:
        if path.suffix == ".jsonl":
            updates.update(usage=turn.get("usage") or event_usage([path]),
                           events_path=None)
        else:
            updates["stderr_path"] = None
    if updates:
        persist(updates)
        for path in files:
            remove(path)


def usage(task, state, root):
    turns = [*state.get('turns', []), state]
    try:
        cached = {f"{task}.turn-{t['turn']}.jsonl" for t in turns if t.get('usage')}
        totals = event_usage(p for p in root.glob(task + '.turn-*.jsonl') if p.name not in cached)
    except FileNotFoundError:
        totals = event_usage([])
    for turn in turns:
        for key, value in (turn.get('usage') or {}).items():
            if key == 'context_tokens_estimate':
                totals[key] = max(totals[key], value)
            else:
                totals[key] += value
    return totals


def event_tail(path, lines):
    tail = deque(maxlen=lines)
    count = 0
    with path.open(encoding='utf-8', errors='replace') as stream:
        for line in stream:
            count += 1
            tail.append(line.rstrip('\n')[:8000])
    text = '\n'.join(tail)
    return dict(source='events', path=str(path), total_lines=count, tail=text[-32000:], truncated=len(text)>32000)


def local(path, root):
    """Reject symlinks, redirected ancestors and paths outside the configured root."""
    return path.is_file() and not path.is_symlink() and path.resolve() == path and root in path.parents


def records(root):
    for path in root.glob("*.json"):
        if not local(path, root):
            continue
        try:
            data = read_json(path)
            validate_task(path.stem)
            if (data.get("task") == path.stem and data.get("workspace") and data.get("backend")
                    and isinstance(data.get("turn"), int) and data["turn"] > 0):
                yield path, data
        except (OSError, ValueError, AttributeError):
            continue


def inventory(root):
    groups = {}
    for path in root.rglob("*"):
        if not local(path, root):
            continue
        top = path.relative_to(root).parts[0]
        group = top if top in ("reports", "logs", "tasks", "bridge", "locks", "watch") else {
            ".json": "records", ".jsonl": "events", ".log": "diagnostics"}.get(path.suffix, "other")
        entry = groups.setdefault(group, {"files": 0, "bytes": 0})
        try:
            entry["bytes"] += path.stat().st_size
            entry["files"] += 1
        except FileNotFoundError:
            continue
    return {"root": str(root), "groups": groups, "bytes": sum(row["bytes"] for row in groups.values())}


def dispatch_files(root, state, purge):
    task = state["task"]
    for turn in [*state.get("turns", []), state]:
        dispatch_id = turn.get("dispatch_id")
        if purge and dispatch_id and re.fullmatch("[a-f0-9]{32}", dispatch_id):
            yield root / "logs" / (dispatch_id + ".err.log")
    for receipt in (root / "tasks" / task).glob("*/startup.json"):
        dispatch = receipt.parent.name
        if not re.fullmatch("[a-f0-9]{32}", dispatch) or not local(receipt, root):
            continue
        try:
            data = read_json(receipt)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("dispatch_id") != dispatch or data.get("task") != task:
            continue
        yield receipt.with_name("prompt.txt")
        for ext in ("out", "err"):
            log = root / "logs" / f"{dispatch}.{ext}.log"
            if purge or ext == "out" or (log.is_file() and log.stat().st_size == 0):
                yield log
        yield receipt


def manage(root, *, purge=False, dry_run=True, include_reports=False):
    """Only touch recognized artifacts, never recursively delete a configured directory."""
    root = root.resolve()
    result = dict(root=str(root), dry_run=dry_run, files=0, bytes=0, skipped=[], errors=[])

    def remove(path):
        if not local(path, root):
            return
        size = path.stat().st_size
        if not dry_run:
            path.unlink()
        result["files"] += 1
        result["bytes"] += size

    for path, state in records(root):
        task = state["task"]
        if (state.get("status") not in ("completed", "needs_review", "human_takeover") or state.get("server_session_may_be_running")
                or (not purge and state.get("status") != "completed")
                or (root / (task + ".lock")).exists()
                or any(processes.pid_alive(state.get(k)) for k in ("wrapper_pid", "child_pid"))):
            result["skipped"].append(task)
            continue
        lock = root / (task + ".lock")
        try:
            # Use the executor's own exclusive lock. Recheck after acquiring.
            token = None if dry_run else write_lock(lock)
            try:
                if read_json(path) != state:
                    result["skipped"].append(task)
                    continue
                for turn in [*state.get("turns", []), state]:
                    n = turn.get("turn")
                    if not isinstance(n, int) or n < 1:
                        continue
                    if not purge and (turn.get("status") != "completed" or turn.get("parse_errors")
                                      or (turn.get("verification") or {}).get("status") not in ("verified", "adopted")):
                        continue
                    logs = [root / f"{task}.turn-{n}.{ext}" for ext in ("jsonl", "stderr.log")]
                    files = [p for p in logs if local(p, root) and
                             (purge or p.suffix == ".jsonl" or p.stat().st_size == 0)]
                    if purge or dry_run:
                        for item in files:
                            remove(item)
                    else:
                        def persist(fields, turn=turn, path=path, state=state):
                            turn.update(fields)
                            write_json(path, state)
                        release_logs(turn, files, persist, remove)
                for item in dispatch_files(root, state, purge):
                    remove(item)
                if purge:
                    remove(path)
            finally:
                if token:
                    release_lock(lock, token)
        except (OSError, ValueError) as exc:
            result["errors"].append(str(exc))
    if purge and include_reports:
        for path in (root / "reports").glob("*.md"):
            match = re.fullmatch(r"([A-Za-z0-9_-]+)-(?:answer|conversation)-([a-f0-9]{20})\.md", path.name)
            if not match or match[1] in result["skipped"] or not local(path, root):
                continue
            try:
                # Preserve unrelated Markdown and any report the user edited after export.
                if hashlib.sha256(path.read_bytes()).hexdigest()[:20] == match[2]:
                    remove(path)
                else:
                    result["skipped"].append(path.name)
            except OSError as exc:
                result["errors"].append(str(exc))
    return result
