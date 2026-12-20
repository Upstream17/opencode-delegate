"""MCP orchestration. Task execution, validation and status remain in delegate.py."""
from __future__ import annotations

import argparse
from collections import deque
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import string
import subprocess
import sys
import threading
import time

import delegate

SKILL_DIR = Path(__file__).resolve().parent.parent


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
# Worker model for a task that names none, resolved by resolve_model(): OC_DELEGATE_MODEL first,
# then the default model in OpenCode's own configuration, then none at all (OpenCode picks and the
# verification adopts the route it actually used).
DEFAULT_MODEL = os.environ.get('OC_DELEGATE_MODEL') or None
def detect_terminal_launcher(platform=None, env=None, which=None):
    """Detect an interactive terminal launcher for the TUI viewer, or None if unavailable.

    Windows uses native CREATE_NEW_CONSOLE. macOS and Linux look for an explicit
    OC_DELEGATE_TERMINAL override first, then modern direct-spawn terminals that inherit
    environment variables cleanly, falling back to OS-native terminals.
    """
    plat = sys.platform if platform is None else platform
    environ = os.environ if env is None else env
    find = shutil.which if which is None else which
    if plat == 'win32':
        return {'kind': 'windows_console', 'executable': None}

    override = (environ.get('OC_DELEGATE_TERMINAL') or '').strip()
    if plat == 'darwin':
        if override:
            low = override.lower()
            if low in ('terminal', 'terminal.app'):
                osa = find('osascript')
                return {'kind': 'macos_terminal', 'executable': osa} if osa else None
            if low in ('iterm', 'iterm2', 'iterm.app'):
                osa = find('osascript')
                return {'kind': 'macos_iterm2', 'executable': osa} if osa else None
            exe = find(override)
            if exe:
                kind = Path(exe).name.lower().replace('-', '_')
                return {'kind': kind if kind in ('wezterm', 'kitty', 'alacritty', 'ghostty') else 'generic',
                        'executable': exe}
            return None
        for name in ('wezterm', 'kitty', 'alacritty', 'ghostty'):
            exe = find(name)
            if exe:
                return {'kind': name, 'executable': exe}
        osa = find('osascript')
        if osa:
            if Path('/Applications/iTerm.app').exists():
                return {'kind': 'macos_iterm2', 'executable': osa}
            return {'kind': 'macos_terminal', 'executable': osa}
        return None

    if plat.startswith('linux'):
        if not (environ.get('DISPLAY') or environ.get('WAYLAND_DISPLAY')):
            return None
        candidates = [override] if override else [
            'kitty', 'wezterm', 'alacritty', 'ghostty', 'gnome-terminal',
            'konsole', 'xfce4-terminal', 'foot', 'x-terminal-emulator', 'xterm',
        ]
        known = {
            'kitty': 'kitty', 'wezterm': 'wezterm', 'alacritty': 'alacritty', 'ghostty': 'ghostty',
            'gnome-terminal': 'gnome_terminal', 'konsole': 'konsole',
            'xfce4-terminal': 'xfce4_terminal', 'foot': 'foot',
            'x-terminal-emulator': 'x_terminal_emulator', 'xterm': 'xterm',
        }
        for name in candidates:
            if not name:
                continue
            exe = find(name)
            if exe:
                base = Path(exe).name.lower()
                return {'kind': known.get(base, 'generic'), 'executable': exe}
        return None

    return None


def _write_posix_launch_script(bridge, token, workspace, opencode_args, env):
    """Write a 0700 self-deleting launcher script so secrets stay out of AppleScript/argv."""
    script_path = Path(bridge) / f'launch-{token[:12]}.sh'
    exported_keys = (
        'OPENCODE_CLI_CONFIG_CONTENT', 'OPENCODE_PASSWORD', 'OPENCODE_SERVER_PASSWORD',
        'OC_DELEGATE_BRIDGE', 'OC_DELEGATE_BRIDGE_TOKEN', 'OC_DELEGATE_BRIDGE_WORKSPACE',
    )
    lines = ['#!/bin/sh', 'rm -f -- "$0"']
    for key in exported_keys:
        val = env.get(key)
        if val is not None:
            lines.append(f'export {key}={shlex.quote(str(val))}')
    lines.append(f'cd {shlex.quote(str(workspace))} || exit 1')
    lines.append('exec ' + ' '.join(shlex.quote(str(a)) for a in opencode_args))
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    try:
        os.chmod(script_path, 0o700)
    except OSError:
        pass
    return script_path


