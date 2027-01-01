"""beats helper (numpy only): tempo, beat grid, downbeats and the 'drop' of a song, for music edits (cut on the beat,
pick the snippet offset). Method: log-mel-ish spectral-flux onset envelope -> tempo by autocorrelation (60-180 BPM,
log-Gaussian prior at 120) -> beats by dynamic programming (Ellis 2007, the method librosa.beat uses) -> downbeat phase =
the beat-in-bar with the most onset energy -> drop = the largest rise of 4-bar RMS energy.
Not a finder over the source; the combiner uses it to snap scenic spans to whole bars. librosa (ISC) / beat_this (MIT)
are drop-in upgrades when accuracy matters (madmom models are CC-BY-NC: avoid).
Since round 3: beat_this small0 (https://github.com/CPJKU/beat_this, MIT code and weights, 8 MB checkpoint pinned by
sha256 in ci/finder_models.sh --beats) is used when torch is installed; it fixed our halved tempo on a 177 BPM waltz and
our downbeats (F 0.0 on synthetic tracks). This numpy tracker stays as the no-torch fallback."""
import os

import numpy as np

from .common import read_wav

SR_HOP = 512


def onset_env(x, sr, n_fft=2048, hop=SR_HOP):
    if len(x) < n_fft: return np.zeros(1), sr / hop
    win = np.hanning(n_fft).astype(np.float32); n = 1 + (len(x) - n_fft) // hop
    frames = np.lib.stride_tricks.as_strided(x, (n, n_fft), (x.strides[0] * hop, x.strides[0]))
    mag = np.abs(np.fft.rfft(frames * win, axis=1)).astype(np.float32)
    nb = mag.shape[1]; edges = np.unique(np.geomspace(2, nb - 1, 48).astype(int))      # ~log bands
    bands = np.stack([mag[:, a:b].sum(1) for a, b in zip(edges[:-1], edges[1:])], 1)
    lb = np.log1p(10 * bands)
    flux = np.maximum(0, np.diff(lb, axis=0)).sum(1)
    flux = np.r_[0, flux]; flux -= np.convolve(flux, np.ones(16) / 16, "same"); flux = np.maximum(flux, 0)
    return flux / (flux.max() + 1e-9), sr / hop


def tempo(env, fr, lo=60, hi=180):
    ac = np.correlate(env, env, "full")[len(env) - 1:]
    lags = np.arange(len(ac)); bpm = 60 * fr / np.maximum(lags, 1)
    ok = (bpm >= lo) & (bpm <= hi)
    prior = np.exp(-0.5 * (np.log2(np.maximum(bpm, 1) / 120) / 0.9) ** 2)
    w = ac * prior * ok
    k = int(np.argmax(w)); return float(60 * fr / k) if k else 120.0


def track(env, fr, bpm, tight=100.0):
    period = 60 * fr / bpm; n = len(env); score = env.copy(); back = -np.ones(n, int)
    lo, hi = int(round(-2 * period)), int(round(-period / 2))
    lags = np.arange(lo, hi + 1); pen = -tight * np.log(-lags / period) ** 2
    for i in range(n):
        j = i + lags; m = j >= 0
        if not m.any(): continue
        cand = score[j[m]] + pen[m]; k = int(np.argmax(cand))
        if cand[k] > 0: score[i] = env[i] + cand[k]; back[i] = j[m][k]
    i = int(np.argmax(score[max(0, n - int(period) - 1):]) + max(0, n - int(period) - 1)); beats = []
    while i >= 0: beats.append(i); i = back[i]
    return np.array(beats[::-1]) / fr


def _beat_this(x, sr):
    """beat_this small0 (CPJKU, MIT code + weights) on CPU -> (beats s, downbeats s). Needs torch + beat_this and the
    checkpoint file pinned by ci/finder_models.sh (UCL_BEAT_THIS_CKPT); raises when any is missing."""
    ck = os.environ.get("UCL_BEAT_THIS_CKPT")
    if not ck or not os.path.exists(ck): raise FileNotFoundError("UCL_BEAT_THIS_CKPT not set / missing (run ci/finder_models.sh --beats)")
    global _BT
    if _BT is None:
        from beat_this.inference import Audio2Beats          # imports torch
        _BT = Audio2Beats(checkpoint_path=ck, device="cpu", dbn=False)
    b, d = _BT(np.asarray(x, np.float32), sr)
    return np.asarray(b, float), np.asarray(d, float)


