"""MCP dispatch, wait and result routing."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import string
import subprocess
import sys
import threading
import time
from pathlib import Path

import delegate
import history
import processes
import service
import storage
import viewer
import workspace as git_workspace

SKILL_DIR = Path(__file__).resolve().parent.parent
CLIENT_NAME = ''


# Worker model for a task that names none, resolved by resolve_model(): OC_DELEGATE_MODEL first,
# then the default model in OpenCode's own configuration, then none at all (OpenCode picks and the
# verification adopts the route it actually used).
DEFAULT_MODEL = os.environ.get('OC_DELEGATE_MODEL') or None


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
        prefix = service.command_prefix(os.environ.get('OC_DELEGATE_OPENCODE'))
        code, output, _, timed_out = processes.run_blocking(prefix + ['debug', 'config'], str(workspace), 15)
        if code == 0 and not timed_out:
            return _model_from_config_sources(json.loads(output))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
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


def spawn(action, task, workspace, model, prompt_file, startup, dispatch_id, session_id=None, flags=()):
    logs = storage.STATE_ROOT / 'logs'
    logs.mkdir(parents=True, exist_ok=True)
    args = [sys.executable, str(SKILL_DIR / 'scripts/delegate.py'), action, '--workspace', workspace,
            '--state-dir', str(storage.STATE_ROOT), '--task', task,
            '--prompt-file', str(prompt_file), '--startup-file', str(startup), '--dispatch-id', dispatch_id]
    if model:
        args += ['--model', model]
    if session_id:
        args += ['--session-id', session_id]
    args += list(flags)
    if os.environ.get('OC_DELEGATE_OPENCODE'):
        args += ['--opencode', os.environ['OC_DELEGATE_OPENCODE']]
    creationflags = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS) if os.name == 'nt' else 0
    log = logs / (dispatch_id + '.err.log')
    env = processes.child_env()
    env['OC_DELEGATE_CLIENT'] = CLIENT_NAME
    with log.open('wb') as err:
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=err, close_fds=True, env=env,
                                creationflags=creationflags, start_new_session=os.name != 'nt')

    def close_log():
        if not log.stat().st_size:
            log.unlink()
    return processes.reap_later(proc, on_exit=close_log)


def dispatch(action, args):
    task = args['task']
    storage.validate_task(task)
    prompt = args['prompt']
    if not prompt.strip():
        raise ValueError('Prompt must not be empty')
    flags = []
    with storage.file_lock(storage.STATE_ROOT / 'locks' / ('dispatch-' + task + '.lock')):
        if action == 'run':
            supplied = Path(args['workspace']).expanduser()
            if not supplied.is_absolute():
                raise ValueError('Workspace must be absolute')
            workspace = str(supplied.resolve(strict=True))
            if not Path(workspace).is_dir():
                raise ValueError('Workspace must be a directory')
            if storage.state_file(task).exists():
                raise ValueError('Task already exists; choose a new task name')
            model, model_source = resolve_model(args.get('model'), workspace)
            session_id = 'ses_' + ''.join(secrets.choice(string.ascii_letters + string.digits) for _ in range(26))
        else:
            state = storage.read_state(task)
            workspace = state['workspace']
            model = args.get('model') or state['model']
            model_source = 'recorded'
            session_id = state['session_id']
            backend = service.validate_backend(state.get('backend'))
            flags += service.backend_flags(backend)
            inspected = args.get('acknowledge_inspected') is True
            idle = args.get('acknowledge_session_idle') is True
            delegate.validate_continuation(state, action, workspace, model, backend,
                                           acknowledge_inspected=inspected, acknowledge_session_idle=idle)
            if action == 'recover':
                flags.append('--acknowledge-inspected')
                if idle:
                    flags.append('--acknowledge-session-idle')
        dispatch_id = secrets.token_hex(16)
        folder = storage.STATE_ROOT / 'tasks' / task / dispatch_id
        folder.mkdir(parents=True)
        prompt_path = folder / 'prompt.txt'
        prompt_path.write_text(prompt, encoding='utf-8')
        startup = folder / 'startup.json'
        proc = spawn(action, task, workspace, model, prompt_path, startup, dispatch_id,
                     session_id if action == 'run' else None, flags)
        deadline = time.monotonic() + 15
        while not startup.exists():
            if proc.poll() is not None and not startup.exists():
                raise RuntimeError(f'Worker exited before accepting dispatch; see {storage.STATE_ROOT / "logs" / (dispatch_id + ".err.log")}')
            if time.monotonic() >= deadline:
                return {'accepted': None, 'task': task, 'pid': proc.pid, 'dispatch_id': dispatch_id,
                        'startup_path': str(startup), 'message': 'Startup unconfirmed; inspect receipt/status before retrying'}
            time.sleep(.05)
        receipt = storage.read_json(startup)
        # This dispatch has acknowledged reading its immutable prompt.
        try:
            prompt_path.unlink(missing_ok=True)
            startup.unlink(missing_ok=True)
            folder.rmdir()
        except OSError:
            pass
        if receipt.get('dispatch_id') != dispatch_id or not receipt.get('accepted'):
            raise RuntimeError(receipt.get('error') or 'Worker did not acknowledge this dispatch')
    result = {**receipt, 'session_id': session_id, 'model': model, 'model_source': model_source,
              'workspace': workspace}
    if args.get('watch', viewer.WATCH_DEFAULT):
        try:
            if not viewer.VIEWER_SUPPORTED:
                viewer.watch(task)  # Fail before waiting for activity on a platform with no viewer.
            wait_for_session(task, proc, float(os.environ.get('OC_DELEGATE_SESSION_WAIT', '20')))
            result['watch'] = viewer.watch(task)
        except Exception as exc:
            # A cosmetic viewer failure must never make an accepted task look rejected.
            result['watch'] = {'ok': False, 'error': str(exc), 'retry': 'oc_watch' if viewer.VIEWER_SUPPORTED else None}
    return result


def wait_for_session(task, proc, timeout):
    deadline = time.monotonic() + min(max(timeout, 0), 60)
    while time.monotonic() < deadline:
        state = storage.read_state(task)
        if state.get('observed_session_id') == state.get('session_id') and state.get('session_id'):
            return state['session_id']
        if state.get('status') != 'running' or proc.poll() is not None:
            raise RuntimeError(state.get('error') or 'Worker ended without observing the reserved session')
        time.sleep(.1)
    raise RuntimeError('Worker accepted, but no matching session activity yet; window deferred')


def status(task, include_usage=True):
    result = delegate.status_snapshot(task, storage.STATE_ROOT, include_usage=include_usage)
    activity = result.get('activity') or {}
    result.update(current_event=activity.get('current_event'), last_tool=activity.get('last_tool'),
                  events=activity.get('event_count'), elapsed_seconds=activity.get('elapsed_seconds'),
                  verified_model=(result.get('verification') or {}).get('verified_model'))
    # Heartbeats are deliberately excluded: wait wakes on meaningful activity or state changes.
    revision_fields = [result.get('state'), result.get('turn'), result.get('events'), result.get('last_tool'),
                       result.get('verification'), result.get('liveness', {}).get('state')]
    result['revision'] = hashlib.sha256(json.dumps(revision_fields, sort_keys=True).encode()).hexdigest()[:24]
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


def outcome(state):
    result = {k: state.get(k) for k in ('task', 'status', 'turn', 'session_id', 'exit_code',
              'verified_model', 'needs_review', 'error', 'text', 'workspace',
              'elapsed_seconds', 'text_truncated')}
    change = git_workspace.summary(state.get('changes'))
    if change and any(change.get(k) for k in ('linked_worktree', 'file_count', 'new_commits', 'branch_changed', 'unavailable')):
        result['changes'] = change
    return result


def list_tasks(args):
    rows = []
    paths = (map(storage.state_file, args['tasks']) if 'tasks' in args else storage.STATE_ROOT.glob('*.json'))
    for path in paths:
        try:
            state = storage.read_json(path)
            if not state.get('task'):
                continue
            row = {key: state.get(key) for key in ('task', 'status', 'session_id', 'model', 'created_at', 'workspace')}
            row['changes'] = git_workspace.summary(state.get('changes'))
            rows.append(row)
        except FileNotFoundError:
            if 'tasks' in args:
                rows.append({'task': path.stem, 'status': 'missing'})
        except (OSError, ValueError, AttributeError):
            continue
    rows.sort(key=lambda row: row.get('created_at') or '', reverse=True)
    offset, limit = args.get('offset', 0), args.get('limit', 100 if 'tasks' in args else 40)
    return {'count': len(rows), 'tasks': rows[offset:offset + limit],
            'next_offset': offset + limit if offset + limit < len(rows) else None}


def inspect(args):
    action = args.get('action')
    source = {'task', 'session_id'}
    page = source | {'query', 'turn', 'offset', 'limit', 'char_offset'}
    allowed = {
        'status': {'task'}, 'tasks': {'offset', 'limit', 'tasks'}, 'sessions': set(),
        'changes': {'task', 'turn'}, 'events': {'task', 'tail_lines', 'turn'},
        'messages': page | {'role'}, 'tools': page | {'call_id', 'include_output'},
        'report': source | {'mode'}, 'export': source | {'char_offset'},
    }
    if action not in allowed:
        raise ValueError('Unknown oc_inspect action: ' + str(action))
    extra = set(args) - {'action'} - allowed[action]
    if extra:
        raise ValueError('Unexpected argument(s) for ' + action + ': ' + ', '.join(sorted(extra)))
    if action == 'tasks':
        return list_tasks(args)
    if action == 'sessions':
        result = service.cli(['session', 'list'], use_live_service=True)
        return {**result, 'stdout': result['stdout'][:16000]}
    task = args.get('task')
    if bool(task) == bool(args.get('session_id')):
        raise ValueError('Provide exactly one of task or session_id')
    if action == 'status':
        return status(task)
    state = storage.read_state(task) if task else {}
    if action in ('changes', 'events'):
        turn = args.get('turn', state.get('turn'))
        row = next((t for t in [state, *state.get('turns', [])] if t.get('turn') == turn), None)
        if not row:
            raise ValueError('Unknown task turn')
        if action == 'changes':
            return dict(task=task, workspace=state.get('workspace'), turn=turn, changes=row.get('changes'),
                        scope='Observed repository changes during this turn, including concurrent edits')
        if row.get('events_path'):
            try:
                return storage.event_tail(Path(row['events_path']), args.get('tail_lines', 20))
            except FileNotFoundError:
                pass  # the worker may have just retired a successful stream
    return history.query(action, args, task, state)


def call_tool(name, args, cancel_event=None):
    if 'task' in args:
        storage.validate_task(args['task'])
    if name in ('oc_run', 'oc_continue', 'oc_recover'):
        return dispatch(name.removeprefix('oc_'), args)
    if name == 'oc_inspect':
        return inspect(args)
    if name == 'oc_wait':
        after_revision = args.get('after_revision')
        # Omitting until is intent-sensitive: a progress waiter passes after_revision;
        # a completion waiter has no prior revision and gets the terminal wait.
        until = args.get('until') or ('change' if after_revision is not None else 'terminal')
        if until not in WAIT_MODES:
            raise ValueError('until must be one of: ' + ', '.join(WAIT_MODES))
        timeout = args.get('timeout_seconds', WAIT_DEFAULT_SECONDS[until])
        response = wait(args['task'], after_revision, timeout, until, cancel_event=cancel_event)
        snapshot = response.get('status') or {}
        if args.get('include_result') and snapshot.get('state') in ('completed', 'needs_review', 'human_takeover'):
            state = storage.read_state(args['task'])
            if state.get('turn') == snapshot.get('turn') and state.get('status') == snapshot['state']:
                response['result'] = outcome(state)
            else:
                response['result_unavailable'] = 'Task advanced to a different turn'
        return response
    if name == 'oc_result':
        return outcome(storage.read_state(args['task']))
    if name == 'oc_watch':
        return viewer.watch(args['task'], args.get('force', False))
    if name == 'oc_unwatch':
        return viewer.unwatch(args['task'])
    raise ValueError('Unknown tool: ' + name)
