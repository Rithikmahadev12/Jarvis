import json, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from jarvis_cat import config
from jarvis_cat.brain import JarvisClient, ApprovalStream, ServerManager, parse_sse

SEEN = {}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _json(self, obj, code=200):
        raw = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/health":
            return self._json({"ok": True})
        if self.path.startswith("/api/proactive/nudges/"):
            return self._json({"nudge": {"text": "Sir, standup starts in 5 minutes."}})
        if self.path == "/api/approvals/stream":
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
            self.wfile.write(b'event: snapshot\ndata: {"pending":[],"feed":[]}\n\n')
            self.wfile.write(b': ka\n\nevent: approval\ndata: {"id":"a1","title":"Run a command","canAlways":true}\n\n')
            self.wfile.flush(); time.sleep(0.3); return
        self._json({}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        SEEN[self.path] = body
        if self.path == "/api/chat":
            return self._json({"reply": "Done, Sir."})
        if self.path == "/api/transcribe":
            return self._json({"text": "hello there"})
        if self.path.endswith("/decide"):
            return self._json({"ok": True})
        self._json({}, 404)


def _server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _cfg(url):
    c = config.load(); c["server_url"] = url; c["user"] = "rithik"; return c


def test_chat_nudge_decide_transcribe():
    srv, url = _server()
    c = JarvisClient(_cfg(url))
    assert c.chat("hi") == "Done, Sir."
    assert SEEN["/api/chat"]["sessionId"] == "jarvis-cat" and SEEN["/api/chat"]["message"] == "hi"
    assert c.nudge() == "Sir, standup starts in 5 minutes."
    assert c.decide("a1", "allow") == (True, "")
    assert c.transcribe(b"RIFFxxxx") == "hello there"
    assert SEEN["/api/transcribe"]["mimeType"] == "audio/wav"
    srv.shutdown()


def test_sse_stream_events():
    srv, url = _server()
    got = []
    s = ApprovalStream(url, lambda e, d: got.append((e, d)))
    s.start(); time.sleep(0.8); s.stop()
    assert got[0][0] == "snapshot"
    assert ("approval", {"id": "a1", "title": "Run a command", "canAlways": True}) in got
    srv.shutdown()


def test_parse_sse_multiline_and_comments():
    lines = [": ka", "event: step", 'data: {"a":', 'data: 1}', "", "data: nonsense", ""]
    assert list(parse_sse(lines)) == [("step", {"a": 1})]


def test_attach_to_running_server_never_kills_it():
    srv, url = _server()
    m = ServerManager(_cfg(url))
    ok, msg = m.ensure_running()
    assert ok and not m.spawned
    m.shutdown()                      # must be a no-op
    assert m.is_up()
    srv.shutdown()


def test_config_defaults_read_owner():
    cfg = config.load()
    assert cfg["user"] == "rithik" and cfg["server_url"].endswith(":3000")


def test_remote_url_never_spawns_and_local_is_not_remote():
    c = config.load()
    c["server_url"] = "https://jarvis-6tig.onrender.com"
    assert ServerManager(c).remote
    c["server_url"] = "http://localhost:3000"
    assert not ServerManager(c).remote
    c["server_url"] = "http://127.0.0.1:3000"
    assert not ServerManager(c).remote