_BT = None


def _drop(x, sr, down, bar_s):
    hop = int(sr * 0.5); n = len(x) // hop
    rms = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(1)) if n else np.zeros(1)
    w = max(1, int(round(4 * bar_s / 0.5)))
    if n > 2 * w:
        cs = np.r_[0, np.cumsum(rms)]; before = (cs[w:n - w + 1] - cs[:n - 2 * w + 1]) / w; after = (cs[2 * w:] - cs[w:n - w + 1]) / w
        k = int(np.argmax(after - before)); drop_t = (k + w) * 0.5
        return float(down[np.argmin(np.abs(down - drop_t))]) if len(down) else drop_t
    return 0.0


def from_grid(bt, down, x, sr=22050, off=0.0):
    """A beat + downbeat grid (seconds) -> the analyse() result (tempo from the median beat gap, bar from downbeats)."""
    bt = np.asarray(bt, float); down = np.asarray(down, float)
    bpm = 60.0 / float(np.median(np.diff(bt))) if len(bt) >= 2 else 120.0
    per_bar = float(np.median(np.diff(down))) if len(down) >= 2 else 4 * 60 / bpm
    bar_s = per_bar if 0.5 * (4 * 60 / bpm) <= per_bar <= 2 * (4 * 60 / bpm) else 4 * 60 / bpm
    drop = _drop(x, sr, down, bar_s) if x is not None else (float(down[0]) if len(down) else 0.0)
    dur = len(x) / sr if x is not None else (float(bt[-1]) if len(bt) else 0.0)
    return {"tempo_bpm": round(bpm, 2), "beats": (bt + off).round(3).tolist(), "downbeats": (down + off).round(3).tolist(), "bar_s": round(bar_s, 3),
            "drop_s": round(drop + off, 3), "duration_s": round(dur, 2)}


def analyse(path, a=None, b=None):
    """Backend by UCL_BEATS: 'auto' (default: beat_this small0 when torch, beat_this and the pinned checkpoint are there,
    else numpy), 'beat_this' (same, numpy fallback with a note), 'numpy'. Result carries backend (+ backend_note)."""
    x, sr = read_wav(path, a, b); off = a or 0.0
    mode = os.environ.get("UCL_BEATS", "auto"); note = None
    if mode != "numpy":
        try:
            bt, down = _beat_this(x, sr)
            if len(bt) >= 2: return dict(from_grid(bt, down, x, sr, off), backend="beat_this_small0")
            note = "beat_this found < 2 beats"
        except Exception as ex: note = f"beat_this unavailable: {type(ex).__name__}: {str(ex)[:120]}"
    r = _numpy(x, sr, off)
    r["backend"] = "numpy"
    if note and mode != "numpy": r["backend_note"] = note
    return r


def _numpy(x, sr, off=0.0):
    env, fr = onset_env(x, sr); bpm = tempo(env, fr); bt = track(env, fr, bpm)
    idx = np.clip((bt * fr).astype(int), 0, len(env) - 1)
    phase = int(np.argmax([env[idx[k::4]].sum() for k in range(4)])) if len(idx) >= 8 else 0
    down = bt[phase::4]; bar_s = 4 * 60 / bpm
    drop = _drop(x, sr, down, bar_s)
    return {"tempo_bpm": round(bpm, 2), "beats": (bt + off).round(3).tolist(), "downbeats": (down + off).round(3).tolist(), "bar_s": round(bar_s, 3),
            "drop_s": round(drop + off, 3), "duration_s": round(len(x) / sr, 2)}


def snap_len(L, bar_s, lo, hi):
    """A span length -> nearest whole number of bars inside [lo, hi] (keeps cuts on the downbeat)."""
    if not bar_s: return L
    k = max(1, round(L / bar_s)); cands = [k * bar_s for k in range(max(1, k - 2), k + 3) if lo - 1e-6 <= k * bar_s <= hi + 1e-6]
    return min(cands, key=lambda v: abs(v - L)) if cands else L
