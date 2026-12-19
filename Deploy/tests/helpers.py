import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from Deploy.lib.common import DeployError
from Deploy.lib.config import Config


def make_config(environment="test", **values):
    defaults = {"REMOTE_HOST": "203.0.113.10", "FRONTEND_URL": "https://test.example.com"}
    return Config(environment, {**defaults, **values})


class FakeRunner:
    """Record commands; ``failures`` maps a command substring to the number of failures."""

    def __init__(self, failures=None):
        self.calls = []
        self.failures = dict(failures or {})

    def __call__(self, args, *, cwd=None, env=None, input_text=None, secrets=(), check=True):
        args = [str(arg) for arg in args]
        self.calls.append(args)
        command = " ".join(args)
        code = 0
        for pattern, remaining in self.failures.items():
            if pattern in command and remaining:
                self.failures[pattern] = remaining - 1
                code = 1
                break
        result = subprocess.CompletedProcess(args, code, stdout="", stderr="failed" if code else "")
        if check and code:
            raise DeployError(f"{args[0]} failed")
        return result

    def commands(self, needle):
        return [call for call in self.calls if needle in " ".join(call)]


class ObjectServer:
    """In-memory object store over loopback HTTP for object storage client tests."""

    def __init__(self):
        self.objects = {}
        self.requests = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def _handler(self):
        store = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def lowered(self):
                # HTTP header names are case-insensitive; urllib capitalizes them.
                return {name.lower(): value for name, value in self.headers.items()}

            def reply(self, status, body=b""):
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_PUT(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length) if length else b""
                lowered = self.lowered()
                store.requests.append(("PUT", self.path, lowered))
                if "x-cos-copy-source" in lowered:
                    source_key = "/" + lowered["x-cos-copy-source"].lstrip("/").split("/", 1)[1]
                elif "x-oss-copy-source" in lowered:
                    source_key = "/" + lowered["x-oss-copy-source"].lstrip("/")
                else:
                    source_key = None
                if source_key is not None:
                    if source_key not in store.objects:
                        self.reply(404, b"<Error><Code>NoSuchKey</Code></Error>")
                        return
                    store.objects[self.path] = store.objects[source_key]
                    self.reply(
                        200,
                        b'<CopyObjectResult><ETag>"copied"</ETag><LastModified>2026-01-01T00:00:00.000Z</LastModified></CopyObjectResult>',
                    )
                    return
                store.objects[self.path] = body
                self.reply(200)

            def do_GET(self):
                store.requests.append(("GET", self.path, self.lowered()))
                if self.path in store.objects:
                    self.reply(200, store.objects[self.path])
                else:
                    self.reply(404)

            def do_DELETE(self):
                store.requests.append(("DELETE", self.path, self.lowered()))
                store.objects.pop(self.path, None)
                self.reply(204)

        return Handler


class TemporaryDirectoryMixin:
    def setUp(self):
        super().setUp()
        self._temporary = tempfile.TemporaryDirectory(prefix="apptemplate-test-")
        self.tmp = Path(self._temporary.name)

    def tearDown(self):
        self._temporary.cleanup()
        super().tearDown()
