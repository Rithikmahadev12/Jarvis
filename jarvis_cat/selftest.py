"""selftest.py - the plan's checks, runnable offline. Exit 0 only if all pass.

Covers the checks that can be proved without a screen: evidence gate, drift
re-locate, revision scope, typing interrupt, OCR-only inventory, offline
verification, numbering. Esc, dry_run and mark-before-approval ordering live in
pilot.py / sketch.py and are asserted by `integrate.py --check` instead.
"""

from __future__ import annotations

import sys
import time

from PIL import Image, ImageDraw

import actions
import frames
import targets
import verify

FAILS: list = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"[{'pass' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


def make_frame(shift: int = 0):
    image = Image.new("RGB", (500, 200), (20, 20, 20))
    draw = ImageDraw.Draw(image)
    draw.rectangle((20 + shift, 40 + shift, 140 + shift, 70 + shift), outline=(200, 200, 200))
    draw.text((26 + shift, 50 + shift), "Redeploy", fill=(255, 255, 255))
    return image


def blocks(shift: int = 0) -> list:
    return [
        {"role": "button", "name": "Redeploy", "bbox": (20 + shift, 40 + shift, 140 + shift, 70 + shift),
         "source": "uia"},
        {"role": "link", "name": "Logs", "bbox": (20 + shift, 100 + shift, 80 + shift, 120 + shift),
         "source": "uia"},
    ]


def test_gate() -> None:
    source = frames.FrameSource(frames.SimBackend(lambda _n: make_frame()), fps=25).start()
    try:
        time.sleep(0.12)
        old = source.latest()
        stamp = source.gate.mark_input()
        check("frame captured before input is rejected", not source.gate.eligible(old),
              source.gate.stale_reason(old))
        fresh = source.wait_eligible(1.0)
        check("frame captured after input is accepted",
              fresh is not None and fresh.ts_end > stamp)
        check("gate reports nothing stale for a fresh frame",
              source.gate.stale_reason(fresh) == "")
    finally:
        source.stop()


def test_drift() -> None:
    before = targets.build(blocks(0)).resolve(1)
    small = targets.build(blocks(10))
    far = targets.build(blocks(60))
    ok_small = verify.check(before, make_frame(), small, use_model=False)
    ok_far = verify.check(before, make_frame(), far, use_model=False)
    check("10 px move stays under the drift gate", ok_small.action != verify.RELOCATE
          and ok_small.drift <= verify.DRIFT_PX, f"{ok_small.action} at {ok_small.drift:.0f}px")
    check("60 px move forces re-locate", ok_far.action == verify.RELOCATE, ok_far.reason)
    check("drift measured above threshold", ok_far.drift > verify.DRIFT_PX, f"{ok_far.drift:.0f}px")
    vanished = verify.check(before, make_frame(), targets.build([]), use_model=False)
    check("vanished target re-locates instead of clicking", vanished.action == verify.RELOCATE,
          vanished.reason)


def test_revise() -> None:
    led = actions.Ledger()
    one = led.begin("click", "id1", "Logs")
    led.approve(one); led.fire(one); led.done(one)
    two = led.begin("type", "id2", "Search", text="hello world")
    led.approve(two); led.fire(two)
    for _ in range(4):
        led.delta(two)
    led.interrupt_typing(two)
    check("typing stopped, sent prefix kept", two.sent == 4, f"sent={two.sent}")
    check("only the remainder is dropped", two.typed_rest == "o world", repr(two.typed_rest))

    three = led.begin("click", "id3", "Purge")
    led.approve(three)
    out = led.revise(three, "click the education zone instead")
    check("revision cancels the pending step", out["cancelled"].state == actions.CANCEL)
    check("revision keeps completed history", len(out["kept"]) == 2, str(len(out["kept"])))
    check("revision opens a replacement", out["replacement"].state == actions.PROPOSE)


def test_ocr_only() -> None:
    # empty UIA tree (what a Chromium tab looks like) must still yield targets
    original = targets.uia_blocks
    targets.uia_blocks = lambda *a, **k: []
    original_ocr = targets.ocr_blocks
    targets.ocr_blocks = lambda *a, **k: [
        {"role": "text", "name": "Redeploy", "bbox": (30, 40, 150, 70), "source": "ocr", "conf": 90},
        {"role": "text", "name": "Logs", "bbox": (30, 100, 90, 120), "source": "ocr", "conf": 88},
    ]
    try:
        inventory = targets.gather(frames.Frame(1, 0.0, 0.0, make_frame(), 500, 200))
        check("empty UIA still gives a usable inventory", len(inventory) == 2,
              f"{len(inventory)} targets")
        check("fallback is flagged", inventory.note == "uia empty - ocr only", inventory.note)
        check("resolver picks by number", inventory.resolve("2").name == "Logs")
    finally:
        targets.uia_blocks = original
        targets.ocr_blocks = original_ocr


def test_numbering() -> None:
    inventory = targets.build(blocks(0) + [
        {"role": "text", "name": "x", "bbox": (5, 5, 25, 25), "source": "ocr", "conf": 70},
        {"role": "text", "name": "dup", "bbox": (24, 42, 138, 68), "source": "ocr", "conf": 95},
    ])
    numbers = [t.number for t in inventory]
    check("numbers are 1..n in order", numbers == list(range(1, len(numbers) + 1)), str(numbers))
    check("ocr duplicate of a uia control dropped",
          sum(1 for t in inventory if t.name.lower() == "redeploy") == 1)
    check("out of range pick resolves to None", inventory.resolve("99") is None)
    check("cap honoured", len(targets.build([{"role": "text", "name": f"n{i}",
          "bbox": (i % 40 * 20, i // 40 * 20, i % 40 * 20 + 18, i // 40 * 20 + 18),
          "source": "ocr", "conf": 90} for i in range(80)])) == targets.MAX_TARGETS)


def test_offline() -> None:
    saved_url = verify.OLLAMA_URL
    verify.OLLAMA_URL = "http://127.0.0.1:9"     # nothing there
    try:
        target = targets.build(blocks(0)).resolve(1)
        verdict = verify.check(target, make_frame(), targets.build(blocks(0)), "click", use_model=True)
        check("unreachable verifier still returns a verdict", verdict.action in
              (verify.PASS, verify.RELOCATE, verify.BLOCK), verdict.reason)
        check("offline verdict falls back to heuristic", verdict.source == "heuristic",
              verdict.source)
        risky = verify.heuristic("click", "Delete project")
        check("risky step needs an explicit yes", risky.action == verify.BLOCK, risky.reason)
    finally:
        verify.OLLAMA_URL = saved_url


def main() -> int:
    for test in (test_gate, test_drift, test_revise, test_ocr_only, test_numbering, test_offline):
        test()
    print()
    if FAILS:
        print(f"{len(FAILS)} failed: {', '.join(FAILS)}")
        return 1
    print("all checks pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
