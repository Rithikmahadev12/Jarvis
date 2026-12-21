"""Block triage.

Three failure modes that look identical in a screenshot and need opposite fixes:

  dns_refused    the hostname does not resolve -- zone or record missing
  policy_block   a filter served its own page -- the bundle is being read
  origin_403     the origin refused -- server-side, nothing to do with the filter

Treating all three as "harden the bundle" fixes exactly one of them, which is why
this runs before the next plan instead of after it.

Nothing here names a site or a product. The generic needles fire anywhere; the
packs below are data, one line each, matched against the page text and the run's
own URL. A filter nobody has written a pack for still trips the generic set.
"""

from __future__ import annotations

import re

from .base import Adapter, register

CLASSES = ("dns_refused", "policy_block", "origin_403", "boot_failure", "unknown", "clean")

GENERIC_BLOCKS = (
    r"\bblocked\b",
    r"access denied",
    r"not allowed",
    r"\brestricted\b",
    r"\bcategoris?[ae]d\b",
    r"content filter",
    r"bypass (?:the )?filter",
)
GENERIC_CLEAN = (r"^\s*(?:ok|ready|loaded)\s*$", r"welcome")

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

# label -> (extra page needles, host substrings that also mean this filter).
# Data only. Add a line to teach the detector a new filter everywhere at once.
PACKS = {
    "generic": ((), ()),
    "cloudflare-challenge": ((r"checking your browser", r"cf-browser-verification", r"ray id"), ("cloudflare",)),
    "lightspeed": ((r"lightspeed systems", r"lightspeed filter", r"lightspeed rockett", r"lightspeed classroom"), ("lightspeed", "lsaccess")),
    "securly": ((r"securly", r"ssl-filter"), ("securly",)),
    "goguardian": ((r"goguardian", r"go guardian"), ("goguardian",)),
}


def pack_names(packs) -> list[str]:
    if not packs:
        return ["generic"]
    names = [packs] if isinstance(packs, str) else list(packs)
    return [n for n in names if n in PACKS] or ["generic"]


@register("detect", "rules")
class DetectRules(Adapter):
    def rules(self):
        cfg = self.cfg or {}
        prof = self.ctx.profile.get("detector") or {}

        needles = list(GENERIC_BLOCKS)
        hosts = []
        for name in pack_names(cfg.get("packs") or prof.get("packs")):
            needles += [p for p in PACKS[name][0] if p not in needles]
            hosts += [h for h in PACKS[name][1] if h not in hosts]

        # Whatever the caller named beats the packs; the run's own host is always
        # worth matching against, so a block page that mentions it trips the rule.
        needles = list(dict.fromkeys(list(cfg.get("block_patterns") or prof.get("block_patterns") or []) + needles))
        hosts = list(dict.fromkeys(list(cfg.get("hostnames") or prof.get("hostnames") or []) + hosts))
        clean = cfg.get("clean_patterns") or prof.get("clean_patterns") or list(GENERIC_CLEAN)
        ignore = cfg.get("ignore") or prof.get("ignore") or []
        return (
            [re.compile(p, re.I) for p in needles],
            [re.compile(re.escape(h), re.I) for h in hosts if h],
            [re.compile(p, re.I) for p in clean],
            [re.compile(p, re.I) for p in ignore],
        )

    def classify(self, text: str, status: int = 0, url: str = "") -> dict:
        block_rx, host_rx, clean_rx, ignore_rx = self.rules()
        body = text or ""

        for rx in ignore_rx:
            body = rx.sub(" ", body)

        # Status beats prose: a 403 with no block wording is the origin's own answer.
        if status in (401, 403, 451) and not any(rx.search(body) for rx in block_rx):
            return {"class": "origin_403", "why": f"host answered {status} with no block wording"}

        if DNS_HINTS.search(body):
            return {"class": "dns_refused", "why": "browser could not resolve the hostname"}

        block_hit = next((rx for rx in block_rx if rx.search(body)), None)
        if block_hit:
            host_hit = next((rx for rx in host_rx if rx.search(url or "") or rx.search(body)), None)
            where = f" on {host_hit.pattern}" if host_hit else ""
            return {"class": "policy_block", "why": f"matched /{block_hit.pattern}/{where}"}

        if status >= 400:
            return {"class": "origin_403", "why": f"host answered {status}"}

        if BOOT_HINTS.search(body) and len(body) < 4000:
            hit = BOOT_HINTS.search(body)
            return {"class": "boot_failure", "why": f"boot error shown: '{hit.group(0)}'"}

        for rx in clean_rx:
            if rx.search(body):
                return {"class": "clean", "why": f"matched clean rule /{rx.pattern}/"}

        if status == 200 and len(body.strip()) > 40:
            return {"class": "clean", "why": "page served with no block wording"}

        return {"class": "unknown", "why": "no rule matched -- needs eyes"}


@register("detect", "none")
class DetectNone(Adapter):
    def classify(self, text, status=0, url=""):
        return {"class": "unknown", "why": "detect: none"}


@register("detect", "noop")
class DetectNoop(Adapter):
    def classify(self, text, status=0, url=""):
        return {"class": "unknown", "why": "detect: noop"}
