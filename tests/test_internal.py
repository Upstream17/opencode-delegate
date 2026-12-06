"""Unit tests for internal helpers that need no child process (fast, offline).

Covers 64-bit pid handling, URL/backend validation, and failure propagation in the streaming
runner using a mocked subprocess so a broken stream can never look successful.
"""
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import delegate  # noqa: E402


class FakeProcess:
    """Minimal Popen stand-in with immediate exit."""

    def __init__(self, out_lines=(), err_lines=(), returncode=0):
        self.pid = 987654
        self.returncode = returncode
        self.stdout = io.StringIO("".join(out_lines))
        self.stderr = io.StringIO("".join(err_lines))
        self.killed = False

    def wait(self, timeout=None):
        return self.returncode

    def poll(self):
        return self.returncode


class HangingProcess(FakeProcess):
    """Popen stand-in that never exits until killed."""

    def wait(self, timeout=None):
        if self.killed:
            return self.returncode
        time.sleep(0.01)
        raise subprocess.TimeoutExpired("cmd", timeout)

    def poll(self):
        return self.returncode if self.killed else None


class InternalTest(unittest.TestCase):
    def test_atomic_write_retries_transient_windows_reader_conflict(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            replace = Path.replace
            calls = []
            def transient(source, target):
                calls.append(source)
                if len(calls) == 1:
                    raise PermissionError('sharing violation')
                return replace(source, target)
            with mock.patch.object(Path, 'replace', transient):
                delegate.write_json(path, {'event_count':8})
            self.assertEqual(__import__('json').loads(path.read_text())['event_count'], 8)
            self.assertEqual(len(calls), 2)
            self.assertEqual(list(Path(folder).glob('*.tmp')), [])

    def test_pid_alive_self_and_dead(self):
        self.assertTrue(delegate.pid_alive(os.getpid()))
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait()
        self.assertFalse(delegate.pid_alive(process.pid))
        self.assertFalse(delegate.pid_alive(None))
        self.assertFalse(delegate.pid_alive(0))

    def test_validate_server_accepts_loopback(self):
        self.assertEqual(delegate.validate_server("http://127.0.0.1:49374"), "http://127.0.0.1:49374")
        self.assertEqual(delegate.validate_server("http://localhost:8080/"), "http://localhost:8080")
        self.assertEqual(delegate.validate_server("https://127.0.0.1"), "https://127.0.0.1")

    def test_validate_server_rejects_bad_urls(self):
        for url in ("http://127.0.0.1:49374/path", "http://127.0.0.1:49374/?x=1",
                    "http://127.0.0.1:49374/#frag", "http://user:pass@127.0.0.1:49374",
                    "http://example.com:80", "ftp://127.0.0.1:1", "http://127.0.0.1:99999"):
            with self.assertRaises(ValueError, msg=url):
                delegate.validate_server(url)

    def test_validate_backend(self):
        self.assertEqual(delegate.validate_backend(None), {"kind": "standalone", "server": None})
        self.assertEqual(delegate.validate_backend({"kind": "server", "server": "http://127.0.0.1:1"}),
                         {"kind": "server", "server": "http://127.0.0.1:1"})
        with self.assertRaises(ValueError):
            delegate.validate_backend({"kind": "bogus"})
        with self.assertRaises(ValueError):
            delegate.validate_backend({"kind": "server", "server": "http://example.com"})
        with self.assertRaises(ValueError):
            delegate.validate_backend({"kind": "server", "server": None})

    def test_reader_callback_failure_is_surfaced(self):
        def failing(_line):
            raise RuntimeError("callback boom")

        runner = delegate.StreamRunner(["x"], ".", 5, lambda pid: None, failing,
                                       lambda line: None, lambda elapsed: None)
        with mock.patch.object(delegate.subprocess, "Popen", lambda *a, **k: FakeProcess(out_lines=['{"a":1}\n'])):
            with mock.patch.object(delegate, "kill_tree") as kill:
                with self.assertRaises(RuntimeError) as caught:
                    runner.run()
        self.assertIn("callback boom", str(caught.exception))
        self.assertFalse(kill.called, "already-exited process must not be killed")

    def test_on_tick_failure_terminates_child(self):
        def failing_tick(_elapsed):
            raise RuntimeError("tick boom")

        runner = delegate.StreamRunner(["x"], ".", 5, lambda pid: None, lambda line: None,
                                       lambda line: None, failing_tick)
        with mock.patch.object(delegate.subprocess, "Popen", lambda *a, **k: HangingProcess()):
            with mock.patch.object(delegate, "kill_tree") as kill:
                with self.assertRaises(RuntimeError) as caught:
                    runner.run()
        self.assertIn("tick boom", str(caught.exception))
        self.assertTrue(kill.called)

    def test_on_start_failure_terminates_child(self):
        def failing_start(_pid):
            raise RuntimeError("start boom")

        runner = delegate.StreamRunner(["x"], ".", 5, failing_start, lambda line: None,
                                       lambda line: None, lambda elapsed: None)
        with mock.patch.object(delegate.subprocess, "Popen", lambda *a, **k: HangingProcess()):
            with mock.patch.object(delegate, "kill_tree") as kill:
                with self.assertRaises(RuntimeError) as caught:
                    runner.run()
        self.assertIn("start boom", str(caught.exception))
        self.assertTrue(kill.called)

    def test_reader_failure_terminates_hanging_child(self):
        def failing(_line):
            raise RuntimeError("reader boom")

        runner = delegate.StreamRunner(["x"], ".", 30, lambda pid: None, failing,
                                       lambda line: None, lambda elapsed: None)
        with mock.patch.object(delegate.subprocess, "Popen",
                               lambda *a, **k: HangingProcess(out_lines=['{"a":1}\n'])):
            with mock.patch.object(delegate, "kill_tree") as kill:
                with self.assertRaises(RuntimeError) as caught:
                    runner.run()
        self.assertIn("reader boom", str(caught.exception))
        self.assertTrue(kill.called, "hanging child must be terminated on reader failure")

    def test_summarize_event_is_payload_free(self):
        event = {"type": "tool", "part": {"type": "tool", "tool": "bash",
                                          "state": {"input": "SECRET"}}}
        summary = delegate.summarize_tool(event)
        self.assertNotIn("SECRET", summary)
        self.assertNotIn("SECRET", delegate.summarize_event(event))


class ToolSchemaTest(unittest.TestCase):
    """Guard the wire shape of the tools/list payload.

    `description` must serialize to a JSON *string*. A stray trailing comma inside a
    parenthesized implicit string concatenation turns it into a 1-tuple, which becomes a
    JSON array; rmcp deserializes Tool.description as Option<String>, so the whole
    tools/list response is rejected and the Codex app drops the server with
    "Unexpected response type". A plain handshake probe cannot see this, so it is asserted
    here on the JSON that actually goes over the wire.
    """

    def _wire_tools(self):
        import json

        sys.path.insert(0, str(ROOT))
        import mcp_server  # noqa: E402  (import after ROOT is on sys.path)

        return json.loads(json.dumps({"tools": mcp_server.TOOLS}))

    def test_tools_match_mcp_wire_shape(self):
        known = {"name", "description", "inputSchema", "outputSchema",
                 "annotations", "title", "icons", "_meta"}
        tools = self._wire_tools()["tools"]
        self.assertTrue(tools, "server must advertise at least one tool")
        for tool in tools:
            with self.subTest(tool=tool.get("name")):
                self.assertIsInstance(tool.get("name"), str)
                self.assertEqual(set(tool) - known, set(), "unknown tool keys reach the client")
                self.assertIsInstance(tool.get("description"), str)
                schema = tool.get("inputSchema")
                self.assertIsInstance(schema, dict)
                self.assertEqual(schema.get("type"), "object")
                props = schema.get("properties", {})
                self.assertIsInstance(props, dict)
                for name in schema.get("required", []):
                    self.assertIn(name, props, "required key missing from properties")


class TitlePrefixTest(unittest.TestCase):
    """Test dynamic resolution of session title prefix across host environments."""

    def test_explicit_env_override(self):
        with mock.patch.dict(os.environ, {"OC_DELEGATE_LABEL": "custom:"}):
            self.assertEqual(delegate.resolve_title_prefix(), "custom:")

    def test_antigravity_env_detection(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("ANTIGRAVITY_") and not k.startswith("AGY_") and k != "OC_DELEGATE_LABEL"}
        env["ANTIGRAVITY_AGENT"] = "1"
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(delegate.resolve_title_prefix(), "agy:")

    def test_codex_env_detection(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("ANTIGRAVITY_") and not k.startswith("AGY_") and k != "OC_DELEGATE_LABEL"}
        env["CODEX_HOME"] = "/tmp/codex"
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(delegate.resolve_title_prefix(), "codex-delegate:")


class ManagedServiceLifecycleTest(unittest.TestCase):
    """Test automatic on-demand service start and zero-activity stop under disabled=true."""

    def test_ensure_and_stop_only_when_zero_live_activity(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            watch_dir = state_dir / "watch"
            watch_dir.mkdir()
            live_pid = os.getpid()
            dead_pid = 99999999
            live_info = {"url": "http://127.0.0.1:4910", "password": "secret", "pid": live_pid}
            calls = []

            def fake_run_blocking(cmd, cwd, timeout, env=None):
                calls.append(cmd)
                return 0, "", "", False

            with mock.patch.object(delegate, "service_disabled", return_value=True), \
                 mock.patch.object(delegate, "read_live_service", side_effect=[None, live_info, live_info, live_info]), \
                 mock.patch.object(delegate, "run_blocking", side_effect=fake_run_blocking):
                # 1. Auto-starts service and writes marker without password
                got = delegate.ensure_managed_service(["opencode.exe"], state_dir, tmp)
                self.assertEqual(got, live_info)
                self.assertEqual(calls, [["opencode.exe", "service", "start"]])
                marker = json.loads(delegate.managed_service_marker(state_dir).read_text(encoding="utf-8"))
                self.assertEqual(marker["url"], "http://127.0.0.1:4910")
                self.assertNotIn("password", marker)

                # 2. Live viewer blocks auto-stop
                (watch_dir / "w.json").write_text(json.dumps({"pid": live_pid}), encoding="utf-8")
                self.assertFalse(delegate.maybe_stop_managed_service(["opencode.exe"], state_dir))
                self.assertEqual(len(calls), 1)

                # 3. Dead stale task + dead viewer allows auto-stop
                (watch_dir / "w.json").write_text(json.dumps({"pid": dead_pid}), encoding="utf-8")
                (state_dir / "stale.json").write_text(
                    json.dumps({"task": "stale", "status": "running", "wrapper_pid": dead_pid, "child_pid": dead_pid}),
                    encoding="utf-8",
                )
                self.assertTrue(delegate.maybe_stop_managed_service(["opencode.exe"], state_dir))
                self.assertEqual(calls[-1], ["opencode.exe", "service", "stop"])
                self.assertFalse(delegate.managed_service_marker(state_dir).exists())

    def test_oc_service_stop_refuses_when_viewer_window_is_open(self):
        import json
        import runtime
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            watch_dir = state_dir / "watch"
            watch_dir.mkdir()
            (watch_dir / "w.json").write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
            with mock.patch.object(runtime, "STATE_ROOT", state_dir):
                with self.assertRaisesRegex(RuntimeError, "open TUI viewer window"):
                    runtime.call_tool("oc_service", {"action": "stop"})


class HumanTakeoverAndPortabilityTest(unittest.TestCase):
    """Test mid-run human takeover signaling and portable OpenCode path discovery."""

    def test_human_takeover_aborts_runner_and_cleans_markers(self):
        import argparse
        import json
        import threading
        import time

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            ws = root / "ws"
            state_dir.mkdir()
            ws.mkdir()

            sid = "ses_TakeoverTest123456"
            bdir = delegate.bridge_dir(state_dir, ws)
            marker = bdir / f"delegation-{sid}.json"
            takeover = bdir / f"takeover-{sid}.json"

            # Fake worker that ignores extra CLI args and sleeps until killed.
            fake_worker = root / "fake_worker.py"
            fake_worker.write_text(
                "import sys, time\n"
                "print('{\"type\":\"step_start\",\"sessionID\":\"ses_TakeoverTest123456\"}', flush=True)\n"
                "time.sleep(30)\n",
                encoding="utf-8",
            )

            record = {
                "task": "takeover-unit",
                "turn": 1,
                "status": "running",
                "session_id": sid,
                "model": "test/model",
                "workspace": str(ws),
            }
            store = delegate.StateStore(state_dir / "takeover-unit.json", record)
            args = argparse.Namespace(
                action="run",
                task="takeover-unit",
                state_dir=str(state_dir),
                timeout=30.0,
                stall_timeout=30.0,
                model="test/model",
                agent=None,
                attach=[],
                variant=None,
                opencode=None,
            )

            observed_marker = {}

            def trigger_takeover():
                for _ in range(80):
                    if marker.exists():
                        observed_marker.update(json.loads(marker.read_text(encoding="utf-8")))
                        takeover.write_text(json.dumps({"session_id": sid, "requested_at": 1}), encoding="utf-8")
                        return
                    time.sleep(0.05)

            t = threading.Thread(target=trigger_takeover, daemon=True)
            t.start()
            rc = delegate.execute_turn(
                record, store, args, ws,
                {"kind": "server", "server": "http://127.0.0.1:4910"},
                [sys.executable, str(fake_worker)],
                "test prompt",
            )
            t.join(timeout=5)

            self.assertEqual(rc, 0)
            self.assertEqual(observed_marker.get("session_id"), sid)
            self.assertTrue(observed_marker.get("active"))
            self.assertFalse(marker.exists())
            self.assertFalse(takeover.exists())
            final = json.loads((state_dir / "takeover-unit.json").read_text(encoding="utf-8"))
            self.assertEqual(final["status"], "human_takeover")
            self.assertTrue(final["needs_review"])
            self.assertFalse(final["server_session_may_be_running"])

    def test_xdg_service_paths_and_home_opencode_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "cfg"
            st = root / "st"
            exe_name = "opencode.exe" if os.name == "nt" else "opencode"
            home_bin = root / ".opencode" / "bin" / exe_name
            home_bin.parent.mkdir(parents=True)
            home_bin.write_text("", encoding="utf-8")

            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(cfg), "XDG_STATE_HOME": str(st), "APPDATA": str(root / "empty")}):
                self.assertEqual(delegate._opencode_config_service_path(), cfg / "opencode" / "service.json")
                self.assertEqual(delegate._opencode_state_service_path(), st / "opencode" / "service.json")
                with mock.patch("shutil.which", return_value=None), mock.patch("pathlib.Path.home", return_value=root):
                    self.assertEqual(delegate.command_prefix(None), [str(home_bin)])


