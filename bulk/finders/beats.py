"""beats helper (numpy only): tempo, beat grid, downbeats and the 'drop' of a song, for music edits (cut on the beat,
pick the snippet offset). Method: log-mel-ish spectral-flux onset envelope -> tempo by autocorrelation (60-180 BPM,
log-Gaussian prior at 120) -> beats by dynamic programming (Ellis 2007, the method librosa.beat uses) -> downbeat phase =
the beat-in-bar with the most onset energy -> drop = the largest rise of 4-bar RMS energy.
Not a finder over the source; the combiner uses it to snap scenic spans to whole bars. librosa (ISC) / beat_this (MIT)
are drop-in upgrades when accuracy matters (madmom models are CC-BY-NC: avoid)."""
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


def analyse(path, a=None, b=None):
    x, sr = read_wav(path, a, b)
    env, fr = onset_env(x, sr); bpm = tempo(env, fr); bt = track(env, fr, bpm)
    idx = np.clip((bt * fr).astype(int), 0, len(env) - 1)
    phase = int(np.argmax([env[idx[k::4]].sum() for k in range(4)])) if len(idx) >= 8 else 0
    down = bt[phase::4]
    hop = int(sr * 0.5); n = len(x) // hop
    rms = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(1)) if n else np.zeros(1)
    bar_s = 4 * 60 / bpm; w = max(1, int(round(4 * bar_s / 0.5)))
    if n > 2 * w:
        cs = np.r_[0, np.cumsum(rms)]; before = (cs[w:n - w + 1] - cs[:n - 2 * w + 1]) / w; after = (cs[2 * w:] - cs[w:n - w + 1]) / w
        k = int(np.argmax(after - before)); drop_t = (k + w) * 0.5
        drop = float(down[np.argmin(np.abs(down - drop_t))]) if len(down) else drop_t
    else: drop = 0.0
    off = a or 0.0
    return {"tempo_bpm": round(bpm, 2), "beats": (bt + off).round(3).tolist(), "downbeats": (down + off).round(3).tolist(), "bar_s": round(bar_s, 3),
            "drop_s": round(drop + off, 3), "duration_s": round(len(x) / sr, 2)}


def snap_len(L, bar_s, lo, hi):
    """A span length -> nearest whole number of bars inside [lo, hi] (keeps cuts on the downbeat)."""
    if not bar_s: return L
    k = max(1, round(L / bar_s)); cands = [k * bar_s for k in range(max(1, k - 2), k + 3) if lo - 1e-6 <= k * bar_s <= hi + 1e-6]
    return min(cands, key=lambda v: abs(v - L)) if cands else L
