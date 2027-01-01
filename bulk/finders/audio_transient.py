"""audio_transient: sharp sound hits + loudness jumps against the LAST ~120 s, for moments with no words and no laugh
(a crash, an explosion, a fall, a jump scare). Cheap: numpy FFT on the audio track only, no model.

Approach adapted from highlight-detector (https://github.com/uralozden/highlight-detector, MIT, commit 92bcdfd):
  - loudness is judged against a rolling median of the recent past (there: +-60 s centred median over 120 s; here:
    a TRAILING 120 s median, so a moment is compared with what the viewer just heard and a long loud stretch after it
    does not raise its own baseline), with the spread taken from the active (non-silent) part of the track;
  - transients are spectral flux (positive log-magnitude change between 1024-sample Hann frames, max per hop), mapped
    to 0..1 at ~3 robust SDs over the baseline;
  - the two are blended with a weighted quadratic mean (one very strong cue can carry a moment, weak noise in both
    stays low).
This file is our own re-implementation of those ideas (no source lines copied); the attribution is kept because the
scoring design and its constants (120 s window, 3 robust SDs, 3 dB floor on the spread) come from that project.
  highlight-detector: MIT License, Copyright (c) 2026 uralozden and highlight-detector contributors.

What is new here: the IMPACT check. A candidate needs a transient AND a loudness step (the hop's level vs the median of
the 3 s just before it), so steady loud music, a long shout or a gunfight's constant crackle (high level, small step)
score lower than a single hit out of a calmer stretch. A step out of near-silence (the 3 s before sit > silence_below_db
under the track median: a stream unmuting, a scene with no audio) is not a hit and is skipped. Each candidate carries step_db / rel_db / flux_u signals and the
combiner weights it low (DEFAULT_WEIGHTS audio_transient 0.55): it lifts a moment other finders agree on (a scream tag
after a crash with no words). It never passes ALONE by default: on the voxy GTA window 2 of the 3 strongest hits were
cutscene sound effects (game "[gunshots]", "[applause]") and 1 the real crash, so solo needs cfg solo: true (then a hit
with impact >= solo_min, a >= 12 dB step and full flux passes; transient_strong marks such hits either way).

Noise-likeness (idea from clipforge-audio, https://github.com/X3KLE/clipforge-audio, MIT; our own code): a UI ding, a
coin, a notification chime is a TONAL onset (a few strong partials), a crash / explosion / gunshot is BROADBAND. Spectral
flatness (geometric / arithmetic mean of the power spectrum, 250 Hz-6 kHz) over the flat_s after the hit -> noise_u 0..1
(flat_lo -> 0, flat_hi -> 1); the score is multiplied by 1 - tonal_w x (1 - noise_u) and a tonal hit (noise_u <
strong_noise_min) is never `strong`. OFF by default (cfg flatness: true turns it on): on the voxy GTA window the real
crash onset (571.5 s) measured flatness 0.025, as tonal as a ding (the game's engine / music bed rings through it), while
two cutscene FPs measured 0.09; on stream mixes it would push the target DOWN. Kept for sources with a clean game
track (UI-heavy games) and for synthetic / isolated sound effects, where it separates dings from hits."""
import numpy as np

from .common import cand, read_wav, smooth, peaks, extent

DEFAULT = {"hop_s": 0.5, "fft": 1024, "base_s": 120.0, "pre_s": 3.0, "w_loud": 0.55, "w_flux": 0.45, "thr": 0.55, "gap_s": 20,
           "min_step_db": 6.0, "solo_min": 0.9, "solo": False, "silence_below_db": 20.0, "scope": "all", "around_s": 30,
           "flatness": False, "flat_s": 0.4, "flat_lo": 0.05, "flat_hi": 0.3, "tonal_w": 0.35, "strong_noise_min": 0.3}


def flatness(x, sr, t, dur=0.4, lo=250.0, hi=6000.0, fft=1024):
    """Mean spectral flatness (0 tonal .. ~0.56 white noise) of x over [t, t + dur) seconds, 250 Hz-6 kHz."""
    a = max(0, int(t * sr)); seg = x[a:a + max(fft, int(dur * sr))]
    if len(seg) < fft: return None
    n = len(seg) // fft; fr = seg[:n * fft].reshape(n, fft) * np.hanning(fft)
    P = np.abs(np.fft.rfft(fr, axis=1)) ** 2; f = np.fft.rfftfreq(fft, 1.0 / sr); band = (f >= lo) & (f <= min(hi, sr / 2 - 1))
    P = P[:, band] + 1e-12
    keep = P.sum(1) > 1e-8 * band.sum()
    if not keep.any(): return None
    P = P[keep]
    return float(np.mean(np.exp(np.log(P).mean(1)) / P.mean(1)))