def build_terminal_command(launcher, opencode_args, workspace, env, bridge, token):
    """Build the OS terminal invocation for a detected launcher.

    Returns (command_list, helper_script_path_or_None). Direct-spawn terminals inherit `env`
    natively; AppleScript terminals run a 0700 self-deleting script to keep secrets off argv.
    """
    kind = launcher['kind']
    exe = launcher.get('executable')
    ws = str(workspace)
    args = [str(a) for a in opencode_args]
    if kind == 'windows_console':
        return args, None
    if kind == 'wezterm':
        return [exe, 'start', '--cwd', ws, '--', *args], None
    if kind == 'kitty':
        return [exe, '--directory', ws, *args], None
    if kind == 'alacritty':
        return [exe, '--working-directory', ws, '-e', *args], None
    if kind == 'ghostty':
        return [exe, f'--working-directory={ws}', '-e', *args], None
    if kind == 'gnome_terminal':
        return [exe, f'--working-directory={ws}', '--', *args], None
    if kind == 'konsole':
        return [exe, '--workdir', ws, '-e', *args], None
    if kind == 'xfce4_terminal':
        cmd_str = ' '.join(shlex.quote(a) for a in args)
        return [exe, f'--working-directory={ws}', '-e', cmd_str], None
    if kind == 'foot':
        return [exe, '-D', ws, *args], None
    if kind in ('xterm', 'x_terminal_emulator', 'generic'):
        return [exe, '-e', *args], None
    if kind in ('macos_terminal', 'macos_iterm2'):
        script = _write_posix_launch_script(bridge, token, ws, args, env)
        quoted = shlex.quote(str(script)).replace('\\', '\\\\').replace('"', '\\"')
        if kind == 'macos_iterm2':
            apple = (
                'tell application "iTerm"\n'
                '  activate\n'
                f'  create window with default profile command "{quoted}"\n'
                'end tell'
            )
        else:
            apple = (
                'tell application "Terminal"\n'
                '  activate\n'
                f'  do script "{quoted}"\n'
                'end tell'
            )
        return [exe, '-e', apple], script
    raise RuntimeError(f'Unsupported terminal launcher kind: {kind}')


def wait_for_bridge_ready(bridge, token, timeout=15):
    """Wait for the injected TUI plugin to report its real PID in ready.json."""
    ready_path = Path(bridge) / 'ready.json'
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            ready = read_json(ready_path)
            pid = ready.get('pid')
            if ready.get('token') == token and isinstance(pid, int) and pid > 0 and delegate.pid_alive(pid):
                return pid
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            pass
        time.sleep(.1)
    raise RuntimeError('TUI window did not report readiness in bridge/ready.json')


def watch_pid_exit(pid, identity, on_exit):
    """Watch an external viewer PID (macOS/Linux terminal child) and invoke on_exit when it ends."""
    if on_exit is None:
        return
    def _poll():
        while process_identity(pid) == identity:
            time.sleep(.5)
        try:
            on_exit()
        except Exception:
            pass
    threading.Thread(target=_poll, daemon=True, name='delegate-viewer-watch').start()


VIEWER_SUPPORTED = detect_terminal_launcher() is not None
WATCH_DEFAULT = (
    VIEWER_SUPPORTED
    and os.environ.get('OC_DELEGATE_WATCH', '1' if sys.platform == 'win32' else '0').lower()
    not in ('0', 'false', 'no')
)
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

def _model_from_config_sources(sources):
    """Pick the default model out of `opencode debug config` sources.

    OpenCode lists every configuration source, so the last one that names a model wins (a project
    opencode.json overrides the global one). A model written as "provider/model" is echoed back as
    a {"providerID", "model"} object, so both shapes are accepted.
    """
    chosen = None
    if not isinstance(sources, list):
        return None
    for source in sources:
        info = source.get('info') if isinstance(source, dict) else None
        if not isinstance(info, dict):
            continue
        model = info.get('model')
        if isinstance(model, str) and model.strip():
            chosen = model.strip()
            continue
        if not isinstance(model, dict):
            continue
        provider, name = model.get('providerID'), model.get('model')
        if not (isinstance(provider, str) and provider.strip() and isinstance(name, str) and name.strip()):
            continue
        route = provider.strip() + '/' + name.strip()
        variant = model.get('variant')
        chosen = route + ('#' + variant.strip() if isinstance(variant, str) and variant.strip() else '')
    return chosen


