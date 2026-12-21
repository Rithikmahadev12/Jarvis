"""Waiting for a deploy, by reading the dashboard rather than trusting an API.

One driver per host, selected by the profile that `infer.py` generated -- the
engine itself names no host. Each driver knows only three things: where its
dashboard is, what "live" reads like there, and what a dead build reads like.

'Live' is the only gate. A failed build aborts *back to the planner*: it is
information about the last patch, not a reason to sit and wait.
"""

from __future__ import annotations

import re
import time

from .base import Adapter, failed, needs_human, ok, register, skipped

GENERIC_LIVE = r"your service is live|is live|deployment ready|deployed successfully|build succeeded"
GENERIC_DEAD = r"build failed|deploy failed|failed to build|build cancelled|deployment failed"
BUILDING = re.compile(r"build in progress|deploying|installing|cloning|queued|uploading", re.I)


class DeployDashboard(Adapter):
    """Shared driver: find the thing, follow its log, gate on live."""

    needs_cursor = True
    dashboard = ""

    def _attach(self):
        from tools import cdp

        service = self.cfg.get("service") or self.cfg.get("project") or ""
        tab = cdp.find_tab_by_url(self.dashboard)
        if tab is None:
            tab = cdp.open_tab(url=f"https://{self.dashboard}/")
            tab.navigate(f"https://{self.dashboard}/")
        return cdp, tab, service

    def wait(self) -> Result:
        if not self.dashboard:
            return skipped(f"deploy: {self.cfg.get('kind')} needs no dashboard")
        cdp, tab, service = self._attach()
        if not cdp.is_up():
            return needs_human(f"no browser with a debug port -- {self.dashboard} cannot be watched")

        timeout = int(self.cfg.get("timeout_s", 900))
        live_pat = re.compile(self.cfg.get("live_marker") or GENERIC_LIVE, re.I)
        fail_pat = re.compile(self.cfg.get("fail_marker") or GENERIC_DEAD, re.I)

        if service:
            found = tab.eval(
                "((name) => { const a = [...document.querySelectorAll('a[href]')]"
                ".find(el => (el.innerText||'').includes(name)); if (a) { a.click(); return 1; } return 0; })"
                f"({service!r})"
            )
            if not found and service.lower() not in tab.inner_text().lower():
                return needs_human(
                    f"'{service}' is not on {self.dashboard} -- wrong name, or the session dropped"
                )

        deadline = time.time() + timeout
        seen_building = False
        while time.time() < deadline:
            self.ctx.hold.wait_if_held(reason="deploy wait")
            text = tab.inner_text()
            if fail_pat.search(text):
                return failed("deploy failed", log=text[-4000:])
            if live_pat.search(text) and not pending(text):
                return ok(f"{self.dashboard} reported live")
            if BUILDING.search(text):
                seen_building = True
            time.sleep(5)
        return failed(
            f"no live marker after {timeout}s (build seen: {seen_building})",
            log=tab.inner_text()[-4000:],
        )


def pending(text: str) -> bool:
    """'Live' survives in the log history; a still-running build shows alongside it."""
    return bool(re.search(r"build in progress|deploying now|queued", text, re.I))


@register("deploy", "render")
class DeployRender(DeployDashboard):
    dashboard = "dashboard.render.com"
    needs_cursor = True


@register("deploy", "vercel")
class DeployVercel(DeployDashboard):
    dashboard = "vercel.com/dashboard"
    needs_cursor = True


@register("deploy", "netlify")
class DeployNetlify(DeployDashboard):
    dashboard = "app.netlify.com"
    needs_cursor = True


@register("deploy", "fly")
class DeployFly(DeployDashboard):
    dashboard = "fly.io/apps"
    needs_cursor = True


@register("deploy", "docker")
class DeployDocker(Adapter):
    """Local image: the build step already produced it, nothing to wait on."""

    needs_cursor = False

    def wait(self):
        return skipped("deploy: docker -- image built locally, nothing to wait on")


@register("deploy", "static")
class DeployStatic(Adapter):
    needs_cursor = False

    def wait(self):
        return skipped("deploy: static -- no build host to wait on")


@register("deploy", "none")
class DeployNone(Adapter):
    def wait(self):
        return skipped("deploy: none")


# Back-compat alias: earlier generated profiles may still say "noop".
@register("deploy", "noop")
class DeployNoop(Adapter):
    def wait(self):
        return skipped("deploy: none")
