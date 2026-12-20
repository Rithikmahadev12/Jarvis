"""Waiting for a deploy, by reading the dashboard rather than trusting the API.

No Render token in the exe, and the dashboard is what the human is already
looking at. The service is located by scraping the list, not by hard-coded IDs,
so a rename does not break the run.

'Live' is the only gate. 'Build failed' aborts *back to the planner* — a failed
build is information about the last patch, not a reason to sit and wait.
"""

from __future__ import annotations

import re
import time

from .base import Adapter, failed, needs_human, ok, register, skipped

LIVE = re.compile(r"your service is live|service is live|is live", re.I)
BUILDING = re.compile(r"build in progress|deploying|build in progress|installing|cloning", re.I)
DEAD = re.compile(r"build failed|deploy failed|failed to build|build cancelled", re.I)


@register("deploy", "render")
class DeployRender(Adapter):
    needs_cursor = True

    def _browser(self):
        from tools import cdp

        return cdp

    def _attach(self):
        cdp = self._browser()
        service = self.cfg.get("service") or ""
        tab = cdp.find_tab_by_url("dashboard.render.com")
        if tab is None:
            tab = cdp.open_tab(url="https://dashboard.render.com/")
            tab.navigate("https://dashboard.render.com/")
        return tab, service

    def wait(self) -> Result:
        cdp = self._browser()
        if not cdp.is_up():
            return needs_human("no browser with a debug port — Render cannot be watched")

        tab, service = self._attach()
        timeout = int(self.cfg.get("timeout_s", 900))
        live_pat = re.compile(self.cfg.get("live_marker", LIVE.pattern), re.I)
        fail_pat = re.compile(self.cfg.get("fail_marker", DEAD.pattern), re.I)

        # Find the service card, then open its log.
        found = tab.eval(
            "(() => { const a = [...document.querySelectorAll('a[href*=\"/\"]')]"
            f".find(el => (el.innerText||'').includes({service!r}));"
            "if (a) { a.click(); return 1; } return 0; })()"
        )
        if not found:
            text = tab.inner_text()
            if service.lower() not in text.lower():
                return needs_human(
                    f"service '{service}' is not on the dashboard page — wrong name, or the session dropped"
                )

        deadline = time.time() + timeout
        seen_building = False
        while time.time() < deadline:
            self.ctx.hold.wait_if_held(reason="deploy wait")
            text = tab.inner_text()
            if fail_pat.search(text):
                return failed("deploy failed", log=text[-4000:])
            if live_pat.search(text) and not build_pending(text):
                return ok("service reported live")
            if BUILDING.search(text):
                seen_building = True
            time.sleep(5)

        return failed(
            f"no Live after {timeout}s (build seen: {seen_building})", log=tab.inner_text()[-4000:]
        )


def build_pending(text: str) -> bool:
    """Live appears in the log history; still-building shows alongside it."""
    return bool(re.search(r"build in progress|deploying now", text, re.I))


@register("deploy", "noop")
class DeployNoop(Adapter):
    def wait(self):
        return skipped("deploy: noop")
