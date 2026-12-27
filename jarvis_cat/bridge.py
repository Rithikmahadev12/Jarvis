"""The local door into the running Jarvis app: 127.0.0.1, a random port, a token file.

Only what the terminal agent needs:
  GET  /info          who is there
  POST /ask           a question for the notch and WhatsApp; blocks until an answer
  POST /answer        an answer typed here or clicked on the notch
  POST /stop          stop whatever runs
  POST /skydive       run a screen task, streaming its steps as NDJSON
"""

from __future__ import annotations

import json
import os
import queue
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

READ_TIMEOUT = 90


def token_path() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    return root / "JarvisApp" / "bridge.json"


def free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "JarvisBridge/1"

    @property
    def bridge(self):
        return self.server.bridge  # type: ignore[attr-defined]

    def log_message(self, *_a) -> None:
        pass

    # --- plumbing -------------------------------------------------------
    def _body(self) -> dict:
        try:
            length = int(self.headers.get("content-length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw or b"{}")
        except ValueError:
            return {}

    def _ok(self) -> bool:
        return (self.headers.get("x-jarvis-token") or "") == self.bridge.token

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _deny(self) -> None:
        self._send(401, {"error": "bad token"})

    # --- routes ---------------------------------------------------------
    def do_GET(self) -> None:
        if not self._ok():
            return self._deny()
        if self.path.startswith("/info"):
            return self._send(200, {"app": "jarvis", "busy": self.bridge.busy, "pid": os.getpid()})
        if self.path.startswith("/events"):
            return self._event_stream()
        self._send(404, {"error": "no route"})

    def do_POST(self) -> None:
        if not self._ok():
            return self._deny()
        body = self._body()
        if self.path.startswith("/answer"):
            self.bridge.answer(str(body.get("id") or ""), bool(body.get("ok")))
            return self._send(200, {"ok": True})
        if self.path.startswith("/ask"):
            return self._ask(body)
        if self.path.startswith("/stop"):
            return self._send(200, {"ok": self.bridge.stop()})
        if self.path.startswith("/skydive"):
            return self._skydive(body)
        if self.path.startswith("/say"):
            self.bridge.emit("say", {"text": str(body.get("text") or "")})
            return self._send(200, {"ok": True})
        self._send(404, {"error": "no route"})

    def _ask(self, body: dict) -> None:
        prompt_id = str(body.get("id") or "")
        question = str(body.get("question") or "")[:400]
        reason = str(body.get("reason") or "")[:200]
        if not prompt_id:
            return self._send(400, {"error": "id missing"})
        box: queue.Queue = queue.Queue()
        self.bridge.pending[prompt_id] = box.put
        self.bridge.emit("ask", {"id": prompt_id, "question": question, "reason": reason})
        try:
            ok = box.get(timeout=READ_TIMEOUT)
        except queue.Empty:
            ok = False
        finally:
            self.bridge.pending.pop(prompt_id, None)
        self._send(200, {"ok": bool(ok)})

    def _skydive(self, body: dict) -> None:
        goal = str(body.get("goal") or "").strip()
        expect = str(body.get("expect") or "").strip()
        if not goal:
            return self._send(400, {"error": "goal missing"})
        self.send_response(200)
        self.send_header("content-type", "application/x-ndjson")
        self.send_header("transfer-encoding", "chunked")
        self.end_headers()
        events: queue.Queue = queue.Queue()

        def sink(kind: str, data: dict) -> None:
            events.put({"kind": kind, **data})

        self.bridge.start_skydive(goal, expect, sink)
        while True:
            try:
                item = events.get(timeout=600)
            except queue.Empty:
                item = {"kind": "done", "summary": "kept going too long", "shots": []}
            payload = (json.dumps(item) + "\n").encode()
            self.wfile.write(f"{len(payload):x}\r\n".encode() + payload + b"\r\n")
            self.wfile.flush()
            if item.get("kind") == "done":
                break
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()

    def _event_stream(self) -> None:
        self.send_response(200)
        self.send_header("content-type", "application/x-ndjson")
        self.send_header("transfer-encoding", "chunked")
        self.end_headers()
        listener = queue.Queue()
        self.bridge.listeners.add(listener)
        try:
            while not self.bridge.closed:
                try:
                    item = listener.get(timeout=20)
                except queue.Empty:
                    payload = b'{"kind":"ping"}\n'
                else:
                    payload = (json.dumps(item) + "\n").encode()
                self.wfile.write(f"{len(payload):x}\r\n".encode() + payload + b"\r\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.bridge.listeners.discard(listener)


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, port: int) -> None:
        super().__init__(self._bind(port), _Handler)
        self.token = os.urandom(16).hex()
        self.pending: dict[str, callable] = {}
        self.listeners: set[queue.Queue] = set()
        self.closed = False
        self.busy = False
        self.on_skydive = None
        self.on_answer = None
        self.on_stop = None
        self.bridge = self
        self._skydive_sink = None

    @staticmethod
    def _bind(port: int) -> tuple[str, int]:
        return ("127.0.0.1", port or free_port())

    # --- app side -------------------------------------------------------
    def start(self) -> int:
        threading.Thread(target=self.serve_forever, daemon=True, name="jarvis-bridge").start()
        path = token_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"port": self.server_address[1], "token": self.token}), encoding="utf-8")
        self.port = self.server_address[1]
        return self.port

    def emit(self, kind: str, data: dict | None = None) -> None:
        event = {"kind": kind, **(data or {})}
        for box in list(self.listeners):
            try:
                box.put_nowait(event)
            except queue.Full:
                pass

    def answer(self, prompt_id: str, ok: bool) -> None:
        settle = self.pending.get(prompt_id)
        if settle:
            settle(ok)
        elif self.on_answer:
            self.on_answer(prompt_id, ok)

    def stop(self) -> bool:
        if self.on_stop:
            self.on_stop()
            self.emit("stopped", {})
            return True
        return False

    def start_skydive(self, goal: str, expect: str, sink) -> None:
        if not self.on_skydive:
            sink("done", {"summary": "the app has no Skydive loaded", "shots": []})
            return
        self.busy = True

        def run() -> None:
            try:
                self.on_skydive(goal, expect, sink)
            except Exception as exc:                      # noqa: BLE001
                sink("done", {"summary": f"Skydive failed: {type(exc).__name__}: {exc}", "shots": []})
            finally:
                self.busy = False

        threading.Thread(target=run, daemon=True, name="jarvis-bridge-skydive").start()

    def shutdown(self) -> None:
        self.closed = True
        try:
            token_path().unlink()
        except OSError:
            pass
        super().shutdown()


