"""Clap detector tests on synthetic audio: claps, snaps, speech, keys, knocks."""
import numpy as np
import pytest

pytest.importorskip("scipy")
from scipy.signal import butter, sosfilt

from jarvis_cat.clap import ClapDetector, BLOCK, SAMPLE_RATE as SR, profile_from_samples

DT = BLOCK / SR
rng = np.random.default_rng(11)


def bandpass(x, lo, hi, order=3):
    return sosfilt(butter(order, [lo, hi], btype="band", fs=SR, output="sos"), x)


def room(seconds, level=0.005):
    return rng.normal(0, level, int(seconds * SR))


def clap(amp=0.5, tau=0.011, lo=900, hi=6500):
    n = int(0.12 * SR)
    t = np.arange(n) / SR
    x = bandpass(rng.normal(0, 1, n), lo, hi) * np.exp(-t / tau)
    d = int(0.004 * SR)
    x[d:] += 0.4 * x[:-d]                        # two palms, two transients
    return x / np.max(np.abs(x)) * amp


def snap(amp=0.4, f=2800, tau=0.0035):
    n = int(0.06 * SR)
    t = np.arange(n) / SR
    x = np.sin(2 * np.pi * f * t) * np.exp(-t / tau)
    x += 0.3 * bandpass(rng.normal(0, 1, n), 1500, 6000) * np.exp(-t / 0.002)
    return x / np.max(np.abs(x)) * amp


def noisy_snap(amp=0.4):
    n = int(0.06 * SR)
    t = np.arange(n) / SR
    ping = np.sin(2 * np.pi * 2800 * t) * np.exp(-t / 0.0035)
    pop = bandpass(rng.normal(0, 1, n), 1200, 6500) * np.exp(-t / 0.003)
    x = 0.3 * ping / np.max(np.abs(ping)) + 0.7 * pop / np.max(np.abs(pop))
    return x / np.max(np.abs(x)) * amp


def keyclick(amp=0.2):
    n = int(0.03 * SR)
    t = np.arange(n) / SR
    x = bandpass(rng.normal(0, 1, n), 3000, 7000) * np.exp(-t / 0.0025)
    return x / np.max(np.abs(x)) * amp


def thump(amp=0.4):
    n = int(0.2 * SR)
    t = np.arange(n) / SR
    x = np.sin(2 * np.pi * 110 * t) * np.exp(-t / 0.03)
    return x / np.max(np.abs(x)) * amp


def vowel(f0, dur, amp):
    n = int(dur * SR)
    t = np.arange(n) / SR
    phase = 2 * np.pi * np.cumsum(f0 * (1 + 0.05 * np.sin(2 * np.pi * 3 * t))) / SR
    src = sum(np.sin(k * phase) / k for k in range(1, 40) if k * f0 < 7500)
    out = sum(bandpass(src, fc - bw, fc + bw, 2) for fc, bw in ((700, 90), (1200, 110), (2600, 160)))
    out *= np.minimum(1, np.minimum(t / 0.03, (dur - t) / 0.04))
    return out / np.max(np.abs(out)) * amp


def plosive(amp, dur=0.012):
    n = int(dur * SR)
    t = np.arange(n) / SR
    x = bandpass(rng.normal(0, 1, n), 1800, 5500) * np.exp(-t / 0.004)
    return x / np.max(np.abs(x)) * amp


def fricative(amp, dur=0.15):
    n = int(dur * SR)
    t = np.arange(n) / SR
    x = bandpass(rng.normal(0, 1, n), 4000, 7800) * np.minimum(1, np.minimum(t / 0.02, (dur - t) / 0.03))
    return x / np.max(np.abs(x)) * amp


def speech(f0=130, amp=0.4, words=6, seed=0):
    r = np.random.default_rng(seed)
    out = [room(0.2)]
    for _ in range(words):
        out.append(plosive(amp * r.uniform(0.3, 0.8)))
        out.append(vowel(f0 * r.uniform(0.9, 1.2), r.uniform(0.12, 0.25), amp))
        if r.random() < 0.5:
            out.append(fricative(amp * 0.4))
        out.append(room(r.uniform(0.04, 0.12)))
    out.append(room(0.4))
    return np.concatenate(out)


def real_clap():
    return clap(rng.uniform(0.25, 0.8), rng.uniform(0.008, 0.016), rng.choice([600, 900, 1500]),
                rng.choice([5000, 6500, 7500]))


