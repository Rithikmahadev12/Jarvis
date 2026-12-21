"""Four events, one message each, nothing else.

Default channel is `repo`: reuse whatever WhatsApp sender this Jarvis tree
already has instead of standing up a second one. Discovery order is an explicit
module/function from the profile, a python sender function in the tree, an HTTP
route the server already exposes, then a provider whose env keys are already
present. CallMeBot and Twilio stay as explicit channels, they are just no longer
the default.

Events: blocked, cause_confirmed, done, capped. Deliberately not "every step" --
a chat that pings per step gets muted inside an hour.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .base import Adapter, failed, ok, register, skipped

EVENTS = ("blocked", "cause_confirmed", "done", "capped")

DEDUPE_S = 90

ROOT = Path(__file__).resolve().parent.parent

SKIP_DIRS = {
    ".git", "node_modules", "dist", "build", ".next", "venv", ".venv", "__pycache__",
    "coverage", ".cache", ".jarvis", ".mypy_cache", ".pytest_cache",
}
TEXT_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".json", ".env", ".ini", ".toml", ".yaml", ".yml"}

PY_SENDER = re.compile(
    r"^\s*def\s+(send_whatsapp|notify_whatsapp|send_wa|wa_send|send_whatsapp_message|whatsapp_send)\s*\(",
    re.M,
)
ROUTE = re.compile(r"""["'`](/api/(?:notify|whatsapp|send|alert|text|wa))["'`]""")

# provider -> (marker, env keys that must all be set before it can be used)
PROVIDERS = {
    "waha": (r"WAHA_URL|WAHA_KEY", ("WAHA_URL",)),
    "ultramsg": (r"ultramsg\.com", ("ULTRAMSG_INSTANCE", "ULTRAMSG_TOKEN")),
    "greenapi": (r"green-?api\.com", ("GREENAPI_ID", "GREENAPI_TOKEN")),
    "meta": (r"graph\.facebook\.com", ("META_TOKEN", "META_PHONE_ID")),
    "twilio": (r"api\.twilio\.com", ("TWILIO_SID", "TWILIO_TOKEN", "TWILIO_FROM")),
    "callmebot": (r"callmebot\.com", ("CALLMEBOT_KEY",)),
}


def _walk(root: Path, limit: int):
    seen = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if Path(name).suffix.lower() not in TEXT_EXT:
                continue
            yield Path(dirpath) / name
            seen += 1
            if seen >= limit:
                return


def discover(root, max_files: int = 400, max_bytes: int = 262_144) -> dict:
    """Point at an existing sender in a tree. Bounded, never raises."""
    found = {"python": None, "route": None, "provider": None, "scanned": 0}
    root = Path(root)
    if not root.is_dir():
        return found
    for path in _walk(root, max_files):
        found["scanned"] += 1
        try:
            if path.stat().st_size > max_bytes:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if not found["python"] and path.suffix == ".py" and "adapters" not in path.parts:
            hit = PY_SENDER.search(text)
            if hit:
                found["python"] = {"file": str(path), "func": hit.group(1)}
        if not found["route"]:
            hit = ROUTE.search(text)
            if hit:
                found["route"] = {"path": hit.group(1), "file": str(path)}
        if not found["provider"]:
            for name, (marker, keys) in PROVIDERS.items():
                if re.search(marker, text, re.I) and all(os.environ.get(k) for k in keys):
                    found["provider"] = {"name": name}
                    break
        if found["python"] and found["route"] and found["provider"]:
            break
    return found


@register("notify", "whatsapp")
class NotifyWhatsApp(Adapter):
    def _allowed(self, event: str) -> bool:
        events = (self.ctx.profile.get("notify") or {}).get("events") or []
        return event in events and event in EVENTS

    def _dedupe_hit(self, event: str) -> bool:
        last = (self.ctx.state.get("last_notify") or {}).get(event, 0)
        return (time.time() - last) < DEDUPE_S

    def _cfg(self) -> dict:
        return self.ctx.profile.get("notify") or {}

    # ---------------------------------------------------------------- sending

    def send(self, event: str, text: str, attach: str | None = None):
        if not self._allowed(event):
            return skipped(f"{event} not in the profile's event list")
        if self._dedupe_hit(event):
            return skipped(f"{event} already sent in the last {DEDUPE_S}s")

        line = f"[{self.ctx.profile['name']} c{self.ctx.state.get('cycle', 0)}] {text}"
        if attach:
            line += f"\n{attach}"

        channel = self._cfg().get("channel", "repo")
        if channel == "off":
            return skipped("notify switched off")

        try:
            if channel in ("repo", "auto"):
                sent = self._via_repo(event, line)
            elif channel == "callmebot":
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
        return ok(f"{event} sent via {self.ctx.state.get('notify_via', channel)}") if sent else failed(
            f"{event} not confirmed"
        )

    def _root(self) -> str:
        return self._cfg().get("discover_in") or os.environ.get("JARVIS_ROOT") or str(ROOT)

    def _route_base(self) -> str:
        cfg = self._cfg()
        return (
            cfg.get("route_base")
            or os.environ.get("JARVIS_NOTIFY_BASE", "")
            or (self.ctx.profile.get("cdn") or {}).get("origin_url", "")
        )

    def _discovery(self, refresh: bool = False) -> dict:
        if refresh or not hasattr(self, "_found"):
            self._found = discover(self._root(), int(self._cfg().get("max_files", 400)))
            self.ctx.state["notify_discovery"] = {
                k: v for k, v in self._found.items() if k != "scanned"
            } | {"scanned": self._found["scanned"], "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        return self._found

    def _via_repo(self, event: str, text: str) -> bool:
        cfg = self._cfg()
        found = self._discovery()
        if cfg.get("module"):
            return self._via_python(Path(cfg["module"]), cfg.get("func") or "send", text, "profile")
        if found["python"]:
            return self._via_python(
                Path(found["python"]["file"]), found["python"]["func"], text, "python"
            )
        base = self._route_base()
        if found["route"] and base:
            return self._via_route(base, found["route"]["path"], event, text)
        if found["provider"]:
            return self._via_provider(found["provider"]["name"], text)
        if base:
            return self._via_route(base, "/api/notify", event, text)
        raise urllib.error.URLError(
            f"no WhatsApp sender found under {self._root()} and no route_base to fall back on"
        )

    # --------------------------------------------------------------- channels

    def _via_python(self, path: Path, func_name: str, text: str, how: str) -> bool:
        if not path.exists():
            raise urllib.error.URLError(f"sender module gone: {path}")
        spec = importlib.util.spec_from_file_location(f"_jarvis_notify_{path.stem}", path)
        if not spec or not spec.loader:
            raise urllib.error.URLError(f"cannot load {path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        func = getattr(mod, func_name, None)
        if not callable(func):
            raise urllib.error.URLError(f"{path} has no {func_name}()")

        required = [
            p
            for p in inspect.signature(func).parameters.values()
            if p.default is inspect.Parameter.empty
            and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
        ]
        to = self._cfg().get("to") or os.environ.get("JARVIS_WHATSAPP_TO", "")
        if len(required) >= 2:
            out = func(to, text)
        else:
            out = func(text)
        self.ctx.state["notify_via"] = f"{how}:{path.name}:{func_name}"
        return out is not False

    def _via_route(self, base: str, path: str, event: str, text: str) -> bool:
        body = json.dumps({"event": event, "text": text, "message": text}).encode()
        req = urllib.request.Request(
            base.rstrip("/") + path,
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            self.ctx.state["notify_via"] = f"route:{path}"
            return resp.status in (200, 201, 202, 204)

    def _via_provider(self, name: str, text: str) -> bool:
        to = self._cfg().get("to") or os.environ.get("JARVIS_WHATSAPP_TO", "")
        phone = re.sub(r"[^\d]", "", to)
        if not phone:
            raise urllib.error.URLError("notify.to is empty")

        if name == "waha":
            body = json.dumps({"chatId": f"{phone}@c.us", "text": text}).encode()
            req = urllib.request.Request(
                os.environ["WAHA_URL"].rstrip("/") + "/api/sendText",
                data=body,
                headers={"Content-Type": "application/json", "X-Api-Key": os.environ.get("WAHA_KEY", "")},
            )
        elif name == "ultramsg":
            query = urllib.parse.urlencode(
                {
                    "token": os.environ["ULTRAMSG_TOKEN"],
                    "to": f"+{phone}",
                    "body": text,
                }
            )
            req = urllib.request.Request(
                f"https://api.ultramsg.com/{os.environ['ULTRAMSG_INSTANCE']}/messages/chat?{query}",
                data=b"",
            )
        elif name == "greenapi":
            url = (
                f"https://api.green-api.com/waInstance{os.environ['GREENAPI_ID']}"
                f"/sendMessage/{os.environ['GREENAPI_TOKEN']}"
            )
            req = urllib.request.Request(
                url,
                data=json.dumps({"chatId": f"{phone}@c.us", "message": text}).encode(),
                headers={"Content-Type": "application/json"},
            )
        elif name == "meta":
            url = f"https://graph.facebook.com/v19.0/{os.environ['META_PHONE_ID']}/messages"
            req = urllib.request.Request(
                url,
                data=json.dumps(
                    {
                        "messaging_product": "whatsapp",
                        "to": phone,
                        "type": "text",
                        "text": {"body": text},
                    }
                ).encode(),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {os.environ['META_TOKEN']}",
                },
            )
        elif name == "twilio":
            return self._twilio(text)
        elif name == "callmebot":
            return self._callmebot(text)
        else:
            raise urllib.error.URLError(f"unknown provider {name}")

        with urllib.request.urlopen(req, timeout=20) as resp:
            self.ctx.state["notify_via"] = f"provider:{name}"
            return resp.status in (200, 201, 202)

    def _callmebot(self, text: str) -> bool:
        to = self._cfg().get("to") or os.environ.get("JARVIS_WHATSAPP_TO", "")
        key = os.environ.get("CALLMEBOT_KEY", "")
        if not to or not key:
            raise urllib.error.URLError("CALLMEBOT_KEY or notify.to is missing")
        query = urllib.parse.urlencode({"phone": to, "apikey": key, "text": text})
        with urllib.request.urlopen(f"https://api.callmebot.com/whatsapp.php?{query}", timeout=15) as r:
            self.ctx.state["notify_via"] = "callmebot"
            return r.status == 200

    def _twilio(self, text: str) -> bool:
        sid = os.environ.get("TWILIO_SID", "")
        token = os.environ.get("TWILIO_TOKEN", "")
        to = self._cfg().get("to", "")
        frm = self._cfg().get("from") or os.environ.get("TWILIO_FROM", "")
        if not all((sid, token, to, frm)):
            raise urllib.error.URLError("twilio credentials incomplete")
        body = urllib.parse.urlencode({"To": f"whatsapp:{to}", "From": f"whatsapp:{frm}", "Body": text}).encode()
        req = urllib.request.Request(
            f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
            data=body,
            headers={"Authorization": _basic(sid, token)},
        )
        with urllib.request.urlopen(req, timeout=20) as r:
            self.ctx.state["notify_via"] = "twilio"
            return r.status in (200, 201)

    # ------------------------------------------------------------------ probe

    def probe(self) -> str:
        """Report what the repo channel would use, without sending anything."""
        root = self._root()
        found = self._discovery(refresh=True)
        lines = [f"scanned {found['scanned']} files under {root}"]
        if self._cfg().get("module"):
            lines.append(f"profile pins module: {self._cfg()['module']}:{self._cfg().get('func', 'send')}")
        for kind, label in (("python", "python sender"), ("route", "http route"), ("provider", "provider")):
            hit = found[kind]
            if kind == "provider":
                lines.append(f"{label}: {hit['name']}" if hit else f"{label}: none with keys set")
            elif hit:
                lines.append(f"{label}: {hit.get('func') or hit.get('path')} in {hit.get('file')}")
            else:
                lines.append(f"{label}: none")
        lines.append(f"route_base: {self._route_base() or '(unset)'}")
        lines.append(f"recipient: {self._cfg().get('to') or os.environ.get('JARVIS_WHATSAPP_TO', '') or '(unset)'}")
        return "\n".join(lines)


def _basic(user: str, password: str) -> str:
    import base64

    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


@register("notify", "noop")
class NotifyNoop(Adapter):
    def send(self, event, text, attach=None):
        return skipped("notify: noop")

    def probe(self):
        return "notify: noop"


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
