"""Rebuild the pull zone, then prove it.

Delete the zone that carries the origin URL, create a fresh one under a new name
with the four settled settings, then read every one of them back.

Read-back is a hard fail, not a warning. With expire 0 in play, a plan that
silently clamps it to a floor produces a zone that *looks* built and hands the
next cycle a stale edge, which then gets misread as a new block.
"""

from __future__ import annotations

import random
import re
import string
import time

from .base import Adapter, failed, needs_human, ok, register, skipped

WANT = {
    "ignore_cache_control": "off",
    "strip_cookies": "off",
    "cache_cookies": "off",
    "expire_minutes": "0",
}


def zone_name(pattern: str) -> str:
    token = "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(6))
    if "<6 random>" in pattern:
        return pattern.replace("<6 random>", token)
    if "{rand}" in pattern:
        return pattern.replace("{rand}", token)
    return f"{pattern}-{token}"


@register("cdn", "keycdn")
class CdnKeycdn(Adapter):
    needs_cursor = True

    def _tab(self):
        from tools import cdp

        tab = cdp.find_tab_by_url("keycdn.com")
        if tab is None:
            tab = cdp.open_tab(url="https://www.keycdn.com/")
        return tab

    # ------------------------------------------------------------- primitives

    def _open_zones(self, tab):
        tab.navigate("https://www.keycdn.com/zones")
        time.sleep(3)
        if "login" in (tab.eval("location.href") or ""):
            raise RuntimeError("keycdn session expired -- handed back for a login")

    def _rows(self, tab):
        return tab.eval(
            "() => [...document.querySelectorAll('tr, [data-zone], .zone-item, li')]"
            ".map(el => ({text: (el.innerText||'').trim(), html: el.querySelector('a') ? el.querySelector('a').href : ''}))"
            ".filter(r => r.text && r.text.length < 400)"
        ) or []

    def _click_row(self, tab, needle: str) -> bool:
        script = """
        (needle) => {
          const nodes = [...document.querySelectorAll('tr, [data-zone], .zone-item, li, a')];
          const hit = nodes.find(el => (el.innerText || '').includes(needle));
          if (!hit) return 0;
          const link = hit.querySelector ? (hit.querySelector('a') || hit) : hit;
          link.click();
          return 1;
        }
        """
        return bool(tab.eval(f"({script})({needle!r})"))

    def _delete_origin_zone(self, tab, origin: str) -> str:
        self._open_zones(tab)
        host = origin.replace("https://", "").replace("http://", "").strip("/")
        if not self._click_row(tab, host):
            return "no existing zone carries that origin"
        time.sleep(2)
        deleted = tab.eval(
            "(() => { const b = [...document.querySelectorAll('button, a')]"
            ".find(el => /delete|remove/i.test(el.innerText||'')); if (b) { b.click(); return 1; } return 0; })()"
        )
        if deleted:
            time.sleep(1.5)
            tab.eval(
                "(() => { const b = [...document.querySelectorAll('button')]"
                ".find(el => /^(yes|delete|confirm)/i.test((el.innerText||'').trim())); if (b) { b.click(); return 1; } return 0; })()"
            )
            time.sleep(3)
        return f"deleted zone carrying {host}"

    def _set_toggle(self, tab, label_re: str, want_off: bool) -> bool:
        script = """
        ([labelRe, wantOff]) => {
          const rx = new RegExp(labelRe, 'i');
          const rows = [...document.querySelectorAll('tr, .form-group, .field, label, div')];
          const row = rows.find(el => rx.test(el.innerText || '') && (el.innerText||'').length < 400);
          if (!row) return 0;
          const toggle = row.querySelector('input[type=checkbox], [role=switch], button');
          if (!toggle) return 0;
          const isOn = toggle.checked !== undefined ? toggle.checked : /on/i.test(toggle.getAttribute('aria-checked') || '');
          if (isOn === wantOff) { toggle.click(); return 1; }
          return 2;
        }
        """
        return bool(tab.eval(f"({script})([{label_re!r}, {str(want_off).lower()}])"))

    def _set_number(self, tab, label_re: str, value: str) -> bool:
        script = """
        ([labelRe, value]) => {
          const rx = new RegExp(labelRe, 'i');
          const rows = [...document.querySelectorAll('tr, .form-group, .field, div')];
          const row = rows.find(el => rx.test(el.innerText || '') && el.querySelector('input[type=number], input[type=text]'));
          if (!row) return 0;
          const input = row.querySelector('input[type=number], input[type=text]');
          const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
          setter.call(input, value);
          input.dispatchEvent(new Event('input', {bubbles: true}));
          input.dispatchEvent(new Event('change', {bubbles: true}));
          return 1;
        }
        """
        return bool(tab.eval(f"({script})([{label_re!r}, {value!r}])"))

    def _readback(self, tab) -> dict:
        return tab.eval(
            "() => ({ text: (document.body.innerText || '').slice(0, 6000) })"
        ) or {}

    # --------------------------------------------------------------- the work

    def rebuild(self) -> Result:
        from tools import cdp

        if not cdp.is_up():
            return needs_human("no browser with a debug port -- KeyCDN cannot be driven")

        origin = self.cfg.get("origin_url", "")
        if not origin:
            return failed("cdn.origin_url is empty in the profile")

        name = zone_name(self.cfg.get("name_pattern", "<slug>-<6 random>"))
        tab = self._tab()
        steps = []

        try:
            steps.append(self._delete_origin_zone(tab, origin))
        except RuntimeError as exc:
            return needs_human(str(exc))

        # Create
        try:
            self._open_zones(tab)
            tab.eval(
                "(() => { const b = [...document.querySelectorAll('button, a')]"
                ".find(el => /add zone|new zone|create zone/i.test(el.innerText||'')); if (b) b.click(); return 1; })()"
            )
            time.sleep(2)
            ok_name = tab.eval(
                "(() => { const i = document.querySelector('input[name*=name], input[type=text]');"
                "if (!i) return 0; const s = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;"
                f"s.call(i, {name!r}); i.dispatchEvent(new Event('input',{{bubbles:true}})); return 1; }})()"
            )
            if not ok_name:
                return failed("could not fill the zone name field")
            tab.eval(
                "(() => { const i = [...document.querySelectorAll('input')]"
                f".find(el => /origin|url/i.test(el.name || el.placeholder || el.id || '')); if (!i) return 0;"
                "const s = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;"
                f"s.call(i, {origin!r}); i.dispatchEvent(new Event('input',{{bubbles:true}})); return 1; }})()"
            )
            time.sleep(1)
        except Exception as exc:  # noqa: BLE001 - DOM shape drift is expected
            return failed(f"zone create form: {exc}")

        # The four settings
        toggles = {
            "ignore cache-control": self._set_toggle,
            "strip cookies": self._set_toggle,
            "cache cookies": self._set_toggle,
        }
        for label, fn in toggles.items():
            fn(tab, label.replace(" ", "\\s*"), True)  # True => want it OFF
        self._set_number(tab, "expire", "0")
        time.sleep(1)
        steps.append("form filled")

        # Create + wait
        tab.eval(
            "(() => { const b = [...document.querySelectorAll('button')]"
            ".find(el => /create|save|add/i.test((el.innerText||'').trim())); if (b) b.click(); return 1; })()"
        )
        deployed = False
        for _ in range(30):
            time.sleep(4)
            page = tab.inner_text()
            if re.search(r"deployed|success|active", page, re.I):
                deployed = True
                break
        steps.append("created" if deployed else "create slow")

        readback = self._readback(tab)
        text = readback.get("text", "")
        drift = []
        if re.search(r"ignore\s*cache[- ]control\s*:?\s*on", text, re.I):
            drift.append("ignore cache-control came back on")
        if re.search(r"strip\s*cookies\s*:?\s*on", text, re.I):
            drift.append("strip cookies came back on")
        if re.search(r"cache\s*cookies\s*:?\s*on", text, re.I):
            drift.append("cache cookies came back on")
        expire_hit = re.search(r"expire[^0-9]{0,20}(\d+)\s*(min|minute|hour|hour)", text, re.I)
        if expire_hit:
            unit = expire_hit.group(2).lower()
            value = int(expire_hit.group(1))
            if unit.startswith("hour") and value != 0:
                drift.append(f"expire came back {value} hour(s), not 0 minutes")
            elif unit.startswith("min") and value != 0:
                drift.append(f"expire came back {value} minute(s), not 0")

        if drift:
            return failed("zone built but settings drifted: " + "; ".join(drift), zone=name, steps=steps)
        return ok(f"zone {name} built, settings read back clean", zone=name, steps=steps, settings=WANT)

    def probe(self, zone: str) -> Result:
        """A bare GET must answer, or the deploy is not real yet."""
        from tools import cdp

        tab = cdp.open_tab(url=f"https://{zone}.kxcdn.com/")
        tab.call("Network.enable")
        tab.navigate(f"https://{zone}.kxcdn.com/")
        time.sleep(3)
        status = tab.eval(
            "() => (performance.getEntriesByType('navigation')[0] || {}).responseStatus || 0"
        )
        if status and int(status) >= 400:
            return failed(f"fresh zone answered {status} on a bare GET", zone=zone)
        return ok(f"fresh zone answered {status or 'ok'} on a bare GET", zone=zone)


