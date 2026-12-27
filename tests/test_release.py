"""Release regressions, including a real Node -> Python stdio handshake; no model calls."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import delegate
import processes
import storage
import viewer


class ReleaseTest(unittest.TestCase):
    def test_unsupported_viewer_never_spawns_or_reads_task(self):
        with mock.patch.object(viewer, 'VIEWER_SUPPORTED', False), \
             mock.patch.object(storage, 'read_state') as read, \
             mock.patch.object(viewer.subprocess, 'Popen') as spawn:
            with self.assertRaisesRegex(RuntimeError, 'not available on this platform'):
                viewer.watch('nonexistent-task')
        read.assert_not_called()
        spawn.assert_not_called()

    def test_headless_posix_disables_viewer_even_with_env_opt_in(self):
        code = ('import sys; sys.path.insert(0,sys.argv[1]); import viewer; '
                'assert viewer.WATCH_DEFAULT is (sys.platform == "win32")')
        env = {k: v for k, v in processes.child_env().items() if k not in ('DISPLAY', 'WAYLAND_DISPLAY', 'OC_DELEGATE_TERMINAL')}
        env['OC_DELEGATE_WATCH'] = '1'
        if sys.platform == 'darwin':
            env['OC_DELEGATE_TERMINAL'] = '__nonexistent_terminal_for_test__'
        proc = subprocess.run([sys.executable, '-B', '-c', code, str(ROOT / 'scripts')],
                              env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_missing_route_identity_is_unverifiable(self):
        for route in ({}, {'variant': 'default'}, {'providerID': 'p', 'id': ''},
                      {'providerID': None, 'id': 'm'}, 'invalid', {'providerID': ' ', 'id': 'm'}):
            with self.subTest(route=route), mock.patch.object(processes, 'run_blocking',
                return_value=(0, json.dumps({'messages': [{'model': route}]}), '', False)):
                verification, model = delegate.verify_model(['fake'], {'kind': 'service'}, 'ses_fake', str(ROOT), None)
                self.assertEqual(verification['status'], 'unverifiable')
                self.assertIsNone(model)

    def test_route_problems_are_single_attempt_and_never_sleep(self):
        """A deterministic route failure must not pay retry backoff.

        These payloads are complete JSON: no number of retries can add a route to them. Retrying
        them turned this millisecond unit test into an 18 s one (6 shapes x 3 s of backoff).
        """
        for route in ({}, {'providerID': 'p', 'id': ''}, 'invalid'):
            with self.subTest(route=route), \
                 mock.patch.object(processes, 'run_blocking',
                    return_value=(0, json.dumps({'messages': [{'model': route}]}), '', False)) as run, \
                 mock.patch.object(delegate, 'time') as clock:
                verification, _ = delegate.verify_model(['fake'], {'kind': 'service'},
                                                        'ses_fake', str(ROOT), 'p/m')
                self.assertEqual(verification['status'], 'unverifiable')
                self.assertEqual(verification['export_attempts'], 1)
                self.assertEqual(run.call_count, 1, 'route failure was retried')
                clock.sleep.assert_not_called()

    def test_posix_kill_targets_only_owned_process_group(self):
        proc = mock.Mock(pid=999999)
        proc._delegate_process_group = True
        with mock.patch.object(processes, 'os') as system, \
             mock.patch.object(processes.signal, 'SIGKILL', 9, create=True):
            system.name = 'posix'
            processes.kill_tree(proc)
            system.killpg.assert_called_once_with(proc.pid, processes.signal.SIGKILL)
        proc.kill.assert_not_called()

    @unittest.skipIf(os.name == 'nt', 'POSIX process group integration; run by Linux/macOS CI')
    def test_timeout_stops_descendant_work(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / 'unexpected-child-output'
            child_code = 'import time,pathlib;time.sleep(1.5);pathlib.Path(' + repr(str(marker)) + ').write_text("alive")'
            parent_code = 'import subprocess,sys,time;subprocess.Popen([sys.executable,"-c",' + repr(child_code) + ']);time.sleep(10)'
            code, _, _, timed_out = processes.run_blocking([sys.executable, '-c', parent_code], folder, .4)
            self.assertTrue(timed_out)
            self.assertEqual(code, -1)
            time.sleep(1.7)
            self.assertFalse(marker.exists(), 'Descendant survived timeout and continued changing files')

    @unittest.skipUnless(shutil.which('node'), 'Node is needed only for npm launcher tests')
    def test_node_launcher_regressions(self):
        proc = subprocess.run(['node', str(ROOT / 'tests/test_launcher.cjs')],
                              capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_release_versions_match(self):
        pkg_ver = json.loads((ROOT / 'package.json').read_text(encoding='utf-8'))['version']
        py_text = (ROOT / 'pyproject.toml').read_text(encoding='utf-8')
        py_ver = re.search(r'(?m)^version\s*=\s*"([^"]+)"$', py_text).group(1)
        srv_text = (ROOT / 'mcp_server.py').read_text(encoding='utf-8')
        srv_ver = re.search(r"(?m)^SERVER_VERSION\s*=\s*'([^']+)'$", srv_text).group(1)
        self.assertEqual(pkg_ver, srv_ver)
        self.assertEqual(py_ver, srv_ver)

    @unittest.skipUnless(shutil.which('node'), 'Node is needed only for npm launcher tests')
    def test_actual_launcher_handshake_is_pure_jsonrpc(self):
        messages = [
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
                'protocolVersion': '2024-11-05', 'capabilities': {}, 'clientInfo': {'name': 'release-test', 'version': '1'}}},
            {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
            {'jsonrpc': '2.0', 'id': 3, 'method': 'ping'}]
        proc = subprocess.run(['node', str(ROOT / 'bin/opencode-delegate.js')],
            input=''.join(json.dumps(message) + '\n' for message in messages),
            env=processes.child_env() | {'OC_DELEGATE_PYTHON': sys.executable},
            capture_output=True, encoding='utf-8', timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([r['id'] for r in replies], [1, 2, 3])
        self.assertEqual(replies[0]['result']['serverInfo']['version'], json.loads((ROOT / 'package.json').read_text())['version'])
        self.assertEqual(len(replies[1]['result']['tools']), 8)


if __name__ == '__main__':
    unittest.main()
