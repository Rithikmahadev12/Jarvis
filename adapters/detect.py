"""Block triage.

Three failure modes that look the same in a screenshot and need opposite fixes:

  dns_refused    the hostname does not resolve — zone or record missing
  policy_block   a filter served its own page — the bundle is being read
  origin_403     the origin refused — server-side, nothing to do with the filter

Treating all three as "harden the bundle" fixes exactly one of them, which is why
this runs before the next plan instead of after it.
"""

from __future__ import annotations

import re

from .base import Adapter, register

CLASSES = ("dns_refused", "policy_block", "origin_403", "boot_failure", "unknown", "clean")

DNS_HINTS = re.compile(
    r"dns_probe|dns probe|server ip address could not be found|nxdomain|"
    r"err_name_not_resolved|no such host|dns address could not be found",
    re.I,
)
BOOT_HINTS = re.compile(
    r"service\s*worker|failed to register|sw.*not.*control|"
    r"wasm|webassembly|chunkloaderror|failed to fetch dynamically imported|"
    r"uncaught|referenceerror|typeerror",
    re.I,
)


@register("detect", "rules")
class DetectRules(Adapter):
    def rules(self):
        cfg = self.cfg or {}
        prof = self.ctx.profile.get("detector") or {}
        blocks = cfg.get("block_patterns") or prof.get("block_patterns") or []
        hosts = cfg.get("hostnames") or prof.get("hostnames") or []
        clean = cfg.get("clean_patterns") or prof.get("clean_patterns") or []
        ignore = cfg.get("ignore") or prof.get("ignore") or []
        return (
            [re.compile(p, re.I) for p in blocks],
            [re.compile(re.escape(h), re.I) for h in hosts if h],
            [re.compile(p, re.I) for p in clean],
            [re.compile(p, re.I) for p in ignore],
        )

    def classify(self, text: str, status: int = 0, url: str = "") -> dict:
        block_rx, host_rx, clean_rx, ignore_rx = self.rules()
        body = text or ""

        for rx in ignore_rx:
            body = rx.sub(" ", body)

        if status in (403, 401) and not any(rx.search(body) for rx in block_rx):
            return {"class": "origin_403", "why": f"origin answered {status} with no block page"}

        if DNS_HINTS.search(body):
            return {"class": "dns_refused", "why": "browser could not resolve the hostname"}

        block_hit = next((rx for rx in block_rx if rx.search(body)), None)
        if block_hit:
            host_hit = next((rx for rx in host_rx if rx.search(url or "") or rx.search(body)), None)
            where = f" on {host_hit.pattern}" if host_hit else ""
            return {
                "class": "policy_block",
                "why": f"matched /{block_hit.pattern}/{where}",
            }

        if status >= 400:
            return {"class": "origin_403", "why": f"origin answered {status}"}

        if BOOT_HINTS.search(body) and len(body) < 4000:
            hit = BOOT_HINTS.search(body)
            return {"class": "boot_failure", "why": f"boot error shown: '{hit.group(0)}'"}

        for rx in clean_rx:
            if rx.search(body):
                return {"class": "clean", "why": f"matched clean rule /{rx.pattern}/"}

        return {"class": "unknown", "why": "no rule matched — needs eyes"}


@register("detect", "noop")
class DetectNoop(Adapter):
    def classify(self, text, status=0, url=""):
        return {"class": "unknown", "why": "detect: noop"}
