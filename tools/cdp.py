"""Minimal Chrome DevTools Protocol client.

No websocket library, because the exe has to run on a machine where nothing is
installed. Just the HTTP upgrade and the frame codec, which is all CDP needs.

Chrome and Edge are single-instance per profile, so attaching over CDP is the
only way to drive a window that is already logged in. It also means the browsers
are relaunched with --remote-debugging-port, which drops open tabs.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

LOOPBACK = "127.0.0.1"
DEFAULT_PORT = 9222

PROFILE_ROOT = Path(os.environ.get("JARVIS_HOME", Path.home() / ".jarvis")) / "profiles"

BROWSER_BINARIES = {
    "chrome": [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ],
    "edge": [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ],
    "opera": [
        r"C:\Users\{user}\AppData\Local\Programs\Opera GX\opera.exe",
        r"C:\Program Files\Opera GX\opera.exe",
    ],
}


class CDPError(Exception):
    pass


# ------------------------------------------------------------------ transport


class _WS:
    """Just enough RFC 6455 to talk to a local target."""

    def __init__(self, url: str, timeout: float = 20.0):
        if not url.startswith("ws://"):
            raise CDPError(f"not a ws url: {url}")
        rest = url[5:]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host or LOOPBACK, int(port or 80)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        header = b""
        while b"\r\n\r\n" not in header:
            chunk = self.sock.recv(1024)
            if not chunk:
                raise CDPError("handshake closed")
            header += chunk
        if b"101" not in header.split(b"\r\n", 1)[0]:
            raise CDPError(f"handshake refused: {header.split(chr(13).encode())[0]!r}")
        expect = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        ).decode()
        if expect.encode() not in header:
            raise CDPError("bad accept key")

    def send(self, payload: str):
        blob = payload.encode()
        mask = os.urandom(4)
        header = bytearray([0x81])
        n = len(blob)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        header += mask
        self.sock.sendall(bytes(header) + bytes(b ^ mask[i % 4] for i, b in enumerate(blob)))

    def _exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise CDPError("closed")
            buf += chunk
        return buf

    def recv(self, timeout: float = 20.0):
        self.sock.settimeout(timeout)
        head = self._exact(2)
        opcode = head[0] & 0x0F
        length = head[1] & 0x7F
        if length == 126:
            length = struct.unpack(">H", self._exact(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", self._exact(8))[0]
        mask = self._exact(4) if head[1] & 0x80 else None
        data = self._exact(length)
        if mask:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        if opcode == 0x9:
            self.send_raw_pong(data)
            return None
        if opcode == 0x8:
            raise CDPError("closed by peer")
        return data.decode("utf-8", "replace") if opcode in (0x1, 0x0) else None

    def send_raw_pong(self, data):
        if not data:
            return
        mask = os.urandom(4)
        self.sock.sendall(bytes([0x8A, 0x80 | len(data)]) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def http_json(port: int, path: str, timeout: float = 5.0):
    try:
        with urllib.request.urlopen(f"http://{LOOPBACK}:{port}{path}", timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError):
        return None


def is_up(port: int = DEFAULT_PORT) -> bool:
    return http_json(port, "/json/version", timeout=2.0) is not None


def binary_for(name: str) -> str:
    for cand in BROWSER_BINARIES.get(name, []):
        cand = cand.format(user=os.environ.get("USERNAME", ""))
        if Path(cand).exists():
            return cand
    raise CDPError(f"{name}: binary not found in the usual install paths")


def launch(name: str, port: int = DEFAULT_PORT, profile: str | None = None, urls=()):
    """Start (or restart) a browser with the debug port open, on a private profile copy."""
    exe = binary_for(name)
    user_dir = PROFILE_ROOT / (profile or name)
    user_dir.mkdir(parents=True, exist_ok=True)
    args = [
        exe,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={user_dir}",
        "--remote-allow-origins=*",
        "--no-first-run",
        "--no-default-browser-check",
        "--restore-last-session",
    ]
    for url in urls:
        args.append(url)
    proc = subprocess.Popen(args, close_fds=True)
    deadline = time.time() + 40
    while time.time() < deadline:
        if is_up(port):
            return proc
        time.sleep(0.4)
    raise CDPError(f"{name} did not open a debug port within 40s")


# --------------------------------------------------------------------- session


class Tab:
    def __init__(self, ws_url: str):
        self.ws = _WS(ws_url)
        self._id = 0
        self.events: list[dict] = []

    def call(self, method: str, params: dict | None = None, timeout: float = 20.0):
        self._id += 1
        msg_id = self._id
        self.ws.send(json.dumps({"id": msg_id, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = self.ws.recv(timeout=max(0.5, deadline - time.time()))
            if raw is None:
                continue
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == msg_id:
                if "error" in msg:
                    raise CDPError(f"{method}: {msg['error'].get('message')}")
                return msg.get("result", {})
            if "method" in msg:
                self.events.append(msg)
        raise CDPError(f"{method}: timed out after {timeout}s")

    def eval(self, expression: str, timeout: float = 20.0):
        res = self.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
            timeout,
        )
        return (res.get("result") or {}).get("value")

    def navigate(self, url: str, timeout: float = 45.0):
        self.call("Page.navigate", {"url": url})
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.eval("document.readyState") == "complete":
                return True
            time.sleep(0.3)
        return False

    def inner_text(self) -> str:
        return self.eval("document.body ? document.body.innerText : ''") or ""

    def screenshot(self, path) -> bool:
        try:
            res = self.call("Page.captureScreenshot", {"format": "png"}, timeout=30)
            import base64 as b64

            Path(path).write_bytes(b64.b64decode(res["data"]))
            return True
        except (CDPError, KeyError):
            return False

    def type_into(self, selector: str, text: str, submit_selector: str | None = None) -> bool:
        script = """
        (sel, val) => {
          const el = document.querySelector(sel);
          if (!el) return 0;
          el.focus();
          const setter = Object.getOwnPropertyDescriptor(
            el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype,
            'value').set;
          setter.call(el, val);
          el.dispatchEvent(new Event('input', {bubbles: true}));
          el.dispatchEvent(new Event('change', {bubbles: true}));
          return 1;
        }
        """
        hit = self.eval(f"({script})({json.dumps(selector)}, {json.dumps(text)})")
        if not hit:
            return False
        if submit_selector:
            self.eval(f"(() => {{ const b = document.querySelector({json.dumps(submit_selector)}); if (b) b.click(); return 1; }})()")
        else:
            self.eval(
                "(() => { const f = document.querySelector('form'); "
                "if (f && f.requestSubmit) f.requestSubmit(); return 1; })()"
            )
        return True

    def close(self):
        self.ws.close()


def open_tab(port: int = DEFAULT_PORT, url: str = "about:blank", reuse: bool = False) -> Tab:
    """Open a fresh tab, or reuse one whose URL already matches."""
    tabs = http_json(port, "/json/list") or []
    if reuse:
        for t in tabs:
            if t.get("type") == "page" and url.split("?")[0] in (t.get("url") or ""):
                return Tab(t["webSocketDebuggerUrl"])

    try:
        with urllib.request.urlopen(
            f"http://{LOOPBACK}:{port}/json/new?{urllib.parse.quote(url, safe=':/?=&')}",
            timeout=10,
            data=b"",
        ) as r:
            info = json.loads(r.read().decode())
    except urllib.error.HTTPError:
        # Older builds insist on PUT for /json/new.
        req = urllib.request.Request(
            f"http://{LOOPBACK}:{port}/json/new?{urllib.parse.quote(url, safe=':/?=&')}", method="PUT"
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            info = json.loads(r.read().decode())

    tab = Tab(info["webSocketDebuggerUrl"])
    tab.call("Page.enable")
    tab.call("Runtime.enable")
    tab.call("Network.enable")
    return tab


def find_tab_by_url(fragment: str, port: int = DEFAULT_PORT):
    for t in http_json(port, "/json/list") or []:
        if t.get("type") == "page" and fragment in (t.get("url") or ""):
            return Tab(t["webSocketDebuggerUrl"])
    return None