def run(signal, **kw):
    det, hits = ClapDetector(**kw), []
    for i in range(len(signal) // BLOCK):
        if det.feed(signal[i * BLOCK:(i + 1) * BLOCK].astype("float32"), i * DT):
            hits.append(i * DT)
    return hits


def seq(*parts, noise=0.005):
    out = [room(0.6, noise)]
    for part in parts:
        out.append(part if isinstance(part, np.ndarray) else room(part, noise))
    out.append(room(1.0, noise))
    return np.concatenate(out)


def fired(make, trials=25, **kw):
    return sum(len(run(make(), **kw)) > 0 for _ in range(trials))


# ----- must fire --------------------------------------------------------
def test_double_clap_fires():
    assert fired(lambda: seq(real_clap(), 0.35, real_clap())) >= 24


def test_double_clap_fast_and_slow():
    assert fired(lambda: seq(real_clap(), 0.2, real_clap())) >= 24
    assert fired(lambda: seq(real_clap(), 0.5, real_clap())) >= 24


def test_double_clap_in_noisy_room():
    assert fired(lambda: seq(real_clap(), 0.3, real_clap(), noise=0.02)) >= 23


def test_quiet_claps_need_sensitivity():
    quiet = lambda: seq(clap(0.04), 0.3, clap(0.04), noise=0.002)
    assert fired(quiet, trials=10, sensitivity=1.0) == 0
    assert fired(quiet, trials=10, sensitivity=2.5) >= 8


# ----- must not fire ----------------------------------------------------
def test_single_clap_does_not():
    assert fired(lambda: seq(real_clap(), 1.5)) == 0


def test_far_apart_claps_do_not():
    assert fired(lambda: seq(real_clap(), 1.2, real_clap())) == 0


def test_cooldown_blocks_immediate_retrigger():
    hits = run(seq(real_clap(), 0.3, real_clap(), 0.3, real_clap(), 0.3, real_clap()))
    assert len(hits) == 1


def test_talking_does_not():
    for f0, amp in ((110, 0.5), (130, 0.35), (210, 0.7)):
        for seed in range(8):
            sig = np.concatenate([room(0.6), speech(f0, amp, 8, seed), room(0.5)])
            assert run(sig) == [], (f0, amp, seed)


def learn_profile(make_clap, n=8):
    """Calibrate the way the live tool does: feed isolated claps, collect features."""
    samples = []
    det = ClapDetector()
    det.collector = samples.append
    for _ in range(n):
        sig = seq(make_clap(), 1.0)
        for i in range(len(sig) // BLOCK):
            det.feed(sig[i * BLOCK:(i + 1) * BLOCK].astype("float32"), i * DT)
        det = ClapDetector()
        det.collector = samples.append
    assert len(samples) >= n - 1
    return profile_from_samples(samples)


def test_calibration_learns_a_dull_mic():
    """A mic that only hears claps around 1 kHz must still work once calibrated."""
    dull = lambda: clap(0.6, 0.014, 300, 1800)
    profile = learn_profile(dull)
    assert profile["cen_min"] < 900
    assert fired(lambda: seq(dull(), 0.35, dull()), profile=profile) >= 23


def test_calibrated_profile_rejects_snaps_and_keys():
    profile = learn_profile(real_clap)
    assert fired(lambda: seq(snap(), 0.3, snap()), profile=profile) == 0
    assert fired(lambda: seq(snap(0.8), 0.3, snap(0.8)), profile=profile) == 0
    taps = sum(([keyclick(rng.uniform(0.1, 0.4)), rng.uniform(0.1, 0.3)] for _ in range(8)), [])
    assert fired(lambda: seq(*taps), profile=profile) == 0
    assert fired(lambda: seq(real_clap(), 0.35, real_clap()), profile=profile) >= 23


def test_uncalibrated_defaults_still_hear_a_dull_mic():
    dull = lambda: clap(0.6, 0.014, 300, 1800)
    assert fired(lambda: seq(dull(), 0.35, dull())) >= 23


def test_knocks_and_thumps_do_not():
    assert fired(lambda: seq(thump(), 0.3, thump())) == 0


def test_sustained_chord_does_not():
    chord = lambda: seq(sum(vowel(f, 1.0, 0.15) for f in (220, 277, 330)))
    assert fired(chord) == 0


def test_talking_between_claps_cancels_them():
    def make():
        talk = speech(130, 0.4, 2, int(rng.integers(1_000_000)))[3200:9000]
        return seq(real_clap(), 0.1, talk, 0.1, real_clap())
    assert fired(make) == 0