def opencode_default_model(workspace):
    """Read the default model from OpenCode's own configuration. Never writes to it.

    `opencode debug config` resolves global and per-project configuration the way a real OpenCode
    run does. Any failure (older CLI without the subcommand, malformed output, timeout) just means
    "unknown", and the task runs unpinned exactly as before. The read is repeated on every dispatch
    rather than cached: this server can outlive many configuration edits, and a stale default would
    silently outrank the user's own setting.
    """
    try:
        prefix = delegate.command_prefix(os.environ.get('OC_DELEGATE_OPENCODE'))
        code, output, _, timed_out = delegate.run_blocking(prefix + ['debug', 'config'], str(workspace), 15)
        if code == 0 and not timed_out:
            return _model_from_config_sources(json.loads(output))
    except Exception:
        pass
    return None


def resolve_model(requested, workspace):
    """Return (model, source) for a task that may or may not name a model."""
    if requested:
        return requested, 'requested'
    if DEFAULT_MODEL:
        return DEFAULT_MODEL, 'OC_DELEGATE_MODEL'
    found = opencode_default_model(workspace)
    if found:
        return found, 'opencode-config'
    return None, None


def reap_later(proc, on_exit=None):
    # Keep the Popen handle until the detached child exits; never terminate it on MCP shutdown.
    def _wait():
        proc.wait()
        if on_exit is not None:
            try:
                on_exit()
            except Exception:
                pass
    threading.Thread(target=_wait, daemon=True, name='delegate-reaper').start()
    return proc


def child_env():
    env = dict(os.environ)
    env.update(PYTHONIOENCODING='utf-8', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1')
    return env


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def state_file(task):
    delegate.validate_task(task)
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


def workspace_key(workspace):
    return delegate.workspace_key(workspace)


def process_identity(pid):
    """PID plus OS creation time and image path; PID existence alone never authorizes killing."""
    if not delegate.pid_alive(pid):
        return None
    if os.name != 'nt':
        if sys.platform == 'darwin':
            try:
                completed = subprocess.run(
                    ['ps', '-p', str(pid), '-o', 'lstart=,comm='],
                    capture_output=True, encoding='utf-8', errors='replace', timeout=5,
                )
                line = (completed.stdout or '').strip()
                if completed.returncode != 0 or not line:
                    return None
                parts = line.split()
                if len(parts) < 6:
                    return None
                return {'pid': pid, 'created': ' '.join(parts[:5]), 'image': ' '.join(parts[5:])}
            except (OSError, subprocess.SubprocessError):
                return None
        try:
            return {'pid': pid, 'created': Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[19],
                    'image': os.readlink(f'/proc/{pid}/exe')}
        except OSError:
            return None
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return None
        size = wintypes.DWORD(32768)
        image = ctypes.create_unicode_buffer(size.value)
        if not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size)):
            return None
        created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return {'pid': pid, 'created': str(created), 'image': os.path.normcase(image.value)}
    finally:
        kernel.CloseHandle(handle)


def owned_viewer(record):
    identity = record.get('identity')
    return bool(identity and process_identity(record.get('pid', 0)) == identity)


def close_viewer(record):
    if not owned_viewer(record):
        raise RuntimeError('Viewer identity is missing or changed; refusing to terminate an unverified PID')
    pid = record['pid']
    if os.name == 'nt':
        result = subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True,
                                encoding='utf-8', errors='replace', timeout=15, creationflags=NO_WINDOW)
        if result.returncode and owned_viewer(record):
            raise RuntimeError('Could not close viewer: ' + result.stderr[:300])
    else:
        os.kill(pid, 15)
    deadline = time.monotonic() + 5
    while owned_viewer(record) and time.monotonic() < deadline:
        time.sleep(.05)
    if owned_viewer(record):
        raise RuntimeError('Viewer did not exit; registry preserved')


def viewer_files(workspace):
    key = workspace_key(workspace)
    return STATE_ROOT / 'watch' / (key + '.json'), STATE_ROOT / 'bridge' / key


def switch_tab(record, bridge, session_id, timeout=8):
    command_id = secrets.token_hex(16)
    delegate.write_json(bridge / 'request.json', {'id': command_id, 'token': record['token'],
                        'session_id': session_id, 'workspace': record['workspace']})
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            reply = read_json(bridge / 'reply.json')
            if reply.get('id') == command_id and reply.get('token') == record['token']:
                if not reply.get('ok') or reply.get('active_session') != session_id:
                    raise RuntimeError(reply.get('error') or 'TUI did not select the requested tab')
                return {key: reply.get(key) for key in ('ok', 'pid', 'active_session', 'error')} | {
                    'tabs': [tab.get('sessionID') for tab in reply.get('tabs', [])]}
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        if not owned_viewer(record):
            raise RuntimeError('Viewer exited while switching tabs')
        time.sleep(.1)
    raise RuntimeError('No TUI tab acknowledgement; existing window was preserved')


