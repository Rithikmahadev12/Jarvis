"""The notch's chat box -> Jarvis. A loopback-only listener the island posts to."""

from __future__ import annotations

import json

PORT = 47824
HEADER = "X-Jarvis-Island"      # a web page can't send this without a preflight, which is never answered


def start(answer, port: int = PORT):
    """Serve POST /ask {"text"} -> {"reply"}. Returns the server, or None with the reason printed."""
    try:
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                if self.path != "/ask" or self.headers.get(HEADER) != "1" or self.headers.get("Origin"):
                    self.send_error(403)
                    return
                try:
                    size = min(int(self.headers.get("Content-Length") or 0), 20000)
                    data = json.loads(self.rfile.read(size))
                    text, mode = str(data["text"]).strip(), str(data.get("mode") or "")
                    reply = answer(text, mode) if mode else answer(text)
                except Exception as exc:
                    reply = f"Jarvis couldn't answer: {type(exc).__name__}: {exc}"
                body = json.dumps({"reply": reply}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server
    except Exception as exc:
        print(f"  notch   : typing from the notch is off ({type(exc).__name__}: {exc})")
        return None
