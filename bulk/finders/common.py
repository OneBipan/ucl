"""Shared pieces for finders-v2: the Candidate record, per-second series helpers, peak picking, audio loading.

Every finder is `run(ctx, cfg) -> FinderOut` where FinderOut = {"candidates": [Candidate...], "series": {name: [0..1 per
second]}, "info": {...}, "events": [...]} and a Candidate is a dict:
  {finder, kind, peak_s, start_s, end_s, score (0..1), signals {name: value}, why, evidence {...}}
start/end here are the finder's own evidence span (the laugh, the chat burst, the scenic run); the combiner decides the
final clip edges (setup -> event -> reaction, card length rules). Times are seconds from item start."""
import math, os, wave

import numpy as np


def cand(finder, kind, peak, score, a=None, b=None, why="", **sig):
    return {"finder": finder, "kind": kind, "peak_s": round(float(peak), 2), "start_s": round(float(peak if a is None else a), 2),
            "end_s": round(float(peak if b is None else b), 2), "score": round(float(max(0.0, min(1.0, score))), 3),
            "signals": {k: (round(float(v), 3) if isinstance(v, (int, float, np.floating)) else v) for k, v in sig.items()}, "why": why}


def robust_z(x):
    x = np.asarray(x, float)
    if not len(x): return x
    med = np.median(x); mad = np.median(np.abs(x - med)) * 1.4826
    if mad < 1e-9: mad = max(1e-9, np.std(x))
    return (x - med) / mad


def rolling_baseline(x, win):
    """Rolling median over +-win/2 samples (local baseline so a busy hour does not hide a quiet hour's spike)."""
    x = np.asarray(x, float); n = len(x); h = max(1, int(win) // 2)
    if n == 0: return x
    step = max(1, h // 8)
    idx = np.arange(0, n, step); med = np.array([np.median(x[max(0, i - h):i + h + 1]) for i in idx])
    return np.interp(np.arange(n), idx, med)


def smooth(x, r):
    x = np.asarray(x, float)
    if r <= 0 or len(x) == 0: return x
    k = np.ones(2 * r + 1) / (2 * r + 1)
    return np.convolve(np.pad(x, r, mode="edge"), k, mode="valid")


def peaks(x, thr, gap):
    """Local maxima >= thr, at least `gap` samples apart (stronger first). -> sorted indices."""
    x = np.asarray(x, float); n = len(x)
    loc = [i for i in range(n) if x[i] >= thr and (i == 0 or x[i] >= x[i - 1]) and (i == n - 1 or x[i] > x[i + 1])]
    out = []
    for i in sorted(loc, key=lambda i: -x[i]):
        if all(abs(i - j) >= gap for j in out): out.append(i)
    return sorted(out)


def runs(mask, min_len=1, max_gap=0):
    """Boolean per-second mask -> [(a, b)] runs (b exclusive); gaps of <= max_gap False samples are bridged; runs shorter
    than min_len are dropped."""
    out = []
    for i, m in enumerate(mask):
        if not m: continue
        if out and i - out[-1][1] <= max_gap: out[-1][1] = i + 1
        else: out.append([i, i + 1])
    return [(a, b) for a, b in out if b - a >= min_len]


def extent(x, i, frac=0.5, floor=0.0):
    """Around index i, how far x stays >= max(floor, frac * x[i]) -> (a, b) inclusive-exclusive."""
    x = np.asarray(x, float); lim = max(floor, frac * x[i]); a = b = i
    while a > 0 and x[a - 1] >= lim: a -= 1
    while b < len(x) - 1 and x[b + 1] >= lim: b += 1
    return a, b + 1


def read_wav(path, a=None, b=None):
    """16-bit mono WAV -> (float32 samples, sr); optional [a, b] seconds."""
    with wave.open(path, "rb") as w:
        sr = w.getframerate(); n = w.getnframes()
        s0 = int((a or 0) * sr); s1 = n if b is None else min(n, int(b * sr))
        w.setpos(max(0, min(n, s0))); raw = w.readframes(max(0, s1 - s0))
    x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    if w.getnchannels() > 1: x = x.reshape(-1, w.getnchannels()).mean(1)
    return x, sr


def loudness_db(x, sr, hop=1.0):
    """Per-hop RMS dBFS."""
    h = int(sr * hop); n = len(x) // h
    if n == 0: return np.zeros(0)
    r = np.sqrt((x[:n * h].reshape(n, h) ** 2).mean(1)) + 1e-7
    return 20 * np.log10(r)


def norm01(x, lo=None, hi=None):
    x = np.asarray(x, float)
    if not len(x): return x
    lo = np.min(x) if lo is None else lo; hi = np.max(x) if hi is None else hi
    return np.clip((x - lo) / max(1e-9, hi - lo), 0, 1)
