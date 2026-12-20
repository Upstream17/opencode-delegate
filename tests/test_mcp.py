"""MCP regressions: actual startup receipts, prompts, liveness and concurrent stdio."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
import mcp_server
import runtime
import delegate


class MCPTest(unittest.TestCase):
    def setUp(self):
        # Viewer lifecycle cases below mock the Windows implementation on every CI host.
        viewer_patch = mock.patch.object(runtime, 'VIEWER_SUPPORTED', True)
        viewer_patch.start()
        self.addCleanup(viewer_patch.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # A terminal state/receipt can precede wrapper exit. Close its log handles before
        # TemporaryDirectory cleanup, especially on Windows/Python 3.9.
        children = []
        spawn_original = runtime.spawn
        def capture_spawn(*args, **kwargs):
            child = spawn_original(*args, **kwargs)
            children.append(child)
            return child
        def wait_for_children():
            for child in children:
                child.wait(timeout=10)
        self.addCleanup(wait_for_children)
        spawn_patch = mock.patch.object(runtime, 'spawn', side_effect=capture_spawn)
        spawn_patch.start()
        self.addCleanup(spawn_patch.stop)
        self.base = Path(self.temp.name)
        self.workspace = self.base / '中文 workspace'
        self.workspace.mkdir()
        self.state = self.base / 'state'
        self.state.mkdir()
        patch = mock.patch.object(runtime, 'STATE_ROOT', self.state)
        patch.start()
        self.addCleanup(patch.stop)
        env = mock.patch.dict(os.environ, OC_DELEGATE_OPENCODE=str(ROOT / 'tests/fake_opencode.py'),
                              FAKE_HONOR_SESSION='1')
        env.start()
        self.addCleanup(env.stop)

    def args(self, task='one', **extra):
        return dict(task=task, workspace=str(self.workspace), prompt='Do one thing', watch=False, **extra)

    def finish(self, task):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            snapshot = runtime.status(task)
            if snapshot['state'] != 'running':
                # Terminal state may precede the worker releasing its lock by a few ms.
                while (self.state / (task + '.lock')).exists() and time.monotonic() < deadline:
                    time.sleep(.02)
                return snapshot
            time.sleep(.02)
        self.fail('Worker never finished')

    def test_status_reads_persisted_activity_and_liveness(self):
        delegate.write_json(self.state / 'one.json', dict(task='one', status='running',
            current_event='tool', last_tool='shell:running', event_count=8, elapsed_seconds=9.1,
            heartbeat_at=delegate.utc_now(), last_event_at=delegate.utc_now(), wrapper_pid=os.getpid()))
        result = runtime.status('one')
        self.assertEqual(result['events'], 8)
        self.assertEqual(result['elapsed_seconds'], 9.1)
        self.assertEqual(result['last_tool'], 'shell:running')
        self.assertTrue(result['liveness']['alive'])

    def test_bad_task_and_parameters_do_not_write_files(self):
        for task in ('../bad', 'CON', '/absolute', 'x/y'):
            with self.assertRaises(ValueError):
                mcp_server._call_tool('oc_run', self.args(task))
        for args in ({'action':'events', 'task':'one', 'tail_lines':-1},
                     {'action':'events', 'task':'one', 'tail_lines':True}):
            with self.assertRaises(ValueError):
                mcp_server._call_tool('oc_inspect', args)
        for args in ({'action':'status'}, {'action':'tasks', 'task':'one'},
                     {'action':'events', 'task':'one', 'session_id':'ses_one'},
                     {'action':'export'}, {'action':'delete'}):
            with self.assertRaises(ValueError):
                mcp_server._call_tool('oc_inspect', args)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_detached_worker_does_not_inherit_mcp_stdin(self):
        folder = self.state / 'startup-test'
        folder.mkdir()
        prompt = folder / 'prompt.txt'
        prompt.write_text('test')
        with mock.patch.object(runtime.subprocess, 'Popen') as popen, \
             mock.patch.object(runtime, 'reap_later', side_effect=lambda proc: proc):
            runtime.spawn('run','one',str(self.workspace),runtime.DEFAULT_MODEL,prompt,
                          folder / 'startup.json','test-dispatch')
        self.assertEqual(popen.call_args.kwargs['stdin'], subprocess.DEVNULL)

    def test_executor_receipt_and_immutable_prompts(self):
        first = mcp_server._call_tool('oc_run', self.args())
        self.assertIs(first['accepted'], True)
        self.assertEqual(self.finish('one')['state'], 'completed', runtime.read_state('one'))
        second = mcp_server._call_tool('oc_continue', {'task':'one','prompt':'Rework exactly this', 'watch':False})
        self.assertIs(second['accepted'], True)
        self.assertEqual(second['turn'], 2)
        self.finish('one')
        files = sorted((self.state / 'tasks/one').glob('*/prompt.txt'))
        self.assertEqual({p.read_text() for p in files}, {'Do one thing','Rework exactly this'})
        self.assertNotEqual(first['dispatch_id'], second['dispatch_id'])

    def test_continuation_keeps_resolved_route_after_default_changes(self):
        # The fake executable exports this route; the second configured default must not be read.
        route = 'opencode-go/deepseek-v4.1-flash'
        with mock.patch.object(runtime, 'DEFAULT_MODEL', None), \
             mock.patch.object(runtime, 'opencode_default_model', return_value=route) as configured:
            first = mcp_server._call_tool('oc_run', self.args())
            self.assertEqual(first['model_source'], 'opencode-config')
            self.assertEqual(self.finish('one')['state'], 'completed')
            configured.return_value = 'different-provider/different-model'
            second = mcp_server._call_tool('oc_continue', {'task':'one', 'prompt':'Rework', 'watch':False})
            self.assertEqual(second['model'], route)
            self.assertEqual(second['model_source'], 'recorded')
            self.assertEqual(self.finish('one')['state'], 'completed')
            self.assertEqual(configured.call_count, 1)

    def test_executor_rejection_is_not_reported_as_accepted(self):
        # Preflight passes; a direct CLI writer acquired the authoritative lock first.
        delegate.write_lock(self.state / 'one.lock')
        with self.assertRaisesRegex(RuntimeError, 'locked|lock'):
            mcp_server._call_tool('oc_run', self.args())
        self.assertFalse((self.state / 'one.json').exists())

    def test_continue_failed_state_rejected_before_prompt_write(self):
        delegate.write_json(self.state / 'one.json', dict(task='one', workspace=str(self.workspace),
            model=runtime.DEFAULT_MODEL, session_id='ses_one', status='needs_review', backend={'kind':'service'}))
        with self.assertRaises(ValueError):
            mcp_server._call_tool('oc_continue', {'task':'one','prompt':'wrong','watch':False})
        self.assertFalse((self.state / 'tasks').exists())
        with self.assertRaises(ValueError):
            mcp_server._call_tool('oc_recover', {'task':'one','prompt':'wrong','acknowledge_inspected':True,'watch':False})

    def test_reserved_id_is_not_session_readiness(self):
        delegate.write_json(self.state / 'one.json', dict(task='one', workspace=str(self.workspace), status='running', session_id='ses_reserved'))
        proc = mock.Mock()
        proc.poll.return_value = None
        with self.assertRaisesRegex(RuntimeError, 'no matching session'):
            runtime.wait_for_session('one', proc, .01)
        with self.assertRaisesRegex(RuntimeError, 'not been observed'):
            runtime.watch('one')

    def test_viewer_failure_does_not_reject_accepted_worker(self):
        with mock.patch.object(runtime, 'watch', side_effect=RuntimeError('viewer unavailable')):
            response = mcp_server._call_tool('oc_run', self.args() | {'watch':True})
        self.assertTrue(response['accepted'])
        self.assertFalse(response['watch']['ok'])
        self.assertEqual(self.finish('one')['state'], 'completed')

    def test_explicit_unsupported_watch_does_not_wait_or_spawn_viewer(self):
        with mock.patch.object(runtime, 'VIEWER_SUPPORTED', False), \
             mock.patch.object(runtime, 'wait_for_session') as wait:
            response = mcp_server._call_tool('oc_run', self.args() | {'watch': True})
        self.assertTrue(response['accepted'])
        self.assertFalse(response['watch']['ok'])
        self.assertIsNone(response['watch']['retry'])
        wait.assert_not_called()
        self.finish('one')

    def test_two_concurrent_dispatches_one_wins_without_prompt_overwrite(self):
        outputs = []
        def run(prompt):
            try: outputs.append(mcp_server._call_tool('oc_run', self.args() | {'prompt':prompt}))
            except Exception as exc: outputs.append(exc)
        threads = [threading.Thread(target=run, args=(value,)) for value in ('first','second')]
        for thread in threads: thread.start()
        for thread in threads: thread.join(15)
        self.assertEqual(sum(isinstance(o, dict) and o['accepted'] for o in outputs), 1)
        self.finish('one')
        files = list((self.state / 'tasks/one').glob('*/prompt.txt'))
        self.assertEqual(len(files), 1)

    def test_watch_selects_tab_without_spawning_or_killing(self):
        state = dict(task='one', workspace=str(self.workspace), session_id='ses_one', observed_session_id='ses_one')
        delegate.write_json(self.state / 'one.json', state)
        registry, bridge = runtime.viewer_files(str(self.workspace))
        registry.parent.mkdir()
        record = dict(pid=1234, identity={'pid':1234}, token='test', workspace=str(self.workspace))
        delegate.write_json(registry, record)
        with mock.patch.object(runtime, 'owned_viewer', return_value=True), \
             mock.patch.object(runtime, 'switch_tab', return_value={'active_session':'ses_one'}) as switch, \
             mock.patch.object(runtime.subprocess, 'Popen') as spawn, \
             mock.patch.object(runtime, 'close_viewer') as close:
            response = runtime.watch('one')
        self.assertEqual(response['action'], 'selected_tab')
        self.assertEqual(response['pid'], 1234)
        self.assertEqual(response['workspace'], str(self.workspace))
        switch.assert_called_once()
        spawn.assert_not_called()
        close.assert_not_called()

    def test_watch_open_returns_viewer_pid_workspace_and_acknowledgement(self):
        delegate.write_json(self.state / 'one.json', dict(
            task='one', workspace=str(self.workspace), session_id='ses_one',
            observed_session_id='ses_one', backend={'kind': 'standalone'}))
        reply = {'ok': True, 'pid': 4321, 'active_session': 'ses_one',
                 'tabs': [{'sessionID': 'ses_one'}]}
        with mock.patch.object(runtime, 'launch_viewer', return_value=(4321, {'pid': 4321})) as launch, \
             mock.patch.object(runtime, 'switch_tab', return_value=reply) as switch:
            response = runtime.watch('one')
        self.assertEqual(response['action'], 'opened')
        self.assertEqual(response['pid'], 4321)
        self.assertEqual(response['session_id'], 'ses_one')
        self.assertEqual(response['workspace'], str(self.workspace))
        self.assertEqual(response['ack'], reply)
        launch.assert_called_once()
        switch.assert_called_once()
        registry, _ = runtime.viewer_files(str(self.workspace))
        self.assertTrue(registry.exists())

    def test_inspect_dispatches_status_and_tasks(self):
        delegate.write_json(self.state / 'one.json', dict(
            task='one', workspace=str(self.workspace), status='running', event_count=2,
            heartbeat_at=delegate.utc_now(), wrapper_pid=os.getpid()))
        via_inspect = mcp_server._call_tool('oc_inspect', {'action':'status', 'task':'one'})
        self.assertEqual(via_inspect['state'], 'running')
        self.assertEqual(via_inspect['events'], 2)
        listed = mcp_server._call_tool('oc_inspect', {'action':'tasks'})
        self.assertEqual(listed['count'], 1)
        self.assertEqual(listed['tasks'][0]['task'], 'one')

    def test_recycled_pid_cannot_be_killed(self):
        with mock.patch.object(runtime, 'process_identity', return_value={'pid':123,'created':'new'}), \
             mock.patch.object(runtime.subprocess, 'run') as kill:
            with self.assertRaisesRegex(RuntimeError, 'identity'):
                runtime.close_viewer({'pid':123, 'identity':{'pid':123,'created':'old'}})
        kill.assert_not_called()

    def test_tab_failure_keeps_existing_window(self):
        delegate.write_json(self.state / 'one.json', dict(task='one', workspace=str(self.workspace),
            session_id='ses_one', observed_session_id='ses_one'))
        registry, _ = runtime.viewer_files(str(self.workspace))
        registry.parent.mkdir()
        delegate.write_json(registry, dict(pid=1234, identity={'pid':1234}, token='test', workspace=str(self.workspace)))
        with mock.patch.object(runtime, 'owned_viewer', return_value=True), \
             mock.patch.object(runtime, 'switch_tab', side_effect=RuntimeError('No acknowledgement')), \
             mock.patch.object(runtime.subprocess, 'Popen') as spawn, \
             mock.patch.object(runtime, 'close_viewer') as close:
            with self.assertRaisesRegex(RuntimeError, 'acknowledgement'):
                runtime.watch('one')
        spawn.assert_not_called()
        close.assert_not_called()
        self.assertTrue(registry.exists())

    def test_os_lock_excludes_another_process(self):
        lock = self.state / 'locks/workspace.lock'
        env = runtime.child_env()
        code = 'import sys; sys.path.insert(0,sys.argv[1]); import runtime;\nwith runtime.file_lock(__import__("pathlib").Path(sys.argv[2]), timeout=.2): print("unexpected")'
        with runtime.file_lock(lock):
            proc = subprocess.run([sys.executable,'-B','-c',code,str(ROOT / 'scripts'),str(lock)],
                env=env, capture_output=True, text=True, encoding='utf-8', timeout=5)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('owns this task/workspace', proc.stderr)
        with runtime.file_lock(lock, timeout=.1):
            pass

    def test_unwatch_old_task_closes_current_workspace_viewer(self):
        delegate.write_json(self.state / 'one.json', {'task':'one','workspace':str(self.workspace)})
        registry, _ = runtime.viewer_files(str(self.workspace))
        registry.parent.mkdir()
        delegate.write_json(registry, {'task':'another-task','pid':123})
        with mock.patch.object(runtime, 'owned_viewer', return_value=True), \
             mock.patch.object(runtime, 'close_viewer') as close:
            self.assertEqual(runtime.unwatch('one')['action'], 'closed')
        close.assert_called_once()
        self.assertFalse(registry.exists())

    def test_wait_does_not_wake_for_heartbeat_alone(self):
        path = self.state / 'one.json'
        record = dict(task='one', status='running', event_count=1, heartbeat_at=delegate.utc_now(), wrapper_pid=os.getpid())
        delegate.write_json(path, record)
        revision = runtime.status('one')['revision']
        delegate.write_json(path, record | {'heartbeat_at':delegate.utc_now(), 'elapsed_seconds':123})
        result = runtime.wait('one', revision, .05)
        self.assertTrue(result['timed_out'])
        delegate.write_json(path, record | {'event_count':2})
        self.assertTrue(runtime.wait('one', revision, 1)['changed'])

    def test_wait_terminal_ignores_progress_and_waits_for_terminal(self):
        path = self.state / 'one.json'
        record = dict(task='one', status='running', event_count=1,
                      heartbeat_at=delegate.utc_now(), wrapper_pid=os.getpid())
        delegate.write_json(path, record)
        revision = runtime.status('one')['revision']
        delegate.write_json(path, record | {'event_count': 2})
        result = runtime.wait('one', revision, .05, until='terminal')
        self.assertTrue(result['timed_out'])
        self.assertEqual(result['status']['state'], 'running')
        delegate.write_json(path, record | {'event_count': 3, 'status': 'completed'})
        result = runtime.wait('one', revision, 1, until='terminal')
        self.assertFalse(result['timed_out'])
        self.assertEqual(result['status']['state'], 'completed')

    def test_wait_schema_allows_long_terminal_and_rejects_bad_values(self):
        mcp_server.validate_arguments('oc_wait', {'task': 'one', 'until': 'terminal',
                                                  'timeout_seconds': 86400})
        for args in ({'task': 'one', 'until': 'bogus'},
                     {'task': 'one', 'until': 'terminal', 'timeout_seconds': 86401},
                     {'task': 'one', 'until': 'terminal', 'timeout_seconds': -1}):
            with self.assertRaises(ValueError):
                mcp_server._call_tool('oc_wait', args)
        with self.assertRaises(ValueError):
            runtime.wait('one', timeout=1, until='bogus')

    def test_wait_default_until_depends_on_after_revision(self):
        delegate.write_json(self.state / 'one.json', dict(
            task='one', status='running', event_count=1,
            heartbeat_at=delegate.utc_now(), wrapper_pid=os.getpid()))
        terminal = mcp_server._call_tool('oc_wait', {'task': 'one', 'timeout_seconds': 0})
        self.assertTrue(terminal['timed_out'])
        self.assertEqual(terminal['status']['state'], 'running')
        progress = mcp_server._call_tool(
            'oc_wait', {'task': 'one', 'after_revision': 'stale', 'timeout_seconds': 0})
        self.assertFalse(progress['timed_out'])
        self.assertTrue(progress['changed'])

    def test_shutdown_releases_long_terminal_wait(self):
        delegate.write_json(self.state / 'one.json', dict(
            task='one', status='running', event_count=1,
            heartbeat_at=delegate.utc_now(), wrapper_pid=os.getpid()))
        env = runtime.child_env() | {'OC_DELEGATE_STATE': str(self.state)}
        proc = subprocess.Popen([sys.executable, '-B', str(ROOT / 'mcp_server.py')],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding='utf-8', env=env)
        self.addCleanup(lambda: proc.kill() if proc.poll() is None else None)
        msg = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
               'params': {'name': 'oc_wait',
                          'arguments': {'task': 'one', 'until': 'terminal', 'timeout_seconds': 3600}}}
        proc.stdin.write(json.dumps(msg) + '\n')
        proc.stdin.flush()
        time.sleep(.5)
        proc.stdin.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.fail('server did not exit promptly while an oc_wait was outstanding')
        self.assertEqual(proc.returncode, 0)
        proc.stdout.close()
        proc.stderr.close()

    def test_wait_retries_transient_read_errors_and_handles_missing(self):
        missing = runtime.wait('nope', timeout=0, until='terminal')
        self.assertFalse(missing['changed'])
        self.assertFalse(missing['timed_out'])
        self.assertEqual(missing['status']['state'], 'missing')
        calls = [PermissionError('locked'), json.JSONDecodeError('partial', '{', 0),
                 {'state': 'completed', 'revision': 'rev1'}]
        def fake_status(_task, include_usage=False):
            item = calls.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        with mock.patch.object(runtime, 'status', side_effect=fake_status):
            result = runtime.wait('one', timeout=2, until='terminal')
        self.assertTrue(result['changed'])
        self.assertEqual(result['status']['state'], 'completed')

    def test_cancelled_notification_stops_wait_without_reply(self):
        delegate.write_json(self.state / 'one.json', dict(
            task='one', status='running', event_count=1,
            heartbeat_at=delegate.utc_now(), wrapper_pid=os.getpid()))
        env = runtime.child_env() | {'OC_DELEGATE_STATE': str(self.state)}
        proc = subprocess.Popen([sys.executable, '-B', str(ROOT / 'mcp_server.py')],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding='utf-8', env=env)
        self.addCleanup(lambda: proc.kill() if proc.poll() is None else None)
        responses = queue.Queue()
        threading.Thread(target=lambda: [responses.put(json.loads(line)) for line in proc.stdout],
                         daemon=True).start()
        proc.stdin.write(json.dumps({
            'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
            'params': {'name': 'oc_wait',
                       'arguments': {'task': 'one', 'until': 'terminal', 'timeout_seconds': 3600}}
        }) + '\n')
        proc.stdin.flush()
        time.sleep(.3)
        proc.stdin.write(json.dumps({
            'jsonrpc': '2.0', 'method': 'notifications/cancelled',
            'params': {'requestId': 1}
        }) + '\n')
        proc.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'ping'}) + '\n')
        proc.stdin.flush()
        reply = responses.get(timeout=2)
        self.assertEqual(reply['id'], 2)
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=3), 0)
        self.assertTrue(responses.empty())

    def test_stdio_ping_remains_responsive_during_wait(self):
        delegate.write_json(self.state / 'one.json', dict(task='one',status='running', event_count=1,
            heartbeat_at=delegate.utc_now(), wrapper_pid=os.getpid()))
        revision = runtime.status('one')['revision']
        env = runtime.child_env() | {'OC_DELEGATE_STATE':str(self.state)}
        proc = subprocess.Popen([sys.executable,'-B',str(ROOT / 'mcp_server.py')], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', env=env)
        self.addCleanup(lambda: proc.kill() if proc.poll() is None else None)
        responses = queue.Queue()
        def reader():
            for line in proc.stdout: responses.put(json.loads(line))
        threading.Thread(target=reader, daemon=True).start()
        def send(data):
            proc.stdin.write(json.dumps(data) + '\n'); proc.stdin.flush()
        send({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'oc_wait',
            'arguments':{'task':'one','after_revision':revision,'timeout_seconds':2}}})
        send({'jsonrpc':'2.0','id':2,'method':'ping'})
        self.assertEqual(responses.get(timeout=1)['id'], 2)
        self.assertEqual(responses.get(timeout=4)['id'], 1)
        proc.stdin.close()
        proc.wait(timeout=3)
        proc.stdout.close()
        proc.stderr.close()


if __name__ == '__main__':
    unittest.main()
