"""OpenCode backend selection and shared service lifecycle."""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import processes
import storage

KNOWN_BACKENDS = ("service", "server", "standalone")

def command_prefix(explicit: Optional[str]) -> list:
    """Resolve the OpenCode invocation prefix; a .py path runs under the current interpreter."""
    if explicit:
        candidate = Path(explicit).expanduser().resolve(strict=True)
        if candidate.suffix.lower() in (".ps1", ".cmd", ".bat"):
            raise ValueError("Pass the actual opencode executable, not a shell shim")
        if candidate.suffix.lower() == ".py":
            return [sys.executable, str(candidate)]
        return [str(candidate)]
    candidate = shutil.which("opencode.exe" if os.name == "nt" else "opencode")
    if candidate:
        return [candidate]
    if os.name == "nt":
        for fallback in (
            Path(os.environ.get("APPDATA", "")) / "npm/node_modules/@opencode/cli/bin/opencode.exe",
            Path.home() / ".opencode/bin/opencode.exe",
        ):
            if fallback.is_file():
                return [str(fallback)]
    else:
        fallback = Path.home() / ".opencode/bin/opencode"
        if fallback.is_file():
            return [str(fallback)]
    raise ValueError("OpenCode executable not found; provide --opencode with its absolute path")


def validate_server(url: str) -> str:
    """Validate an explicit backend URL: root-path HTTP(S) loopback only, without credentials."""
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("--server URL is malformed") from exc
    if parsed.scheme not in ("http", "https"):
        raise ValueError("--server must use http or https")
    if parsed.username or parsed.password or "@" in (parsed.netloc or ""):
        raise ValueError("--server must not embed credentials")
    if parsed.path not in ("", "/") or parsed.params or parsed.query or parsed.fragment:
        raise ValueError("--server must not include a path, query or fragment")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("--server port is out of range")
    host = parsed.hostname
    if not host:
        raise ValueError("--server must include a host")
    if host.lower() != "localhost":
        try:
            address = ipaddress.ip_address(host)
        except ValueError as exc:
            raise ValueError("--server must point at localhost or a loopback address") from exc
        if not address.is_loopback:
            raise ValueError("--server must point at localhost or a loopback address")
    return url.rstrip("/")


def validate_backend(backend: Optional[dict]) -> dict:
    """Validate a backend descriptor, including a server URL loaded from disk."""
    if not backend:
        return {"kind": "standalone", "server": None}
    kind = backend.get("kind")
    if kind not in KNOWN_BACKENDS:
        raise ValueError(f"Unknown recorded backend kind: {kind!r}")
    if kind == "server":
        server = backend.get("server")
        if not server:
            raise ValueError("Recorded server backend has no URL")
        return {"kind": "server", "server": validate_server(server)}
    return {"kind": kind, "server": None}


def describe_backend(backend: Optional[dict]) -> dict:
    """Normalise a possibly legacy backend descriptor for reporting."""
    if not backend:
        return {"kind": "standalone", "server": None}
    return {"kind": backend.get("kind", "standalone"), "server": backend.get("server")}


def backend_from_args(args: argparse.Namespace) -> dict:
    """Build the backend descriptor recorded in task state."""
    if args.standalone:
        return {"kind": "standalone", "server": None}
    if args.server:
        return {"kind": "server", "server": validate_server(args.server)}
    return {"kind": "service", "server": None}


def _opencode_config_service_path() -> Path:
    base = Path(os.environ["XDG_CONFIG_HOME"]) if os.environ.get("XDG_CONFIG_HOME") else (Path.home() / ".config")
    return base / "opencode" / "service.json"


def _opencode_state_service_path() -> Path:
    base = Path(os.environ["XDG_STATE_HOME"]) if os.environ.get("XDG_STATE_HOME") else (Path.home() / ".local" / "state")
    return base / "opencode" / "service.json"


def is_real_opencode_prefix(prefix: list) -> bool:
    """True when prefix invokes the real OpenCode binary rather than a Python test double."""
    if not prefix:
        return False
    first = Path(str(prefix[0])).name.lower()
    return first in ("opencode", "opencode.exe")


def service_disabled() -> bool:
    """True when OpenCode's user config explicitly disables the shared background service."""
    try:
        data = json.loads(_opencode_config_service_path().read_text(encoding="utf-8"))
        return isinstance(data, dict) and data.get("disabled") is True
    except (OSError, ValueError):
        return False