def launch_viewer(opencode_args, workspace, env, bridge, token, on_exit=None, launcher=None):
    """Spawn a managed TUI viewer window and return (viewer_pid, identity)."""
    chosen = launcher or detect_terminal_launcher()
    if not chosen:
        raise RuntimeError('TUI viewer is not available on this platform/environment; use oc_status/oc_wait/oc_result')
    cmd, _script = build_terminal_command(chosen, opencode_args, workspace, env, bridge, token)
    if chosen['kind'] == 'windows_console':
        proc = reap_later(subprocess.Popen(cmd, cwd=workspace, env=env, close_fds=True,
                                creationflags=getattr(subprocess, 'CREATE_NEW_CONSOLE', 0)), on_exit=on_exit)
        identity = process_identity(proc.pid)
        if not identity:
            raise RuntimeError('TUI exited before its identity could be recorded')
        return proc.pid, identity
    reap_later(subprocess.Popen(cmd, cwd=workspace, env=env, close_fds=True, start_new_session=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    viewer_pid = wait_for_bridge_ready(bridge, token, timeout=15)
    identity = process_identity(viewer_pid)
    if not identity:
        raise RuntimeError('TUI exited before its identity could be recorded')
    watch_pid_exit(viewer_pid, identity, on_exit)
    return viewer_pid, identity


def watch(task, force=False):
    if not VIEWER_SUPPORTED:
        raise RuntimeError(
            'TUI viewer is not available on this platform/environment (no supported terminal launcher); '
            'use oc_status/oc_wait/oc_result'
        )
    state = read_state(task)
    workspace = state['workspace']
    session_id = state.get('session_id')
    if not session_id or state.get('observed_session_id') != session_id:
        raise RuntimeError('Session has not been observed in worker output yet; use oc_watch after activity starts')
    path, bridge = viewer_files(workspace)
    prefix = delegate.command_prefix(os.environ.get('OC_DELEGATE_OPENCODE'))
    backend = state.get('backend') or {}
    managed_service = None
    explicit_server = None
    if backend.get('kind') == 'server' and backend.get('server'):
        explicit_server = backend['server']
    elif backend.get('kind', 'service') == 'service':
        managed_service = delegate.ensure_managed_service(prefix, STATE_ROOT, workspace)
        if managed_service:
            explicit_server = managed_service['url']
    with file_lock(STATE_ROOT / 'locks' / ('viewer-' + workspace_key(workspace) + '.lock')):
        record = read_json(path) if path.exists() else {}
        if record and owned_viewer(record):
            if force or (explicit_server and record.get('server_url') != explicit_server):
                close_viewer(record)
            else:
                reply = switch_tab(record, bridge, session_id)
                record.update(task=task, session_id=session_id)
                delegate.write_json(path, record)
                return {'action': 'selected_tab', 'pid': record['pid'], 'session_id': session_id,
                        'workspace': workspace, 'ack': reply}
        elif record and delegate.pid_alive(record.get('pid')):
            raise RuntimeError('Recorded PID has an unverified identity; window was preserved')
        # Do not silently kill pre-upgrade windows recorded only by task/PID.
        for legacy in (STATE_ROOT / 'watch').glob('*.json'):
            if legacy == path:
                continue
            old = read_json(legacy)
            if (old.get('workspace') and workspace_key(old['workspace']) == workspace_key(workspace)
                    and delegate.pid_alive(old.get('pid'))):
                raise RuntimeError('A pre-upgrade TUI is still open. Close that window once, then call oc_watch')
        bridge.mkdir(parents=True, exist_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        token = secrets.token_hex(24)
        env = child_env()
        if managed_service and managed_service.get('password'):
            env = delegate.service_env(env, managed_service['password'])
        config = json.loads(env.get('OPENCODE_CLI_CONFIG_CONTENT') or '{}')
        plugins = list(config.get('plugins') or [])
        plugin = (SKILL_DIR / 'bridge').as_uri()
        if plugin not in plugins:
            plugins.append(plugin)
        config.update(plugins=plugins, tabs={**(config.get('tabs') or {}), 'mode': 'on'})
        env.update(OPENCODE_CLI_CONFIG_CONTENT=json.dumps(config), OC_DELEGATE_BRIDGE=str(bridge),
                   OC_DELEGATE_BRIDGE_TOKEN=token, OC_DELEGATE_BRIDGE_WORKSPACE=workspace)
        extra = ['--server', explicit_server] if explicit_server else []
        args = [*prefix, *extra, '--session', session_id, workspace]
        on_exit = (lambda: delegate.maybe_stop_managed_service(prefix, STATE_ROOT)) if managed_service else None
        viewer_pid, identity = launch_viewer(args, workspace, env, bridge, token, on_exit=on_exit)
        record = {'task': task, 'pid': viewer_pid, 'workspace': workspace, 'session_id': session_id,
                  'identity': identity, 'token': token, 'opened_at': delegate.utc_now(),
                  'server_url': explicit_server}
        try:
            delegate.write_json(path, record)
        except Exception:
            close_viewer(record)
            raise
        reply = switch_tab(record, bridge, session_id, timeout=20)
        return {'action': 'opened', 'pid': viewer_pid, 'session_id': session_id,
                'workspace': workspace, 'ack': reply}


def unwatch(task):
    state = read_state(task)
    path, _ = viewer_files(state['workspace'])
    with file_lock(STATE_ROOT / 'locks' / ('viewer-' + workspace_key(state['workspace']) + '.lock')):
        if not path.exists():
            return {'action': 'none', 'message': 'No managed window for this workspace'}
        record = read_json(path)
        if owned_viewer(record):
            close_viewer(record)
        elif delegate.pid_alive(record.get('pid')):
            raise RuntimeError('Viewer identity changed; registry preserved')
        path.unlink()
        prefix = delegate.command_prefix(os.environ.get('OC_DELEGATE_OPENCODE'))
        delegate.maybe_stop_managed_service(prefix, STATE_ROOT)
        return {'action': 'closed', 'pid': record['pid']}


def spawn(action, task, workspace, model, prompt_file, startup, dispatch_id, session_id=None, flags=()):
    logs = STATE_ROOT / 'logs'
    logs.mkdir(parents=True, exist_ok=True)
    args = [sys.executable, str(SKILL_DIR / 'scripts/delegate.py'), action, '--workspace', workspace,
            '--state-dir', str(STATE_ROOT), '--task', task,
            '--prompt-file', str(prompt_file), '--startup-file', str(startup), '--dispatch-id', dispatch_id]
    if model:
        args += ['--model', model]
    if session_id:
        args += ['--session-id', session_id]
    args += list(flags)
    if os.environ.get('OC_DELEGATE_OPENCODE'):
        args += ['--opencode', os.environ['OC_DELEGATE_OPENCODE']]
    creationflags = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS) if os.name == 'nt' else 0
    # Close parent handles after spawn; each dispatch has its own immutable prompt and logs.
    with (logs / (dispatch_id + '.out.log')).open('wb') as out, (logs / (dispatch_id + '.err.log')).open('wb') as err:
        return reap_later(subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=out, stderr=err, close_fds=True, env=child_env(),
                                creationflags=creationflags, start_new_session=os.name != 'nt'))


def dispatch(action, args):
    task = args['task']
    delegate.validate_task(task)
    prompt = args['prompt']
    if not prompt.strip():
        raise ValueError('Prompt must not be empty')
    flags = []
    with file_lock(STATE_ROOT / 'locks' / ('dispatch-' + task + '.lock')):
        if action == 'run':
            supplied = Path(args['workspace']).expanduser()
            if not supplied.is_absolute():
                raise ValueError('Workspace must be absolute')
            workspace = str(supplied.resolve(strict=True))
            if not Path(workspace).is_dir():
                raise ValueError('Workspace must be a directory')
            if state_file(task).exists():
                raise ValueError('Task already exists; choose a new task name')
            model, model_source = resolve_model(args.get('model'), workspace)
            session_id = 'ses_' + ''.join(secrets.choice(string.ascii_letters + string.digits) for _ in range(26))
        else:
            state = read_state(task)
            workspace = state['workspace']
            model = args.get('model') or state['model']
            model_source = 'recorded'
            session_id = state['session_id']
            backend = delegate.validate_backend(state.get('backend'))
            flags += delegate.backend_flags(backend)
            if action == 'recover':
                if args.get('acknowledge_inspected') is not True:
                    raise ValueError('Recovery requires acknowledge_inspected=true after inspection')
                flags += ['--acknowledge-inspected']
                if backend['kind'] in ('service', 'server'):
                    if args.get('acknowledge_session_idle') is not True:
                        raise ValueError('Recovery requires acknowledge_session_idle=true after checking the server')
                    flags += ['--acknowledge-session-idle']
            validation = argparse.Namespace(action=action, model=model,
                acknowledge_inspected=args.get('acknowledge_inspected', False),
                acknowledge_session_idle=args.get('acknowledge_session_idle', False))
            delegate._validate_continuation(state, validation, Path(workspace), backend)
        dispatch_id = secrets.token_hex(16)
        folder = STATE_ROOT / 'tasks' / task / dispatch_id
        folder.mkdir(parents=True)
        prompt_path = folder / 'prompt.txt'
        prompt_path.write_text(prompt, encoding='utf-8')
        startup = folder / 'startup.json'
        proc = spawn(action, task, workspace, model, prompt_path, startup, dispatch_id,
                     session_id if action == 'run' else None, flags)
        deadline = time.monotonic() + 15
        while not startup.exists():
            if proc.poll() is not None:
                raise RuntimeError(f'Worker exited before accepting dispatch; see {STATE_ROOT / "logs" / (dispatch_id + ".out.log")}')
            if time.monotonic() >= deadline:
                return {'accepted': None, 'task': task, 'pid': proc.pid, 'dispatch_id': dispatch_id,
                        'startup_path': str(startup), 'message': 'Startup unconfirmed; inspect receipt/status before retrying'}
            time.sleep(.05)
        receipt = read_json(startup)
        if receipt.get('dispatch_id') != dispatch_id or not receipt.get('accepted'):
            raise RuntimeError(receipt.get('error') or 'Worker did not acknowledge this dispatch')
    result = {**receipt, 'session_id': session_id, 'model': model, 'model_source': model_source,
              'startup_path': str(startup)}
    if args.get('watch', WATCH_DEFAULT):
        try:
            if not VIEWER_SUPPORTED:
                watch(task)  # Fail before waiting for activity on a platform with no viewer.
            wait_for_session(task, proc, float(os.environ.get('OC_DELEGATE_SESSION_WAIT', '20')))
            result['watch'] = watch(task)
        except Exception as exc:
            # A cosmetic viewer failure must never make an accepted task look rejected.
            result['watch'] = {'ok': False, 'error': str(exc), 'retry': 'oc_watch' if VIEWER_SUPPORTED else None}
    return result


def wait_for_session(task, proc, timeout):
    deadline = time.monotonic() + min(max(timeout, 0), 60)
    while time.monotonic() < deadline:
        state = read_state(task)
        if state.get('observed_session_id') == state.get('session_id') and state.get('session_id'):
            return state['session_id']
        if state.get('status') != 'running' or proc.poll() is not None:
            raise RuntimeError(state.get('error') or 'Worker ended without observing the reserved session')
        time.sleep(.1)
    raise RuntimeError('Worker accepted, but no matching session activity yet; window deferred')


def usage(task):
    totals = {'turns_with_usage': 0, 'steps': 0, 'context_tokens_estimate': 0,
              'output_tokens_total': 0, 'session_cost_usd': 0.0}
    for path in STATE_ROOT.glob(task + '.turn-*.jsonl'):
        steps = 0
        with path.open(encoding='utf-8', errors='replace') as stream:
            for line in stream:
                if 'step_finish' not in line:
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
                except (ValueError, TypeError, AttributeError):
                    continue
        totals['steps'] += steps
        totals['turns_with_usage'] += bool(steps)
    totals['session_cost_usd'] = round(totals['session_cost_usd'], 6)
    return totals


def status(task, include_usage=True):
    delegate.validate_task(task)
    result = delegate.status_snapshot(argparse.Namespace(task=task, state_dir=str(STATE_ROOT),
                                                        stale_seconds=delegate.DEFAULT_STALE_SECONDS))
    activity = result.get('activity') or {}
    result.update(current_event=activity.get('current_event'), last_tool=activity.get('last_tool'),
                  events=activity.get('event_count'), elapsed_seconds=activity.get('elapsed_seconds'),
                  verified_model=(result.get('verification') or {}).get('verified_model'))
    # Heartbeats are deliberately excluded: wait wakes on meaningful activity or state changes.
    revision_fields = [result.get('state'), result.get('turn'), result.get('events'), result.get('last_tool'),
                       result.get('verification'), result.get('liveness', {}).get('state')]
    result['revision'] = hashlib.sha256(json.dumps(revision_fields, sort_keys=True).encode()).hexdigest()[:24]
    if include_usage:
        result['usage'] = usage(task)
    return result


WAIT_MODES = ('change', 'terminal')
WAIT_DEFAULT_SECONDS = {'change': 30, 'terminal': 3600}
WAIT_MAX_SECONDS = 86400
_wait_shutdown = threading.Event()


def request_shutdown():
    """Release every outstanding oc_wait promptly when the stdio server is closing."""
    _wait_shutdown.set()


def wait(task, after_revision=None, timeout=30, until='change', cancel_event=None):
    if until not in WAIT_MODES:
        raise ValueError('until must be one of: ' + ', '.join(WAIT_MODES))
    if timeout < 0 or timeout > WAIT_MAX_SECONDS:
        raise ValueError(f'timeout_seconds must be between 0 and {WAIT_MAX_SECONDS}')
    deadline = time.monotonic() + timeout
    read_errors = 0
    while True:
        if _wait_shutdown.is_set():
            return {'changed': False, 'timed_out': True, 'shutdown': True}
        if cancel_event is not None and cancel_event.is_set():
            return {'changed': False, 'timed_out': False, 'cancelled': True}
        try:
            snapshot = status(task, include_usage=False)
            read_errors = 0
        except (PermissionError, json.JSONDecodeError):
            read_errors += 1
            if read_errors >= 5 or time.monotonic() >= deadline:
                raise
            cancel_event.wait(.2) if cancel_event is not None else time.sleep(.2)
            continue
        terminal = snapshot['state'] != 'running'
        if terminal or (until == 'change' and snapshot['revision'] != after_revision):
            changed = (snapshot['revision'] != after_revision
                       and not (after_revision is None and snapshot['state'] == 'missing'))
            return {'changed': changed, 'timed_out': False, 'status': snapshot}
        if time.monotonic() >= deadline:
            return {'changed': False, 'timed_out': True, 'status': snapshot}
        cancel_event.wait(.2) if cancel_event is not None else time.sleep(.2)


def cli(args, timeout=60, *, use_live_service=False):
    prefix = delegate.command_prefix(os.environ.get('OC_DELEGATE_OPENCODE'))
    env = child_env()
    extra = []
    if use_live_service and delegate.is_real_opencode_prefix(prefix) and delegate.service_disabled():
        live = delegate.read_live_service()
        if live:
            extra = ['--server', live['url']]
            env = delegate.service_env(env, live.get('password'))
    proc = subprocess.run([*prefix, *args, *extra], capture_output=True, encoding='utf-8',
                          errors='replace', timeout=timeout, creationflags=NO_WINDOW, env=env)
    if proc.returncode:
        raise RuntimeError(f'OpenCode exited {proc.returncode}: {(proc.stderr or proc.stdout)[:1000]}')
    return {'exit_code': proc.returncode, 'stdout': proc.stdout, 'stderr': proc.stderr[:1000]}


def inspect(args):
    """Dispatch the one model-facing read-only inspection tool by action."""
    action = args.get('action')
    allowed = {
        'status': {'task'},
        'tasks': {'offset', 'limit'},
        'sessions': set(),
        'events': {'task', 'tail_lines'},
        'export': {'session_id'},
    }
    if action not in allowed:
        raise ValueError('Unknown oc_inspect action: ' + str(action))
    extra = set(args) - {'action'} - allowed[action]
    if extra:
        raise ValueError('Unexpected argument(s) for oc_inspect action ' + action + ': '
                         + ', '.join(sorted(extra)))
    if action == 'status':
        if 'task' not in args:
            raise ValueError('oc_inspect action=status requires task')
        return status(args['task'])
    if action == 'tasks':
        return call_tool('oc_tasks', {key: args[key] for key in ('offset', 'limit') if key in args})
    if action == 'sessions':
        return call_tool('oc_sessions', {})
    if action == 'events':
        if 'task' not in args:
            raise ValueError('oc_inspect action=events requires task')
        forwarded = {'task': args['task']}
        if 'tail_lines' in args:
            forwarded['tail_lines'] = args['tail_lines']
        return call_tool('oc_read', forwarded)
    if 'session_id' not in args:
        raise ValueError('oc_inspect action=export requires session_id')
    return call_tool('oc_read', {'session_id': args['session_id']})


def call_tool(name, args, cancel_event=None):
    if 'task' in args:
        delegate.validate_task(args['task'])
    if name in ('oc_run', 'oc_continue', 'oc_recover'):
        return dispatch(name.removeprefix('oc_'), args)
    if name == 'oc_inspect':
        return inspect(args)
    # The individual introspection and service branches remain as internal/CLI
    # entry points; the model-facing MCP surface exposes read-only inspection
    # through oc_inspect and viewer control through oc_watch/oc_unwatch.
    if name == 'oc_status':
        return status(args['task'])
    if name == 'oc_wait':
        after_revision = args.get('after_revision')
        # Omitting until is intent-sensitive: a progress waiter passes after_revision;
        # a completion waiter has no prior revision and gets the terminal wait.
        until = args.get('until') or ('change' if after_revision is not None else 'terminal')
        if until not in WAIT_MODES:
            raise ValueError('until must be one of: ' + ', '.join(WAIT_MODES))
        timeout = args.get('timeout_seconds', WAIT_DEFAULT_SECONDS[until])
        return wait(args['task'], after_revision, timeout, until, cancel_event=cancel_event)
    if name == 'oc_result':
        state = read_state(args['task'])
        return {key: state.get(key) for key in ('task', 'status', 'turn', 'session_id', 'exit_code',
            'verified_model', 'acceptance', 'needs_review', 'error', 'text', 'events_path', 'stderr_path')} | {'state': state.get('status')}
    if name == 'oc_watch':
        return watch(args['task'], args.get('force', False))
    if name == 'oc_unwatch':
        return unwatch(args['task'])
    if name == 'oc_tasks':
        rows = []
        for path in STATE_ROOT.glob('*.json'):
            try:
                state = read_json(path)
                if not state.get('task'):
                    continue
                rows.append({key: state.get(key) for key in ('task', 'status', 'session_id', 'model', 'created_at', 'workspace')})
            except (OSError, ValueError, AttributeError):
                continue
        rows.sort(key=lambda row: row.get('created_at') or '', reverse=True)
        offset, limit = args.get('offset', 0), args.get('limit', 40)
        return {'count': len(rows), 'tasks': rows[offset:offset + limit],
                'next_offset': offset + limit if offset + limit < len(rows) else None}
    if name == 'oc_read':
        if bool(args.get('task')) == bool(args.get('session_id')):
            raise ValueError('Provide exactly one of task or session_id')
        if args.get('task'):
            path_value = read_state(args['task']).get('events_path')
            if not path_value:
                raise RuntimeError('No event stream yet')
            path = Path(path_value)
            tail = deque(maxlen=args.get('tail_lines', 20))
            count = 0
            with path.open(encoding='utf-8', errors='replace') as stream:
                for line in stream:
                    count += 1
                    tail.append(line.rstrip('\n')[:8000])
            text = '\n'.join(tail)
            return {'path': str(path), 'total_lines': count, 'tail': text[-32000:], 'truncated': len(text) > 32000}
        result = cli(['session', 'export', args['session_id']], 120, use_live_service=True)
        output = result.pop('stdout')
        return {**result, 'export': output[:32000], 'truncated': len(output) > 32000}
    if name == 'oc_sessions':
        result = cli(['session', 'list'], use_live_service=True)
        return {**result, 'stdout': result['stdout'][:16000]}
    if name == 'oc_service':
        action = args.get('action', 'status')
        if action == 'stop':
            for path in STATE_ROOT.glob('*.json'):
                if path.name == 'service-managed.json':
                    continue
                state = read_json(path)
                if (state.get('status') == 'running'
                        and (state.get('backend') or {}).get('kind') == 'service'
                        and (delegate.pid_alive(state.get('wrapper_pid'))
                             or delegate.pid_alive(state.get('child_pid')))):
                    raise RuntimeError('Shared service has a running delegated task; refusing to stop it')
            watch_dir = STATE_ROOT / 'watch'
            if watch_dir.is_dir():
                for path in watch_dir.glob('*.json'):
                    try:
                        record = read_json(path)
                    except (OSError, ValueError):
                        continue
                    if isinstance(record, dict) and delegate.pid_alive(record.get('pid')):
                        raise RuntimeError(
                            'Shared service has an open TUI viewer window; keep it running until '
                            'the user closes the window (or explicitly requests oc_unwatch)'
                        )
            result = cli(['service', action])
            delegate.managed_service_marker(STATE_ROOT).unlink(missing_ok=True)
            return result
        return cli(['service', action])
    raise ValueError('Unknown tool: ' + name)