def trailing_median(x, n, step=None):
    """Median of x[i-n:i] (the past only); the first samples use what exists (at least 1)."""
    x = np.asarray(x, float); L = len(x)
    if L == 0: return x
    step = step or max(1, n // 16)
    idx = np.arange(0, L, step)
    med = np.array([np.median(x[max(0, i - n):i]) if i > 0 else x[0] for i in idx])
    return np.interp(np.arange(L), idx, med)


def features(x, sr, hop_s=0.5, fft=1024):
    """-> (loudness dBFS per hop, spectral flux per hop)."""
    h = int(round(sr * hop_s)); n = len(x) // h
    if n == 0: return np.zeros(0), np.zeros(0)
    fr = x[:n * h].reshape(n, h).astype(np.float64)
    db = 20 * np.log10(np.maximum(np.sqrt((fr ** 2).mean(1)), 1e-5))
    per = max(1, h // fft); win = np.hanning(fft)
    sub = fr[:, :per * fft].reshape(n * per, fft) if h >= fft else np.pad(fr, ((0, 0), (0, fft - h)))
    spec = np.log1p(np.abs(np.fft.rfft(sub * win, axis=1)) * 10.0)
    d = np.maximum(np.diff(np.vstack([spec[:1], spec]), axis=0), 0).mean(1)
    flux = d.reshape(n, -1).max(1)
    return db, flux


def curves(db, flux, hop_s, c):
    """-> dict of per-hop curves: rel_db (vs trailing base_s median), step_db (vs pre_s before), loud_u, flux_u, impact."""
    nb = max(2, int(c["base_s"] / hop_s)); npre = max(1, int(c["pre_s"] / hop_s))
    active = db[db > np.percentile(db, 10)] if len(db) > 10 else db
    spread = float(np.median(np.abs(active - np.median(active)))) if len(active) else 1.0
    base = trailing_median(db, nb)
    rel = db - base
    loud_u = np.clip(rel / max(3.0 * 1.4826 * spread, 3.0), 0, 1)
    fb = trailing_median(flux, nb); fmad = float(np.median(np.abs(flux - np.median(flux)))) * 1.4826
    flux_u = np.clip((flux - fb) / max(3.0 * fmad, 1e-6), 0, 1)
    pre = np.array([np.median(db[max(0, i - npre):i]) if i > 0 else db[0] for i in range(len(db))])
    step = db - pre
    step_u = np.clip(step / (2 * c["min_step_db"]), 0, 1)                     # 0 at no step, 1 at 2 x min_step_db
    blend = np.sqrt(c["w_loud"] * loud_u ** 2 + c["w_flux"] * flux_u ** 2)    # weighted quadratic mean (weights sum to 1)
    impact = blend * (0.5 + 0.5 * step_u)                                    # a level jump out of a calmer moment counts double
    return {"rel_db": rel, "step_db": step, "pre_db": pre, "loud_u": loud_u, "flux_u": flux_u, "impact": impact}


def run(ctx, cfg=None):
    c = dict(DEFAULT, **(cfg or {})); hop = c["hop_s"]
    try: segs = ctx.audio_segments(c.get("scope", "all"), c.get("around_s", 30))
    except Exception as ex: return {"candidates": [], "series": {}, "info": {"skipped": f"no audio: {str(ex)[:200]}"}}
    n_all = int(np.ceil(ctx.dur)) + 1; ser = np.zeros(n_all); out = []; secs = 0.0
    for off, wav in segs:
        x, sr = read_wav(wav); secs += len(x) / sr
        db, flux = features(x, sr, hop, c["fft"])
        if len(db) < 8: continue
        cv = curves(db, flux, hop, c); imp = smooth(cv["impact"], 1); med_db = float(np.median(db))
        rel = off - ctx.t0
        per_s = imp[:len(imp) // 2 * 2].reshape(-1, 2).max(1) if hop == 0.5 else imp
        i0 = int(max(0, rel)); seg = ser[i0:i0 + len(per_s)]; seg[:] = np.maximum(seg, per_s[:len(seg)])
        for i in peaks(imp, c["thr"], int(c["gap_s"] / hop)):
            # the hit itself: the strongest step within +-1 s of the smoothed peak (smoothing over 1.5 s: a hit that rings on
            # - a crash, an explosion - beats a single click)
            j0, j1 = max(0, i - int(1 / hop)), min(len(imp), i + int(1 / hop) + 1); j = j0 + int(np.argmax(cv["step_db"][j0:j1]))
            st = float(cv["step_db"][j]); rd = float(cv["rel_db"][j]); fu = float(cv["flux_u"][j0:j1].max())
            if st < c["min_step_db"]: continue
            if cv["pre_db"][j] < med_db - c["silence_below_db"]: continue      # sound coming back after silence / a mute, not a hit
            a, b = extent(imp, i, 0.5, c["thr"] * 0.6)
            v = float(imp[i])
            score = float(np.clip(0.45 + 0.5 * (v - c["thr"]) / max(1e-6, 1.0 - c["thr"]) + 0.05 * (fu >= 0.99), 0, 1))
            strong = bool(v >= c["solo_min"] and st >= 2 * c["min_step_db"] and fu >= 0.99)
            extra = {}
            if c.get("flatness", True):
                fl = flatness(x, sr, j * hop, c["flat_s"])
                if fl is not None:
                    nu = float(np.clip((fl - c["flat_lo"]) / max(1e-6, c["flat_hi"] - c["flat_lo"]), 0, 1))
                    score *= 1 - c["tonal_w"] * (1 - nu); strong = strong and nu >= c["strong_noise_min"]
                    extra = {"flatness": fl, "noise_u": nu}
            out.append(cand("audio_transient", "impact", off + j * hop, score, off + a * hop, off + b * hop,
                            why=f"sound hit: +{st:.0f} dB step vs the 3 s before, {rd:+.0f} dB vs the last 120 s, flux {fu:.2f}" + (f", noise {extra['noise_u']:.2f}" if extra else "") + (" (strong)" if strong else ""),
                            step_db=st, rel_db=rd, flux_u=fu, impact=v, transient_strong=strong, transient_solo=bool(strong and c["solo"]), **extra))
    return {"candidates": out, "series": {"audio_impact": np.clip(ser, 0, 1).round(3).tolist()},
            "info": {"seconds_analysed": round(secs, 1), "windows": len(segs), "scope": c.get("scope", "all"), "cfg": {k: c[k] for k in ("thr", "min_step_db", "base_s", "solo_min", "flatness", "tonal_w")}}}