def read_live_service() -> Optional[dict]:
    """Return {url, password, pid} when a live local OpenCode background service is recorded."""
    try:
        data = json.loads(_opencode_state_service_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    pid = data.get("pid")
    url = data.get("url")
    if not isinstance(pid, int) or not processes.pid_alive(pid) or not isinstance(url, str) or not url.strip():
        return None
    try:
        validated = validate_server(url.strip())
    except ValueError:
        return None
    password = data.get("password") if isinstance(data.get("password"), str) and data.get("password") else None
    return {"url": validated, "password": password, "pid": pid}


def service_env(base_env: Optional[dict], password: Optional[str]) -> Optional[dict]:
    """Attach the local service password via environment only (never argv or state files)."""
    if not password:
        return base_env
    env = dict(os.environ if base_env is None else base_env)
    env["OPENCODE_PASSWORD"] = password
    env["OPENCODE_SERVER_PASSWORD"] = password
    return env


def managed_service_marker(state_dir: Path) -> Path:
    return Path(state_dir) / "locks" / "service-owner.json"


def lifecycle_lock(root):
    return storage.file_lock(root / "locks" / "service.lock", timeout=40)


@contextmanager
def connect(prefix, state_dir, workspace, backend):
    """Keep shutdown out until a new client has registered its activity."""
    if backend.get("kind", "service") != "service" or not is_real_opencode_prefix(prefix):
        yield None
        return
    with lifecycle_lock(state_dir):
        yield _ensure_service(prefix, state_dir, workspace) if service_disabled() else None


def _ensure_service(prefix, state_dir, workspace):
    """Reuse a live service without claiming it."""
    live = read_live_service()
    if live:
        return live
    code, _, _, timed_out = processes.run_blocking(prefix + ["service", "start"], workspace, 30)
    if code or timed_out:
        return None
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        live = read_live_service()
        if live:
            identity = processes.process_identity(live["pid"])
            if identity:
                storage.write_json(managed_service_marker(state_dir), {
                    "pid": live["pid"], "url": live["url"], "identity": identity})
            return live
        time.sleep(.1)
    return None


def stop_blocker(root):
    for path in root.glob("*.json"):
        try:
            state = storage.read_json(path)
        except FileNotFoundError:
            continue
        if (state.get("status") == "running" and
                (state.get("backend") or {}).get("kind", "service") == "service" and
                any(processes.pid_alive(state.get(key)) for key in ("wrapper_pid", "child_pid"))):
            return "a running delegated task"
    for path in (root / "watch").glob("*.json"):
        try:
            if processes.pid_alive(storage.read_json(path).get("pid")):
                return "an open TUI viewer window"
        except FileNotFoundError:
            continue
    return None


def maybe_stop_managed_service(prefix: list, state_dir: Path) -> bool:
    if not is_real_opencode_prefix(prefix) or not service_disabled():
        return False
    marker = managed_service_marker(state_dir)
    with lifecycle_lock(state_dir):
        if not marker.exists() or stop_blocker(state_dir):
            return False
        owner = storage.read_json(marker)
        live = read_live_service()
        if not (live and owner.get("url") == live["url"] and owner.get("pid") == live["pid"]
                and owner.get("identity") and owner["identity"] == processes.process_identity(live["pid"])):
            return False
        code, _, _, timed_out = processes.run_blocking(prefix + ["service", "stop"], str(state_dir), 20)
        if code or timed_out:
            return False
        marker.unlink(missing_ok=True)
        return True


def control(action, root):
    """An explicit administrative stop may also target an external service."""
    with lifecycle_lock(root):
        if action == "stop":
            blocker = stop_blocker(root)
            if blocker:
                raise RuntimeError(f"Shared service has {blocker}; refusing to stop it")
        result = cli(["service", action])
        if action == "stop":
            managed_service_marker(root).unlink(missing_ok=True)
        return result


def backend_flags(backend: Optional[dict]) -> list:
    """Return the CLI flags selecting a previously recorded backend."""
    kind = (backend or {}).get("kind", "standalone")
    if kind == "standalone":
        return ["--standalone"]
    if kind == "server":
        return ["--server", (backend or {}).get("server", "")]
    return []


def cli(args, timeout=60, *, use_live_service=False):
    prefix = command_prefix(os.environ.get('OC_DELEGATE_OPENCODE'))
    env = processes.child_env()
    extra = []
    if use_live_service and is_real_opencode_prefix(prefix) and service_disabled():
        live = read_live_service()
        if live:
            extra = ['--server', live['url']]
            env = service_env(env, live.get('password'))
    proc = subprocess.run([*prefix, *args, *extra], stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8',
                          errors='replace', timeout=timeout, creationflags=processes.NO_WINDOW, env=env)
    if proc.returncode:
        raise RuntimeError(f'OpenCode exited {proc.returncode}: {(proc.stderr or proc.stdout)[:1000]}')
    return {'exit_code': proc.returncode, 'stdout': proc.stdout, 'stderr': proc.stderr[:1000]}
