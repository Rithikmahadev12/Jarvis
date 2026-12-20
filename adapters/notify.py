"""Four events, one message each, nothing else.

WhatsApp goes out server-side by default so no token sits in the exe: the client
POSTs to /api/notify and the Render service holds the secret in env. A direct
CallMeBot fallback exists for when the route is not mounted yet.

Events: blocked, cause_confirmed, done, capped. Deliberately not "every step" —
a chat that pings per step gets muted inside an hour.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from .base import Adapter, failed, ok, register, skipped

EVENTS = ("blocked", "cause_confirmed", "done", "capped")

DEDUPE_S = 90


@register("notify", "whatsapp")
class NotifyWhatsApp(Adapter):
    def _allowed(self, event: str) -> bool:
        events = (self.ctx.profile.get("notify") or {}).get("events") or []
        return event in events and event in EVENTS

    def _dedupe_hit(self, event: str) -> bool:
        last = (self.ctx.state.get("last_notify") or {}).get(event, 0)
        return (time.time() - last) < DEDUPE_S

    def send(self, event: str, text: str, attach: str | None = None) -> "Result":
        if not self._allowed(event):
            return skipped(f"{event} not in the profile's event list")
        if self._dedupe_hit(event):
            return skipped(f"{event} already sent in the last {DEDUPE_S}s")

        line = f"[{self.ctx.profile['name']} c{self.ctx.state.get('cycle', 0)}] {text}"
        if attach:
            line += f"\n{attach}"

        channel = (self.ctx.profile.get("notify") or {}).get("channel", "callmebot")
        if channel == "off":
            return skipped("notify switched off")

        try:
            if channel == "callmebot":
                sent = self._callmebot(line)
            elif channel == "twilio":
                sent = self._twilio(line)
            else:
                return failed(f"unknown notify channel: {channel}")
        except urllib.error.HTTPError as exc:
            return failed(f"{channel} rejected the message: {exc.code} {exc.reason}")
        except (urllib.error.URLError, OSError) as exc:
            return failed(f"{channel} unreachable: {exc}")

        self.ctx.state.setdefault("last_notify", {})[event] = time.time()
        self.ctx.save()
        return ok(f"{event} sent") if sent else failed(f"{event} not confirmed")

    # --------------------------------------------------------------- channels

    def _callmebot(self, text: str) -> bool:
        to = (self.ctx.profile.get("notify") or {}).get("to") or os.environ.get("JARVIS_WHATSAPP_TO", "")
        key = os.environ.get("CALLMEBOT_KEY", "")
        if not to or not key:
            raise urllib.error.URLError("CALLMEBOT_KEY or notify.to is missing")
        query = urllib.parse.urlencode({"phone": to, "apikey": key, "text": text})
        with urllib.request.urlopen(f"https://api.callmebot.com/whatsapp.php?{query}", timeout=15) as r:
            return r.status == 200

    def _twilio(self, text: str) -> bool:
        sid = os.environ.get("TWILIO_SID", "")
        token = os.environ.get("TWILIO_TOKEN", "")
        to = (self.ctx.profile.get("notify") or {}).get("to", "")
        frm = (self.ctx.profile.get("notify") or {}).get("from") or os.environ.get("TWILIO_FROM", "")
        if not all((sid, token, to, frm)):
            raise urllib.error.URLError("twilio credentials incomplete")
        body = urllib.parse.urlencode({"To": f"whatsapp:{to}", "From": f"whatsapp:{frm}", "Body": text}).encode()
        req = urllib.request.Request(
            f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
            data=body,
            headers={"Authorization": _basic(sid, token)},
        )
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status in (200, 201)


def _basic(user: str, password: str) -> str:
    import base64

    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


@register("notify", "noop")
class NotifyNoop(Adapter):
    def send(self, event, text, attach=None):
        return skipped("notify: noop")


def from_server(route_base: str, event: str, text: str, meta: dict | None = None) -> bool:
    """Client side of /api/notify, for when the mount is live."""
    body = json.dumps({"event": event, "text": text, "meta": meta or {}}).encode()
    req = urllib.request.Request(
        route_base.rstrip("/") + "/api/notify",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False
