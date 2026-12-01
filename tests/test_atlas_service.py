from contextlib import redirect_stderr, redirect_stdout
from email.message import Message
import importlib.util
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


SPEC = importlib.util.spec_from_file_location("serve_cad_atlas", Path(__file__).resolve().parents[1] / "tools/serve_cad_atlas.py")
SERVICE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SERVICE)


class AtlasServiceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name).resolve()
        (self.root / "reports").mkdir()
        (self.root / "reports" / "cad-atlas.html").write_text("<html>CADLearn</html>")
        # A missed mock must fail, never contact or signal the deployed service.
        for target, name in (
            (SERVICE.http.client, "HTTPConnection"),
            (SERVICE.os, "kill"),
            (SERVICE.subprocess, "Popen"),
            (SERVICE, "run_service"),
        ):
            guard = patch.object(target, name, side_effect=AssertionError(f"Unmocked {name}"))
            guard.start()
            self.addCleanup(guard.stop)

    def tearDown(self):
        self.directory.cleanup()

    def write_runtime_state(self, pid=424242, port=8877, instance="fixture"):
        runtime = self.root / ".local" / "atlas-service"
        runtime.mkdir(parents=True, exist_ok=True)
        path = runtime / "state.json"
        value = {"pid": pid, "port": port, "instance": instance}
        path.write_text(json.dumps(value))
        return path, value

    def call_main(self, command):
        output = io.StringIO()
        with redirect_stdout(output):
            result = SERVICE.main([command, "--root", str(self.root)])
        return result, json.loads(output.getvalue())

    def make_handler(self, path, hosts=("127.0.0.1:8877",)):
        handler = object.__new__(SERVICE.AtlasHandler)
        handler.directory = str(self.root)
        handler.server = SimpleNamespace(server_port=8877, instance="fixture")
        handler.path = path
        handler.headers = Message()
        for host in hosts:
            handler.headers.add_header("Host", host)
        handler.send_error = Mock()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        return handler

    def test_report_and_query_are_allowed(self):
        expected = self.root / "reports" / "cad-atlas.html"
        self.assertEqual(SERVICE.request_file(self.root, "/reports/cad-atlas.html?view=3d"), expected)

    def test_original_with_spaces_is_allowed(self):
        folder = self.root / "datasets" / "originals"
        folder.mkdir(parents=True)
        original = folder / "a part.step"
        original.write_text("STEP")
        self.assertEqual(SERVICE.request_file(self.root, "/datasets/originals/a%20part.step"), original)

    def test_research_lock_is_a_public_document_not_runtime_state(self):
        lock = self.root / "requirements.lock"
        lock.write_text("numpy==2.5.5\n")
        self.assertEqual(SERVICE.request_file(self.root, "/requirements.lock"), lock)
        self.assertIsNone(SERVICE.request_file(self.root, "/.venv/requirements.lock"))

    def test_root_and_directory_listing_are_rejected(self):
        for request in ("/", "/reports", "/reports/", "/reports//cad-atlas.html"):
            self.assertIsNone(SERVICE.request_file(self.root, request))

    def test_hidden_paths_are_rejected(self):
        for request in ("/.git/config", "/.local/state.json", "/reports/.hidden.html", "/reports/%2ehidden.html"):
            self.assertIsNone(SERVICE.request_file(self.root, request))

    def test_cache_and_working_paths_are_rejected(self):
        for request in ("/datasets/cache/file.step", "/datasets/CACHE/file.step", "/reports/__pycache__/x.pyc", "/experiments/test/working/x.step"):
            self.assertIsNone(SERVICE.request_file(self.root, request))

    def test_traversal_and_invalid_characters_are_rejected(self):
        for request in ("/reports/../README.md", "/reports/%2e%2e/README.md", "/reports/a%00.html", "/reports/a%5cb.html", "/reports/%ff.html"):
            self.assertIsNone(SERVICE.request_file(self.root, request))

    def test_unknown_top_level_and_missing_file_are_rejected(self):
        self.assertIsNone(SERVICE.request_file(self.root, "/private/file.txt"))
        self.assertIsNone(SERVICE.request_file(self.root, "/reports/missing.html"))

    def test_symlink_inside_or_outside_root_is_rejected(self):
        alias = self.root / "reports" / "alias.html"
        alias.symlink_to(self.root / "reports" / "cad-atlas.html")
        self.assertIsNone(SERVICE.request_file(self.root, "/reports/alias.html"))
        alias.unlink()
        alias.symlink_to(self.root.parent / "outside.html")
        self.assertIsNone(SERVICE.request_file(self.root, "/reports/alias.html"))

    def test_symlink_parent_is_rejected(self):
        (self.root / "docs").symlink_to(self.root / "reports", target_is_directory=True)
        self.assertIsNone(SERVICE.request_file(self.root, "/docs/cad-atlas.html"))

    def test_stop_identity_requires_matching_pid_and_instance(self):
        state = {"pid": 100, "port": 8877, "instance": "ours"}
        with patch.object(SERVICE, "probe", return_value={"pid": 101, "instance": "ours"}):
            self.assertFalse(SERVICE.running(state))
        with patch.object(SERVICE, "probe", return_value={"pid": 100, "instance": "other"}):
            self.assertFalse(SERVICE.running(state))
        with patch.object(SERVICE, "probe", return_value={"pid": 100, "instance": "ours"}):
            self.assertTrue(SERVICE.running(state))

    def test_invalid_runtime_state_is_rejected(self):
        state = self.root / "state.json"
        for content in ('[]', '{"port":true,"pid":100,"instance":"x"}', '{"port":8877,"pid":1,"instance":"x"}', '{"port":70000,"pid":100,"instance":"x"}'):
            state.write_text(content)
            self.assertIsNone(SERVICE.read_state(state))

    def test_probe_uses_root_redirect_identity_without_report(self):
        (self.root / "reports" / "cad-atlas.html").unlink()
        headers = {"Location": "/reports/cad-atlas.html", "X-CADLearn-Instance": "fixture", "X-CADLearn-Pid": "424242"}
        response = Mock(status=302)
        response.getheader.side_effect = headers.get
        connection = Mock()
        connection.getresponse.return_value = response
        with patch.object(SERVICE.http.client, "HTTPConnection", return_value=connection) as factory:
            self.assertEqual(SERVICE.probe(8877), {"pid": 424242, "instance": "fixture"})
        factory.assert_called_once_with("127.0.0.1", 8877, timeout=2)
        connection.request.assert_called_once_with("HEAD", "/")
        connection.close.assert_called_once_with()

    def test_probe_rejects_wrong_redirect_or_identity(self):
        for status, location, instance, pid in (
            (200, "/reports/cad-atlas.html", "fixture", "424242"),
            (302, "/elsewhere.html", "fixture", "424242"),
            (302, "/reports/cad-atlas.html", None, "424242"),
            (302, "/reports/cad-atlas.html", "fixture", "invalid"),
        ):
            with self.subTest(status=status, location=location, instance=instance, pid=pid):
                headers = {"Location": location, "X-CADLearn-Instance": instance, "X-CADLearn-Pid": pid}
                response = Mock(status=status)
                response.getheader.side_effect = headers.get
                connection = Mock()
                connection.getresponse.return_value = response
                with patch.object(SERVICE.http.client, "HTTPConnection", return_value=connection):
                    self.assertIsNone(SERVICE.probe(8877))
                connection.close.assert_called_once_with()

    def test_process_exists_only_uses_zero_signal(self):
        for error, expected in ((None, True), (ProcessLookupError(), False), (PermissionError(), True)):
            with self.subTest(error=type(error).__name__):
                with patch.object(SERVICE.os, "kill", side_effect=error) as kill:
                    self.assertEqual(SERVICE.process_exists(424242), expected)
                kill.assert_called_once_with(424242, 0)

    def test_status_running_without_report(self):
        state_path, state = self.write_runtime_state()
        (self.root / "reports" / "cad-atlas.html").unlink()
        with patch.object(SERVICE, "probe", return_value={"pid": state["pid"], "instance": state["instance"]}), patch.object(SERVICE, "process_exists", return_value=True):
            result, payload = self.call_main("status")
        self.assertEqual(result, 0)
        self.assertEqual(payload, {"status": "running", "service": state})
        self.assertTrue(state_path.exists())

    def test_stop_running_without_report(self):
        state_path, state = self.write_runtime_state()
        (self.root / "reports" / "cad-atlas.html").unlink()
        with patch.object(SERVICE, "probe", return_value={"pid": state["pid"], "instance": state["instance"]}), patch.object(SERVICE, "process_exists", return_value=False), patch.object(SERVICE.os, "kill") as kill:
            result, payload = self.call_main("stop")
        self.assertEqual(result, 0)
        self.assertEqual(payload, {"status": "stopped"})
        kill.assert_called_once_with(state["pid"], SERVICE.signal.SIGTERM)
        self.assertFalse(state_path.exists())

    def test_missing_report_only_blocks_start_and_serve(self):
        (self.root / "reports" / "cad-atlas.html").unlink()
        for command in ("start", "serve"):
            with self.subTest(command=command), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    SERVICE.main([command, "--root", str(self.root)])
                self.assertEqual(error.exception.code, 2)

    def test_status_unverified_when_live_pid_identity_cannot_be_confirmed(self):
        state_path, state = self.write_runtime_state()
        before = state_path.read_bytes()
        for identity in (None, {"pid": state["pid"], "instance": "other"}):
            with self.subTest(identity=identity):
                with patch.object(SERVICE, "probe", return_value=identity), patch.object(SERVICE, "process_exists", return_value=True), patch.object(SERVICE.os, "kill") as kill:
                    result, payload = self.call_main("status")
                self.assertEqual(result, 2)
                self.assertEqual(payload, {"status": "unverified", "service": state})
                self.assertEqual(state_path.read_bytes(), before)
                kill.assert_not_called()

    def test_stop_preserves_unverified_live_pid_state_without_signaling(self):
        state_path, state = self.write_runtime_state()
        before = state_path.read_bytes()
        for identity in (None, {"pid": state["pid"], "instance": "other"}, {"pid": 434343, "instance": state["instance"]}):
            with self.subTest(identity=identity):
                with patch.object(SERVICE, "probe", return_value=identity), patch.object(SERVICE, "process_exists", return_value=True), patch.object(SERVICE.os, "kill") as kill:
                    with self.assertRaises(RuntimeError):
                        self.call_main("stop")
                self.assertEqual(state_path.read_bytes(), before)
                kill.assert_not_called()

    def test_invalid_runtime_state_is_unverified_and_preserved_by_commands(self):
        state_path, _ = self.write_runtime_state()
        state_path.write_text("[]")
        before = state_path.read_bytes()
        with patch.object(SERVICE, "probe") as probe, patch.object(SERVICE, "process_exists") as exists, patch.object(SERVICE.os, "kill") as kill:
            result, payload = self.call_main("status")
            self.assertEqual(result, 2)
            self.assertEqual(payload, {"status": "unverified", "service": None})
            for command in ("start", "stop"):
                with self.subTest(command=command), self.assertRaises(RuntimeError):
                    self.call_main(command)
                self.assertEqual(state_path.read_bytes(), before)
            probe.assert_not_called()
            exists.assert_not_called()
            kill.assert_not_called()

    def test_status_stopped_for_missing_or_dead_process_state(self):
        with patch.object(SERVICE, "probe", return_value=None), patch.object(SERVICE, "process_exists", return_value=False):
            result, payload = self.call_main("status")
            self.assertEqual((result, payload), (1, {"status": "stopped", "service": None}))
            self.write_runtime_state()
            result, payload = self.call_main("status")
            self.assertEqual((result, payload), (1, {"status": "stopped", "service": None}))

    def test_stop_retains_state_if_confirmed_process_remains_alive(self):
        state_path, state = self.write_runtime_state()
        before = state_path.read_bytes()
        with patch.object(SERVICE, "probe", return_value={"pid": state["pid"], "instance": state["instance"]}), patch.object(SERVICE, "process_exists", return_value=True), patch.object(SERVICE.os, "kill") as kill, patch.object(SERVICE.time, "sleep"):
            with self.assertRaises(RuntimeError):
                self.call_main("stop")
        kill.assert_called_once_with(state["pid"], SERVICE.signal.SIGTERM)
        self.assertEqual(state_path.read_bytes(), before)

    def test_stop_does_not_unlink_replaced_runtime_state(self):
        state_path, state = self.write_runtime_state()
        replacement = {**state, "pid": 434343, "instance": "replacement"}

        def replace_state(pid, sig):
            state_path.write_text(json.dumps(replacement))

        with patch.object(SERVICE, "probe", return_value={"pid": state["pid"], "instance": state["instance"]}), patch.object(SERVICE, "process_exists", return_value=False), patch.object(SERVICE.os, "kill", side_effect=replace_state) as kill:
            with self.assertRaises(RuntimeError):
                self.call_main("stop")
        kill.assert_called_once_with(state["pid"], SERVICE.signal.SIGTERM)
        self.assertEqual(json.loads(state_path.read_text()), replacement)

    def assert_start_persistence_failure_is_cleaned_up(self, operation, wait_timeout=False):
        state_path, state = self.write_runtime_state(port=8765, instance="previous")
        before = state_path.read_bytes()
        child = Mock(pid=434343)
        child.poll.return_value = None
        child.wait.return_value = 0
        if wait_timeout:
            child.wait.side_effect = [SERVICE.subprocess.TimeoutExpired("fixture", 5), 0]
        identity = {"pid": child.pid, "instance": "fresh"}
        with patch.object(SERVICE, "probe", side_effect=lambda port: None if port == state["port"] else identity), patch.object(SERVICE, "process_exists", return_value=False), patch.object(SERVICE.uuid, "uuid4", return_value=SimpleNamespace(hex="fresh")), patch.object(SERVICE.subprocess, "Popen", return_value=child) as spawn, patch.object(SERVICE.os, "kill") as kill, patch.object(Path, operation, side_effect=OSError("fixture state persistence failure")):
            with self.assertRaises(OSError):
                self.call_main("start")
        spawn.assert_called_once()
        child.terminate.assert_called_once_with()
        if wait_timeout:
            child.kill.assert_called_once_with()
            self.assertEqual(child.wait.call_count, 2)
        else:
            child.kill.assert_not_called()
            child.wait.assert_called_once_with(timeout=5)
        kill.assert_not_called()
        self.assertEqual(state_path.read_bytes(), before)

    def test_start_write_failure_cleans_up_new_child_and_preserves_state(self):
        self.assert_start_persistence_failure_is_cleaned_up("write_text")

    def test_start_replace_failure_cleans_up_new_child_and_preserves_state(self):
        self.assert_start_persistence_failure_is_cleaned_up("replace")

    def test_start_failure_kills_only_its_child_after_cleanup_timeout(self):
        self.assert_start_persistence_failure_is_cleaned_up("write_text", wait_timeout=True)

    def test_handler_unique_host_redirects_root_without_report(self):
        (self.root / "reports" / "cad-atlas.html").unlink()
        for host in ("127.0.0.1:8877", "localhost:8877"):
            with self.subTest(host=host):
                handler = self.make_handler("/", (host,))
                handler.do_HEAD()
                handler.send_error.assert_not_called()
                handler.send_response.assert_called_once_with(302)
                handler.send_header.assert_any_call("Location", "/reports/cad-atlas.html")

    def test_handler_rejects_missing_wrong_or_duplicate_host(self):
        for hosts in (
            (), ("evil.example",), ("127.0.0.1:8765",),
            ("127.0.0.1:8877", "evil.example"),
            ("evil.example", "127.0.0.1:8877"),
            ("127.0.0.1:8877", "127.0.0.1:8877"),
        ):
            with self.subTest(hosts=hosts):
                handler = self.make_handler("/", hosts)
                handler.do_HEAD()
                handler.send_error.assert_called_once_with(404)
                handler.send_response.assert_not_called()

    def test_handler_rejects_malformed_url_without_raising(self):
        handler = self.make_handler("http://[bad]/")
        handler.do_HEAD()
        handler.send_error.assert_called_once_with(404)
        handler.send_response.assert_not_called()

    def test_handler_preserves_original_file_route(self):
        folder = self.root / "experiments" / "example" / "outputs" / "frozen"
        folder.mkdir(parents=True)
        original = folder / "01_bolt.py"
        original.write_text("# fixture\n")
        handler = self.make_handler("/experiments/example/outputs/frozen/01_bolt.py")
        with patch.object(SERVICE.SimpleHTTPRequestHandler, "do_HEAD") as head:
            handler.do_HEAD()
        head.assert_called_once_with()
        handler.send_error.assert_not_called()
        self.assertEqual(Path(handler.approved_file), original)


if __name__ == "__main__":
    unittest.main()
