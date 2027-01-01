"""action_windows: gameplay action with few words -- sliding windows that are LOUD (vs the source's own level), MOVING
(frame change on a tiny proxy) and LOW IN SPEECH. For crashes, chases and fights where the streamer says little
(voxy GTA 6 crash 566-578: no laugh, no chat burst, a quiet "oh"), which chat / laugh / speech finders miss.

Idea credit: ShortsFlow `game` mode (https://github.com/ghost1412/shortsflow, MIT License, Copyright (c) its authors)
ranks fixed ~30 s windows by audio + motion "action" with no LLM; in our round-2 bake-off it was the only tool that put
the voxy crash at rank 1. This file is our own code (no lines copied); only the idea (loud + moving + fewer words per
window) comes from there. What is ours: loudness and motion judged as robust z against the source's own median (a loud
stream does not make every window "action"), a speech penalty from the transcript when one exists (else neutral), the
peak placed on the strongest loudness step inside the window, the evidence span running tail_s (5 s) past the window
(the aftermath of a crash belongs in the clip), and the combiner weight.

Off unless a card lists `action_windows`. Weight 0.5 in the combiner (DEFAULT_WEIGHTS) and it never passes ALONE unless
cfg solo: true: it is meant to agree with a sound hit (audio_transient) or a scream tag on the same seconds.
Needs the proxy video (ctx.proxy, 144p 4 fps) for motion; without one it is skipped (audio alone is what
audio_transient already does)."""
import subprocess

import numpy as np

from .common import cand, read_wav, loudness_db, robust_z, peaks, smooth

DEFAULT = {"win_s": 10, "stride_s": 2, "w_loud": 0.45, "w_motion": 0.4, "w_quiet": 0.15, "thr": 0.6, "gap_s": 20, "fps": 4,
           "words_full_s": 2.5, "solo": False, "solo_min": 0.92, "min_loud_z": 0.75, "min_motion_z": 0.75, "tail_s": 5}


def motion_series(path, fps=4, w=64, h=36):
    """Mean absolute frame difference per second on a tiny grey proxy (ffmpeg raw, no OpenCV)."""
    p = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-an", "-vf", f"fps={fps},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                       capture_output=True, check=True)
    F = np.frombuffer(p.stdout, np.uint8)
    n = len(F) // (w * h)
    if n < 2: return np.zeros(0)
    F = F[:n * w * h].reshape(n, h, w).astype(np.float32)
    d = np.r_[0.0, np.abs(np.diff(F, axis=0)).mean((1, 2))]
    S = int(np.ceil(n / fps)); d = np.pad(d, (0, S * fps - n), mode="edge")
    return d.reshape(S, fps).mean(1)


def speech_per_s(words, t0, n):
    """Words per second (absolute word times -> seconds from t0)."""
    s = np.zeros(n)
    for wd in words or []:
        i = int(float(wd.get("s", 0)) - t0)
        if 0 <= i < n: s[i] += 1
    return s


def window_scores(loud, motion, speech, c):
    """Per-second arrays -> (starts, action score per window, parts)."""
    n = min(len(loud), len(motion)); W, S = int(c["win_s"]), int(c["stride_s"])
    if n < W: return np.zeros(0, int), np.zeros(0), {}
    lz, mz = robust_z(loud[:n]), robust_z(motion[:n])
    st = np.arange(0, n - W + 1, S)
    L = np.array([np.mean(lz[a:a + W]) for a in st]); M = np.array([np.mean(mz[a:a + W]) for a in st])
    lu = np.clip(L / 2.0, 0, 1); mu = np.clip(M / 2.0, 0, 1)          # 1 at +2 robust SD over the source's own median
    if speech is None: qu = np.full(len(st), 0.5)
    else: qu = 1 - np.clip(np.array([speech[a:a + W].sum() / W for a in st]) / c["words_full_s"], 0, 1)
    A = (c["w_loud"] * lu + c["w_motion"] * mu + c["w_quiet"] * qu) / (c["w_loud"] + c["w_motion"] + c["w_quiet"])
    A = A * (L >= c["min_loud_z"]) * (M >= c["min_motion_z"])          # both loud AND moving; either alone is not action
    A = A + 0.02 * (A > 0) * np.tanh((L + M) / 40.0)                    # tie-break between saturated windows: the stronger one
    return st, A, {"loud_z": L, "motion_z": M, "quiet": qu}


def run(ctx, cfg=None):
    c = dict(DEFAULT, **(cfg or {}))
    try: prox = ctx.proxy(c["fps"])
    except Exception as ex: return {"candidates": [], "series": {}, "info": {"skipped": f"no proxy video: {str(ex)[:200]}"}}
    try: wav = ctx.audio()
    except Exception as ex: return {"candidates": [], "series": {}, "info": {"skipped": f"no audio: {str(ex)[:200]}"}}
    try: mot = motion_series(prox, c["fps"])
    except Exception as ex: return {"candidates": [], "series": {}, "info": {"skipped": f"motion failed: {str(ex)[:200]}"}}
    x, sr = read_wav(wav); loud = loudness_db(x, sr, 1.0)
    if len(loud) < c["win_s"] or len(mot) < c["win_s"]: return {"candidates": [], "series": {}, "info": {"skipped": "too short"}}
    n = min(len(loud), len(mot))
    sp = speech_per_s(ctx.words, ctx.t0, n) if ctx.words else None
    st, A, parts = window_scores(loud[:n], mot[:n], sp, c)
    W = int(c["win_s"]); out = []
    ser = np.zeros(int(np.ceil(ctx.dur)) + 1)
    for k, a in enumerate(st): ser[a:a + W] = np.maximum(ser[a:a + W], A[k])
    step = np.r_[0.0, np.diff(smooth(loud[:n], 0))]
    for k in peaks(A, c["thr"], max(1, int(c["gap_s"] / c["stride_s"]))):
        a = int(st[k]); b = a + W; b2 = min(n, b + int(c["tail_s"]))            # evidence runs tail_s past the window: the aftermath
        pk = a + int(np.argmax(step[a:b] + 0.02 * loud[a:b]))                     # the strongest level jump in the window
        v = float(A[k])
        score = float(np.clip(0.45 + 0.5 * (v - c["thr"]) / max(1e-6, 1 - c["thr"]), 0, 1))
        solo = bool(c["solo"] and v >= c["solo_min"])
        out.append(cand("action_windows", "action", ctx.t0 + pk, score, ctx.t0 + a, ctx.t0 + b2,
                        why=f"action window: loud {parts['loud_z'][k]:+.1f} SD, motion {parts['motion_z'][k]:+.1f} SD vs the source, "
                            + ("no transcript" if sp is None else f"{(1 - parts['quiet'][k]) * c['words_full_s']:.1f} words/s"),
                        action=v, action_loud_z=float(parts["loud_z"][k]), action_motion_z=float(parts["motion_z"][k]),
                        action_quiet=float(parts["quiet"][k]), action_solo=solo))
    return {"candidates": out, "series": {"action": np.clip(ser, 0, 1).round(3).tolist()},
            "info": {"windows": int(len(st)), "speech": sp is not None, "cfg": {k: c[k] for k in ("win_s", "stride_s", "thr", "w_loud", "w_motion", "w_quiet")}}}
