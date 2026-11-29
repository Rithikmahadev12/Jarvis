import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

from jarvis_cat import guard


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _go(self, send_body):
        routes = {"/real.jpg": (200, "image/jpeg"), "/page": (200, "text/html"), "/fake.jpg": (200, "text/html"),
                  "/gone": (404, "text/html"), "/locked": (403, "text/html")}
        code, kind = routes.get(self.path, (404, "text/html"))
        self.send_response(code); self.send_header("Content-Type", kind); self.send_header("Content-Length", "2")
        self.end_headers()
        if send_body:
            self.wfile.write(b"ok")

    def do_HEAD(self): self._go(False)
    def do_GET(self): self._go(True)


def serve():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def test_placeholder_hosts_never_make_a_request():
    for u in ("https://example.com/tonystark.jpg", "http://www.example.org/x", "https://via.placeholder.com/300",
              "https://yourdomain.com/img.png", "https://placekitten.com/200/300"):
        assert guard.is_placeholder(u), u
    assert not guard.is_placeholder("https://github.com/anthropics")
    assert not guard.check_url("https://example.com/tonystark.jpg")


def test_check_url_against_a_real_server():
    srv, base = serve()
    try:
        assert guard.check_url(base + "/real.jpg")
        assert guard.check_url(base + "/page")
        assert not guard.check_url(base + "/gone")
        assert not guard.check_url(base + "/fake.jpg")        # .jpg that answers with html is not an image
        assert guard.check_url(base + "/locked")             # 403: exists, just won't talk to a script
    finally:
        srv.shutdown()


def test_unresolvable_host_is_dropped_only_when_the_internet_is_up(monkeypatch):
    def boom(*a, **k):
        raise requests.exceptions.ConnectionError("Failed to resolve 'tonystark-pics.net' (getaddrinfo failed)")
    monkeypatch.setattr(requests, "head", boom)
    monkeypatch.setattr(guard, "_internet_up", lambda http: True)
    assert not guard.check_url("https://tonystark-pics.net/a.jpg")
    monkeypatch.setattr(guard, "_internet_up", lambda http: False)    # offline proves nothing
    assert guard.check_url("https://tonystark-pics.net/a.jpg")


def test_scrub_removes_only_the_bad_links():
    good, bad = "https://github.com/x", "https://example.com/tonystark.jpg"
    text = f"Here you go: {bad}\nand [the repo]({good}) plus [pic]({bad})."
    out, removed = guard.scrub(text, check=lambda u: u == good)
    assert removed == [bad]
    assert bad not in out and good in out and "the repo" in out and "pic" in out and guard.REMOVED in out


def test_scrub_leaves_plain_text_alone_and_trims_punctuation():
    assert guard.scrub("no links here")[0] == "no links here"
    out, removed = guard.scrub("see https://example.com/a.jpg.", check=lambda u: False)
    assert removed == ["https://example.com/a.jpg"] and out.endswith(guard.REMOVED + ".")
