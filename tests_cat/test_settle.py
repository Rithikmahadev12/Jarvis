"""Settle detector: a change followed by stillness fires once, noise and steady screens never do."""
import numpy as np

from jarvis_cat.settle import GRID_H, GRID_W, SettleDetector

rng = np.random.default_rng(5)


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t

    def tick(self, seconds=0.1):
        self.t += seconds


def screen(level, seed=0):
    base = np.random.default_rng(seed).uniform(0, 255, (GRID_H, GRID_W))
    return np.clip(base * 0.3 + level, 0, 255).astype(np.float32)


def run(det, clock, grid, seconds, step=0.1):
    fired = 0
    for _ in range(int(round(seconds / step))):
        clock.tick(step)
        fired += det.feed(grid)
    return fired


def make(**kw):
    clock = Clock()
    return SettleDetector(clock=clock, **kw), clock


def test_change_then_one_second_of_stillness_fires_once():
    det, clock = make(cooldown_seconds=0)
    assert run(det, clock, screen(40, seed=1), 3.0) == 1


def test_not_ready_before_one_second_of_stillness():
    det, clock = make(cooldown_seconds=0)
    run(det, clock, screen(40, seed=1), 0.2)          # first frame counts as the change
    assert run(det, clock, screen(40, seed=1), 0.5) == 0


def test_steady_screen_never_fires_again():
    det, clock = make(cooldown_seconds=0)
    grid = screen(40, seed=1)
    assert run(det, clock, grid, 3.0) == 1
    assert run(det, clock, grid, 30.0) == 0


def test_constant_motion_never_settles():
    det, clock = make(cooldown_seconds=0)
    fired = 0
    for i in range(100):
        clock.tick(0.1)
        fired += det.feed(screen(40, seed=i))         # a new picture every frame, like video
    assert fired == 0


def test_tiny_flicker_is_ignored():
    det, clock = make(cooldown_seconds=0)
    grid = screen(40, seed=1)
    run(det, clock, grid, 3.0)
    fired = 0
    for _ in range(50):
        clock.tick(0.1)
        nudged = grid.copy()
        nudged[0, 0] += 255                            # one cell out of 2304, a blinking cursor
        fired += det.feed(nudged)
    assert fired == 0


def test_new_screen_after_stillness_fires_again():
    det, clock = make(cooldown_seconds=0)
    assert run(det, clock, screen(40, seed=1), 3.0) == 1
    assert run(det, clock, screen(40, seed=2), 3.0) == 1


def test_cooldown_holds_the_next_screen_then_releases_it():
    det, clock = make(cooldown_seconds=20.0)
    assert run(det, clock, screen(40, seed=1), 3.0) == 1
    assert run(det, clock, screen(40, seed=2), 5.0) == 0     # changed, settled, but inside cooldown
    assert run(det, clock, screen(40, seed=2), 20.0) == 1    # cooldown over, still the same new screen


def test_returning_to_the_reported_screen_does_not_refire():
    det, clock = make(cooldown_seconds=0)
    first = screen(40, seed=1)
    assert run(det, clock, first, 3.0) == 1
    run(det, clock, screen(40, seed=2), 0.3)                 # flicks away briefly
    assert run(det, clock, first, 3.0) == 0


def test_shape_change_resets_instead_of_crashing():
    det, clock = make(cooldown_seconds=0)
    run(det, clock, screen(40, seed=1), 3.0)
    assert run(det, clock, np.zeros((10, 10), dtype=np.float32), 3.0) in (0, 1)