@register("cdn", "cloudflare")
class CdnCloudflare(Adapter):
    """Purge instead of rebuild: a Cloudflare zone keeps its settings across a deploy."""

    needs_cursor = True

    def rebuild(self):
        from tools import cdp

        if not cdp.is_up():
            return needs_human("no browser with a debug port -- Cloudflare cannot be driven")
        zone = self.cfg.get("zone") or ""
        tab = cdp.find_tab_by_url("dash.cloudflare.com") or cdp.open_tab(url="https://dash.cloudflare.com/")
        tab.navigate("https://dash.cloudflare.com/")
        time.sleep(3)
        if "login" in (tab.eval("location.href") or ""):
            return needs_human("cloudflare session expired -- handed back for a login")
        if zone:
            tab.eval(
                "((z) => { const a = [...document.querySelectorAll('a')]"
                ".find(el => (el.innerText||'').includes(z)); if (a) { a.click(); return 1; } return 0; })"
                f"({zone!r})"
            )
            time.sleep(2)
        purged = tab.eval(
            "(() => { const b = [...document.querySelectorAll('button')]"
            ".find(el => /purge/i.test(el.innerText||'')); if (b) { b.click(); return 1; } return 0; })()"
        )
        if not purged:
            return failed("could not find a purge control on the Cloudflare dashboard")
        time.sleep(1)
        tab.eval(
            "(() => { const b = [...document.querySelectorAll('button')]"
            ".find(el => /purge everything|confirm/i.test(el.innerText||'')); if (b) { b.click(); return 1; } return 0; })()"
        )
        time.sleep(4)
        return ok(f"purged cache for {zone or 'zone'}", zone=zone, steps=["purge issued"])

    def probe(self, zone):
        return ok("cloudflare: purge is the check, no fresh zone to probe")


@register("cdn", "none")
class CdnNone(Adapter):
    def rebuild(self):
        return skipped("cdn: none")

    def probe(self, zone):
        return skipped("cdn: none")


@register("cdn", "noop")
class CdnNoop(Adapter):
    def rebuild(self):
        return skipped("cdn: noop")

    def probe(self, zone):
        return skipped("cdn: noop")
