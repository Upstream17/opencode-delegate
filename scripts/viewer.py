"""TUI launcher, workspace windows and bridge requests."""
from __future__ import annotations

import json
import os
import secrets
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import processes
import service
import storage

SKILL_DIR = Path(__file__).resolve().parent.parent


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
            ready = storage.read_json(ready_path)
            pid = ready.get('pid')
            if ready.get('token') == token and isinstance(pid, int) and pid > 0 and processes.pid_alive(pid):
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
        while processes.process_identity(pid) == identity:
            time.sleep(.5)
        try:
            on_exit()
        except (OSError, RuntimeError, ValueError):
            pass
    threading.Thread(target=_poll, daemon=True, name='delegate-viewer-watch').start()


VIEWER_SUPPORTED = detect_terminal_launcher() is not None
WATCH_DEFAULT = (
    VIEWER_SUPPORTED
    and os.environ.get('OC_DELEGATE_WATCH', '1' if sys.platform == 'win32' else '0').lower()
    not in ('0', 'false', 'no')
)


def owned_viewer(record):
    identity = record.get('identity')
    return bool(identity and processes.process_identity(record.get('pid', 0)) == identity)


def close_viewer(record):
    if not owned_viewer(record):
        raise RuntimeError('Viewer identity is missing or changed; refusing to terminate an unverified PID')
    pid = record['pid']
    if os.name == 'nt':
        result = subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True,
                                encoding='utf-8', errors='replace', timeout=15, creationflags=processes.NO_WINDOW)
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
    key = storage.workspace_key(workspace)
    return storage.STATE_ROOT / 'watch' / (key + '.json'), storage.bridge_dir(storage.STATE_ROOT, workspace)


def switch_tab(record, bridge, session_id, timeout=8):
    command_id = secrets.token_hex(16)
    storage.write_json(bridge / 'request.json', {'id': command_id, 'token': record['token'],
                        'session_id': session_id, 'workspace': record['workspace']})
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            reply = storage.read_json(bridge / 'reply.json')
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
        raise RuntimeError('TUI viewer is not available on this platform/environment; use oc_inspect(status), oc_wait or oc_result')
    cmd, _script = build_terminal_command(chosen, opencode_args, workspace, env, bridge, token)
    if chosen['kind'] == 'windows_console':
        proc = processes.reap_later(subprocess.Popen(cmd, cwd=workspace, env=env, close_fds=True,
                                creationflags=getattr(subprocess, 'CREATE_NEW_CONSOLE', 0)), on_exit=on_exit)
        identity = processes.process_identity(proc.pid)
        if not identity:
            raise RuntimeError('TUI exited before its identity could be recorded')
        return proc.pid, identity
    processes.reap_later(subprocess.Popen(cmd, cwd=workspace, env=env, close_fds=True, start_new_session=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    viewer_pid = wait_for_bridge_ready(bridge, token, timeout=15)
    identity = processes.process_identity(viewer_pid)
    if not identity:
        raise RuntimeError('TUI exited before its identity could be recorded')
    watch_pid_exit(viewer_pid, identity, on_exit)
    return viewer_pid, identity


def watch(task, force=False):
    if not VIEWER_SUPPORTED:
        raise RuntimeError(
            'TUI viewer is not available on this platform/environment (no supported terminal launcher); '
            'use oc_inspect(status), oc_wait or oc_result'
        )
    state = storage.read_state(task)
    workspace = state['workspace']
    session_id = state.get('session_id')
    if not session_id or state.get('observed_session_id') != session_id:
        raise RuntimeError('Session has not been observed in worker output yet; use oc_watch after activity starts')
    path, bridge = viewer_files(workspace)
    prefix = service.command_prefix(os.environ.get('OC_DELEGATE_OPENCODE'))
    backend = state.get('backend') or {}
    lock = storage.STATE_ROOT / 'locks' / ('viewer-' + path.stem + '.lock')
    with storage.file_lock(lock), service.connect(prefix, storage.STATE_ROOT, workspace, backend) as managed_service:
        explicit_server = managed_service['url'] if managed_service else backend.get('server')
        record = storage.read_json(path) if path.exists() else {}
        if record and owned_viewer(record):
            if force or (explicit_server and record.get('server_url') != explicit_server):
                close_viewer(record)
            else:
                if record.get('bridge_version') != 2:
                    raise RuntimeError('Close the old TUI and run oc_watch again to enable confirmed takeover')
                reply = switch_tab(record, bridge, session_id)
                record.update(task=task, session_id=session_id)
                storage.write_json(path, record)
                return {'action': 'selected_tab', 'pid': record['pid'], 'session_id': session_id,
                        'workspace': workspace, 'ack': reply}
        elif record and processes.pid_alive(record.get('pid')):
            raise RuntimeError('Recorded PID has an unverified identity; window was preserved')
        # Do not silently kill pre-upgrade windows recorded only by task/PID.
        for legacy in (storage.STATE_ROOT / 'watch').glob('*.json'):
            if legacy == path:
                continue
            old = storage.read_json(legacy)
            if (old.get('workspace') and storage.workspace_key(old['workspace']) == path.stem
                    and processes.pid_alive(old.get('pid'))):
                raise RuntimeError('A pre-upgrade TUI is still open. Close that window once, then call oc_watch')
        bridge.mkdir(parents=True, exist_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        token = secrets.token_hex(24)
        env = processes.child_env()
        if managed_service and managed_service.get('password'):
            env = service.service_env(env, managed_service['password'])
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
        on_exit = (lambda: service.maybe_stop_managed_service(prefix, storage.STATE_ROOT)) if managed_service else None
        viewer_pid, identity = launch_viewer(args, workspace, env, bridge, token, on_exit=on_exit)
        record = {'bridge_version': 2, 'task': task, 'pid': viewer_pid, 'workspace': workspace, 'session_id': session_id,
                  'identity': identity, 'token': token, 'opened_at': storage.utc_now(),
                  'server_url': explicit_server}
        try:
            storage.write_json(path, record)
        except Exception:
            close_viewer(record)
            raise
        reply = switch_tab(record, bridge, session_id, timeout=20)
        return {'action': 'opened', 'pid': viewer_pid, 'session_id': session_id,
                'workspace': workspace, 'ack': reply}


def unwatch(task):
    state = storage.read_state(task)
    path, _ = viewer_files(state['workspace'])
    with storage.file_lock(storage.STATE_ROOT / 'locks' / ('viewer-' + path.stem + '.lock')):
        if not path.exists():
            return {'action': 'none', 'message': 'No managed window for this workspace'}
        record = storage.read_json(path)
        if owned_viewer(record):
            close_viewer(record)
        elif processes.pid_alive(record.get('pid')):
            raise RuntimeError('Viewer identity changed; registry preserved')
        path.unlink()
        prefix = service.command_prefix(os.environ.get('OC_DELEGATE_OPENCODE'))
        service.maybe_stop_managed_service(prefix, storage.STATE_ROOT)
        return {'action': 'closed', 'pid': record['pid']}