class BridgeClient:
    """What the CLI uses. Every call fails soft when the app is not running."""

    def __init__(self) -> None:
        self.port = 0
        self.token = ""
        self.reason = ""
        self.events: list[dict] = []
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(Path(token_path()).read_text(encoding="utf-8"))
            self.port, self.token = int(data.get("port") or 0), str(data.get("token") or "")
        except (OSError, ValueError, TypeError):
            self.reason = "the Jarvis app is not running"

    @property
    def usable(self) -> bool:
        return bool(self.port and self.token)

    def _call(self, path: str, payload: dict | None = None, timeout: float = 5.0) -> dict:
        import urllib.request
        url = f"http://127.0.0.1:{self.port}{path}"
        data = None if payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(url, data=data, method="POST" if payload is not None else "GET",
                                     headers={"x-jarvis-token": self.token, "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read() or b"{}")
        except (OSError, ValueError):
            return {}

    def ask(self, prompt_id: str, question: str, reason: str, settle) -> None:
        def run() -> None:
            result = self._call("/ask", {"id": prompt_id, "question": question, "reason": reason},
                                timeout=READ_TIMEOUT + 5)
            if result:
                settle(bool(result.get("ok")))
        threading.Thread(target=run, daemon=True, name="jarvis-bridge-ask").start()

    def dismiss(self, prompt_id: str, ok: bool) -> None:
        threading.Thread(target=self._call, args=("/answer", {"id": prompt_id, "ok": ok}),
                         daemon=True).start()

    def answer(self, prompt_id: str, ok: bool) -> None:
        self._call("/answer", {"id": prompt_id, "ok": ok})

    def stop(self) -> None:
        self._call("/stop", {})

    def skydive(self, goal: str, expect: str, on_line) -> str:
        """Stream the steps; returns the closing summary."""
        import urllib.request
        if not self.usable:
            return "the Jarvis app is not running, so Skydive cannot drive the screen"
        url = f"http://127.0.0.1:{self.port}/skydive"
        req = urllib.request.Request(url, data=json.dumps({"goal": goal, "expect": expect}).encode(),
                                     method="POST", headers={"x-jarvis-token": self.token,
                                                             "content-type": "application/json"})
        summary, shots = "Skydive finished.", []
        try:
            with urllib.request.urlopen(req, timeout=900) as resp:
                for raw in resp:
                    try:
                        item = json.loads(raw)
                    except ValueError:
                        continue
                    kind = item.get("kind")
                    if kind == "step":
                        on_line(str(item.get("text") or ""))
                    elif kind == "shot":
                        shots.append(str(item.get("path") or ""))
                    elif kind == "done":
                        summary = str(item.get("summary") or summary)
        except OSError as exc:
            return f"Skydive broke off: {type(exc).__name__}"
        if shots:
            summary += "\nscreenshots: " + ", ".join(p for p in shots if p)
        return summary