class CrossPlatformViewerLauncherTest(unittest.TestCase):
    """Test macOS/Linux/Windows terminal launcher detection, command building, and readiness handoff."""

    def test_detect_terminal_launcher_across_platforms(self):
        import runtime
        # Windows
        self.assertEqual(runtime.detect_terminal_launcher(platform="win32")["kind"], "windows_console")

        # Linux headless (no DISPLAY / WAYLAND_DISPLAY) -> None
        self.assertIsNone(runtime.detect_terminal_launcher(platform="linux", env={}, which=lambda x: f"/usr/bin/{x}"))

        # Linux desktop picks first modern terminal, and honors OC_DELEGATE_TERMINAL override
        got = runtime.detect_terminal_launcher(
            platform="linux",
            env={"WAYLAND_DISPLAY": "wayland-0"},
            which=lambda x: f"/usr/bin/{x}" if x in ("gnome-terminal", "xterm") else None,
        )
        self.assertEqual(got, {"kind": "gnome_terminal", "executable": "/usr/bin/gnome-terminal"})

        override = runtime.detect_terminal_launcher(
            platform="linux",
            env={"DISPLAY": ":0", "OC_DELEGATE_TERMINAL": "xterm"},
            which=lambda x: f"/usr/bin/{x}" if x in ("kitty", "xterm") else None,
        )
        self.assertEqual(override, {"kind": "xterm", "executable": "/usr/bin/xterm"})

        # macOS falls back to Terminal.app / iTerm2 via osascript, or prefers direct-spawn kitty/wezterm
        mac_kitty = runtime.detect_terminal_launcher(
            platform="darwin",
            env={},
            which=lambda x: "/opt/homebrew/bin/kitty" if x == "kitty" else None,
        )
        self.assertEqual(mac_kitty, {"kind": "kitty", "executable": "/opt/homebrew/bin/kitty"})

        mac_term = runtime.detect_terminal_launcher(
            platform="darwin",
            env={"OC_DELEGATE_TERMINAL": "terminal"},
            which=lambda x: "/usr/bin/osascript" if x == "osascript" else None,
        )
        self.assertEqual(mac_term, {"kind": "macos_terminal", "executable": "/usr/bin/osascript"})

    def test_build_terminal_command_direct_and_applescript(self):
        import runtime
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "my workspace"
            bridge = root / "bridge"
            ws.mkdir()
            bridge.mkdir()
            env = {
                "OPENCODE_PASSWORD": "super-secret-password",
                "OPENCODE_CLI_CONFIG_CONTENT": '{"plugins":[]}',
                "OC_DELEGATE_BRIDGE": str(bridge),
                "OC_DELEGATE_BRIDGE_TOKEN": "tok1234567890abcdef",
                "OC_DELEGATE_BRIDGE_WORKSPACE": str(ws),
            }
            opencode_args = ["/usr/local/bin/opencode", "--server", "http://127.0.0.1:4910", "--session", "ses_1", str(ws)]

            # Direct-spawn Linux/macOS terminals never leak secrets on argv
            cmd, script = runtime.build_terminal_command(
                {"kind": "kitty", "executable": "/usr/bin/kitty"}, opencode_args, ws, env, bridge, "tok1234567890abcdef"
            )
            self.assertIsNone(script)
            self.assertEqual(cmd[:3], ["/usr/bin/kitty", "--directory", str(ws)])
            self.assertNotIn("super-secret-password", " ".join(cmd))

            # macOS Terminal.app uses a self-deleting helper script so password stays out of AppleScript argv
            cmd_mac, script_mac = runtime.build_terminal_command(
                {"kind": "macos_terminal", "executable": "/usr/bin/osascript"},
                opencode_args, ws, env, bridge, "tok1234567890abcdef",
            )
            self.assertIsNotNone(script_mac)
            self.assertTrue(script_mac.is_file())
            self.assertEqual(cmd_mac[0], "/usr/bin/osascript")
            self.assertNotIn("super-secret-password", " ".join(cmd_mac))
            script_text = script_mac.read_text(encoding="utf-8")
            self.assertIn('rm -f -- "$0"', script_text)
            self.assertIn("OPENCODE_PASSWORD=super-secret-password", script_text)
            self.assertIn("exec /usr/local/bin/opencode", script_text)

    def test_darwin_process_identity_and_bridge_ready_pid(self):
        import json
        import runtime
        fake_ps = mock.Mock(returncode=0, stdout="Sun Dec  6 17:30:00 2026 /usr/local/bin/opencode\n")
        with mock.patch.object(runtime.os, "name", "posix"), \
             mock.patch.object(runtime.sys, "platform", "darwin"), \
             mock.patch.object(delegate, "pid_alive", return_value=True), \
             mock.patch.object(runtime.subprocess, "run", return_value=fake_ps):
            ident = runtime.process_identity(4321)
        self.assertEqual(ident, {
            "pid": 4321,
            "created": "Sun Dec 6 17:30:00 2026",
            "image": "/usr/local/bin/opencode",
        })

        with tempfile.TemporaryDirectory() as tmp:
            bridge = Path(tmp)
            (bridge / "ready.json").write_text(
                json.dumps({"token": "tok-abc", "pid": os.getpid()}), encoding="utf-8"
            )
            self.assertEqual(runtime.wait_for_bridge_ready(bridge, "tok-abc", timeout=2), os.getpid())


if __name__ == "__main__":
    unittest.main(verbosity=2)
