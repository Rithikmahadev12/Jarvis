"""The browser test phase.

Generic on purpose: the profile names the URL, the credential, the field and the
signal. This module supplies no knowledge of any particular site.

On a hit it captures the triage bundle -- innerText, screenshot, and the real
status of the top-level request. That bundle is the difference between knowing
and guessing: a block page and a 403 from the origin look identical in a
screenshot and need opposite fixes.
"""

from __future__ import annotations

import os
import time

from .base import Adapter, failed, needs_human, ok, register, skipped


def resolve_credential(cred_cfg: dict, state: dict | None = None) -> tuple[str, str]:
    """Return (secret, source).

    The password belongs to the target site, not to Jarvis, so it lives in the
    profile and can be spoken with the task. A password given now beats the file;
    the env var is the last resort, for anyone who wants it out of the tree.
    """
    if not cred_cfg:
        return "", "none"
    seen = (
        ("task", (state or {}).get("site_password")),
        ("profile", cred_cfg.get("value")),
        ("env", os.environ.get(cred_cfg.get("env") or "SITE_PASSWORD", "")),
    )
    for source, value in seen:
        if value:
            return str(value).strip(), source
    return "", "none"


@register("test", "browser")
class TestBrowser(Adapter):
    needs_cursor = True

    def run(self, cycle: int) -> Result:
        from tools import cdp

        cfg = self.cfg
        url = cfg.get("url") or (self.ctx.profile.get("test") or {}).get("url")
        if not url:
            return failed("test.url is empty")

        if not cdp.is_up():
            return needs_human("no browser with a debug port")

        self.ctx.hold.wait_if_held(reason="browser test")

        tab = cdp.open_tab(url="about:blank", reuse=False)
        try:
            tab.navigate(url)
            time.sleep(float(cfg.get("settle_ms", 2500)) / 1000.0)

            # Credential gate, when the project has one.
            cred = cfg.get("credential") or (self.ctx.profile.get("test") or {}).get("credential") or {}
            secret, cred_source = resolve_credential(cred, self.ctx.state)
            entered = False
            if secret and cred.get("field_selector"):
                if tab.eval(f"!!document.querySelector({cred['field_selector']!r})"):
                    self.ctx.hold.wait_if_held(reason="credential submit")
                    typed = tab.type_into(
                        cred["field_selector"], secret, cred.get("submit_selector")
                    )
                    entered = bool(typed)
                    self.ctx.redact(secret)
                    time.sleep(float(cfg.get("settle_ms", 2500)) / 1000.0)

            wait_sel = cfg.get("wait_selector")
            waited = 0.0
            while wait_sel and waited < 20.0:
                if tab.eval(f"!!document.querySelector({wait_sel!r})"):
                    break
                time.sleep(0.5)
                waited += 0.5

            text = tab.inner_text()
            status = self._top_status(tab)
            bundle = self._bundle(cycle, tab, url, text, status, entered)
            bundle["credential_source"] = cred_source

            verdict = self.ctx.detector.classify(text=text, status=status, url=tab.eval("location.href") or url)
            bundle["class"] = verdict["class"]
            bundle["why"] = verdict["why"]
            self.ctx.write_artifact(cycle, "triage.json", bundle)

            if verdict["class"] == "clean":
                return ok("page loaded, nothing matched a block rule", **{"class": "clean"})
            return Result_blocked(verdict, bundle)
        finally:
            try:
                tab.close()
            except Exception:  # noqa: BLE001
                pass

    def _top_status(self, tab) -> int:
        try:
            value = tab.eval(
                "() => { const n = performance.getEntriesByType('navigation')[0];"
                " return n ? (n.responseStatus || 0) : 0; }"
            )
            if value:
                return int(value)
        except Exception:  # noqa: BLE001
            pass
        # Fall back to the network events the tab has been recording.
        for ev in reversed(tab.events):
            if ev.get("method") == "Network.responseReceived":
                resp = ev.get("params", {}).get("response", {})
                if resp.get("type") == "Document" or ev.get("params", {}).get("type") == "Document":
                    return int(resp.get("status", 0))
        return 0

    def _bundle(self, cycle, tab, url, text, status, entered) -> dict:
        shot = self.ctx.artifact_path(cycle, "blocked.png")
        got_shot = tab.screenshot(shot)
        return {
            "cycle": cycle,
            "url": url,
            "final_url": tab.eval("location.href") or url,
            "title": tab.eval("document.title") or "",
            "status": status,
            "credential_entered": entered,
            "shot": str(shot) if got_shot else None,
            "text": text[:8000],
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }


def Result_blocked(verdict, bundle):
    from .base import Result, Status

    return Result(
        Status.BLOCKED,
        f"blocked: {verdict['class']} -- {verdict['why']}",
        {"class": verdict["class"], "why": verdict["why"], "bundle": bundle},
    )


@register("test", "noop")
class TestNoop(Adapter):
    def run(self, cycle):
        return skipped("test: noop")
