#!/usr/bin/env python3
"""Run a persistent, read-only CADLearn website on loopback only."""

from __future__ import annotations

import argparse
import functools
import http.client
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from urllib.parse import unquote, urlsplit
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


HOST = "127.0.0.1"
REPORT = "reports/cad-atlas.html"
PUBLIC_DIRS = {"reports", "datasets", "docs", "skills", "experiments", "src", "tools", "web", "tests"}
PUBLIC_FILES = {"README.md", "THIRD_PARTY.md", "requirements.txt", "requirements.lock", "pyproject.toml", "Makefile", "AGENTS.md"}


def request_file(root: Path, request: str) -> Path | None:
    """Reject hidden paths, traversal, caches, directories and symlinks."""
    try:
        decoded = unquote(urlsplit(request).path, errors="strict")
    except (UnicodeError, ValueError):
        return None
    if not decoded.startswith("/") or "\\" in decoded or "\0" in decoded:
        return None
    parts = decoded.lstrip("/").split("/")
    if any(not part or part.startswith(".") or part.casefold() in {"cache", "__pycache__", "working"} for part in parts):
        return None
    if parts[0] not in PUBLIC_DIRS and decoded.lstrip("/") not in PUBLIC_FILES:
        return None
    root = root.resolve()
    candidate = root
    try:
        for part in parts:
            candidate = candidate / part
            if candidate.is_symlink():
                return None
        resolved = candidate.resolve(strict=True)
        if not resolved.is_relative_to(root) or not resolved.is_file():
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    return resolved


class AtlasHandler(SimpleHTTPRequestHandler):
    server_version = "CADLearnLocal/1"
    sys_version = ""

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-CADLearn-Instance", self.server.instance)
        self.send_header("X-CADLearn-Pid", str(os.getpid()))
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def translate_path(self, path):
        return str(self.approved_file)

    def serve_file(self, head=False):
        port = self.server.server_port
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1 or hosts[0] not in {f"{HOST}:{port}", f"localhost:{port}"}:
            self.send_error(404)
            return
        try:
            path = urlsplit(self.path).path
        except ValueError:
            self.send_error(404)
            return
        if path == "/":
            self.send_response(302)
            self.send_header("Location", "/" + REPORT)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.approved_file = request_file(Path(self.directory), self.path)
        if self.approved_file is None:
            self.send_error(404)
            return
        if head:
            super().do_HEAD()
        else:
            super().do_GET()

    def do_GET(self):
        self.serve_file()

    def do_HEAD(self):
        self.serve_file(head=True)

    def list_directory(self, path):
        self.send_error(404)
        return None


def probe(port: int):
    connection = http.client.HTTPConnection(HOST, port, timeout=2)
    try:
        # The management identity must remain available if the report disappears.
        connection.request("HEAD", "/")
        response = connection.getresponse()
        if response.status != 302 or response.getheader("Location") != "/" + REPORT:
            return None
        instance = response.getheader("X-CADLearn-Instance")
        pid = response.getheader("X-CADLearn-Pid")
        if not instance or not pid or not pid.isdecimal():
            return None
        return {"instance": instance, "pid": int(pid)}
    except (OSError, http.client.HTTPException):
        return None
    finally:
        connection.close()


def read_state(path: Path):
    try:
        if path.stat().st_size > 16384:
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict) and type(value.get("port")) is int and type(value.get("pid")) is int:
            if 1 <= value["port"] <= 65535 and value["pid"] > 1 and isinstance(value.get("instance"), str):
                return value
    except (OSError, ValueError):
        pass
    return None


def running(state):
    return bool(state and probe(state["port"]) == {"pid": state["pid"], "instance": state["instance"]})


def process_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def run_service(root: Path, port: int, instance: str):
    handler = functools.partial(AtlasHandler, directory=str(root))
    server = ThreadingHTTPServer((HOST, port), handler)
    server.instance = instance
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("start", "status", "stop", "serve"))
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--port", type=int, default=8877)
    parser.add_argument("--instance", default="")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    root = args.root.resolve()
    if args.command in {"start", "serve"} and request_file(root, "/" + REPORT) is None:
        parser.error("CAD atlas report is missing or unsafe")
    if args.command == "serve":
        run_service(root, args.port, args.instance)
        return 0

    runtime = root / ".local" / "atlas-service"
    state_path = runtime / "state.json"
    state = read_state(state_path)
    if state_path.exists() and state is None:
        if args.command == "status":
            print(json.dumps({"status": "unverified", "service": None}))
            return 2
        raise RuntimeError("invalid runtime state; state was preserved")
    active = running(state)
    unverified = bool(state and not active and process_exists(state["pid"]))
    if args.command == "status":
        if unverified:
            print(json.dumps({"status": "unverified", "service": state}))
            return 2
        print(json.dumps({"status": "running" if active else "stopped", "service": state if active else None}))
        return 0 if active else 1
    if unverified:
        raise RuntimeError("service identity is unverified; state was preserved")
    if args.command == "stop":
        if active:
            try:
                os.kill(state["pid"], signal.SIGTERM)
            except ProcessLookupError:
                pass
            for _ in range(30):
                if not process_exists(state["pid"]):
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError("service did not stop; state was preserved")
        if state_path.exists():
            if read_state(state_path) != state:
                raise RuntimeError("runtime state changed during stop; state was preserved")
            state_path.unlink()
        print(json.dumps({"status": "stopped"}))
        return 0
    if active:
        print(json.dumps({"status": "already_running", "service": state}))
        return 0

    runtime.mkdir(parents=True, exist_ok=True)
    instance = uuid.uuid4().hex
    log_path = runtime / "server.log"
    with log_path.open("ab", buffering=0) as log:
        # Detach the deployment from the command/session, not from the machine.
        process = subprocess.Popen(
            [sys.executable, "-B", str(Path(__file__).resolve()), "serve", "--root", str(root),
             "--port", str(args.port), "--instance", instance],
            cwd=root, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
        )
    expected = {"pid": process.pid, "instance": instance}
    try:
        for _ in range(50):
            if process.poll() is not None:
                raise RuntimeError(f"service failed to start; inspect {log_path}")
            if probe(args.port) == expected:
                state = {"pid": process.pid, "instance": instance, "port": args.port,
                         "url": f"http://{HOST}:{args.port}/", "report_url": f"http://{HOST}:{args.port}/{REPORT}",
                         "root": str(root), "log": str(log_path)}
                temporary = state_path.with_suffix(".tmp")
                temporary.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
                temporary.replace(state_path)
                print(json.dumps({"status": "started", "service": state}))
                return 0
            time.sleep(0.1)
        raise RuntimeError(f"service readiness check failed; inspect {log_path}")
    except BaseException:
        # Only terminate the child created by this invocation, never an unverified PID.
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        raise


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
