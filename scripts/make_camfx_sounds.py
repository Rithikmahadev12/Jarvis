"""Synthesise the effect sounds so nothing has to be downloaded: suit, stones, dust, snap.

Run once from the repo root: python scripts/make_camfx_sounds.py
"""

from __future__ import annotations

import math
import os
import wave

import numpy as np

RATE = 44100
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "effects", "endgame_snap", "sfx")


def save(name: str, data: np.ndarray) -> None:
    os.makedirs(OUT, exist_ok=True)
    data = np.clip(data, -1, 1)
    pcm = (data * 32767).astype(np.int16)
    with wave.open(os.path.join(OUT, name), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(pcm.tobytes())
    print(f"{name}: {len(data) / RATE:.2f}s")


def env(n: int, attack: float, decay: float) -> np.ndarray:
    a = int(RATE * attack)
    e = np.ones(n)
    e[:a] = np.linspace(0, 1, a)
    e[a:] = np.exp(-np.arange(n - a) / (RATE * decay))
    return e


def noise(n: int) -> np.ndarray:
    return np.random.default_rng(3).normal(0, 1, n)


def lowpass(x: np.ndarray, k: float) -> np.ndarray:
    out = np.zeros_like(x)
    acc = 0.0
    for i, v in enumerate(x):
        acc += (v - acc) * k
        out[i] = acc
    return out


def main() -> None:
    n = int(RATE * 0.9)
    t = np.arange(n) / RATE
    # suit: servos and clamps, downward chirps over filtered noise
    suit = lowpass(noise(n), 0.06) * 0.5
    for f0, at in ((880, 0.05), (620, 0.22), (410, 0.42)):
        i = int(RATE * at)
        seg = int(RATE * 0.16)
        tt = np.arange(seg) / RATE
        suit[i:i + seg] += 0.32 * np.sin(2 * math.pi * (f0 * tt - 300 * tt ** 2)) * env(seg, 0.004, 0.05)
    save("suit.wav", suit * env(n, 0.01, 0.5))

    n = int(RATE * 0.5)
    stones = np.zeros(n)
    for k, f in enumerate((523.25, 659.25, 783.99, 1046.5, 1318.5, 1568.0)):
        i = int(RATE * 0.055 * k)
        seg = min(n - i, int(RATE * 0.3))
        tt = np.arange(seg) / RATE
        stones[i:i + seg] += 0.22 * np.sin(2 * math.pi * f * tt) * env(seg, 0.003, 0.09)
    save("stones.wav", stones)

    n = int(RATE * 1.8)
    dust = lowpass(noise(n), 0.03) * 0.6 + 0.25 * lowpass(noise(n), 0.005)
    dust *= env(n, 0.15, 0.9)
    save("dust.wav", dust)

    n = int(RATE * 0.18)
    snap = np.zeros(n)
    snap[: int(RATE * 0.006)] = noise(int(RATE * 0.006)) * 0.9
    snap += lowpass(noise(n), 0.5) * 0.35 * env(n, 0.001, 0.03)
    save("snap.wav", snap)


if __name__ == "__main__":
    main()
