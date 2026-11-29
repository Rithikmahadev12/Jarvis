import numpy as np
from jarvis_cat.clap import ClapDetector, BLOCK, SAMPLE_RATE

DT = BLOCK / SAMPLE_RATE
rng = np.random.default_rng(7)


def room(seconds, level=0.005):
    return rng.normal(0, level, int(seconds * SAMPLE_RATE))


def clap(amp=0.6):
    n = int(0.05 * SAMPLE_RATE)
    t = np.arange(n) / SAMPLE_RATE
    return rng.normal(0, 1, n) * amp * np.exp(-t / 0.008)


def run(signal, **kw):
    det, hits = ClapDetector(**kw), []
    for i in range(len(signal) // BLOCK):
        if det.feed(signal[i * BLOCK:(i + 1) * BLOCK].astype("float32"), i * DT):
            hits.append(i * DT)
    return hits


def build(parts):
    out = [room(0.6)]
    for kind, gap in parts:
        out.append(kind)
        out.append(room(gap))
    return np.concatenate(out)


def test_double_clap_fires():
    assert len(run(build([(clap(), 0.3), (clap(), 1.0)]))) == 1


def test_single_clap_does_not():
    assert run(build([(clap(), 1.5)])) == []


def test_far_apart_claps_do_not():
    assert run(build([(clap(), 1.2), (clap(), 1.0)])) == []


def test_sustained_tone_does_not():
    t = np.arange(int(0.8 * SAMPLE_RATE)) / SAMPLE_RATE
    voice = 0.3 * np.sin(2 * np.pi * 200 * t) * (1 + 0.3 * np.sin(2 * np.pi * 4 * t))
    assert run(np.concatenate([room(0.6), voice, room(0.3), voice, room(1)])) == []


def test_quiet_taps_ignored_but_sensitivity_helps():
    quiet = lambda: clap(0.02)
    sig = build([(quiet(), 0.3), (quiet(), 1.0)])
    assert run(sig, sensitivity=1.0) == []
    assert len(run(sig, sensitivity=2.5)) == 1


def test_cooldown_blocks_immediate_retrigger():
    sig = build([(clap(), 0.3), (clap(), 0.3), (clap(), 0.3), (clap(), 1.0)])
    assert len(run(sig)) == 1
