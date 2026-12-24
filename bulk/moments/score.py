"""Signal series -> scored, budgeted moments (pure, stdlib).

fuse:    F[t] = sum(weight_k * s_k[t]) / sum(weight_k) over the signals that HAVE data (0..1; a missing signal neither helps
         nor drags), smoothed +-2 s.
peaks:   local maxima of F >= moments.min_score, at least moments.peak_gap_s apart (stronger first).
score:   F[peak] + support_bonus * (number of signals >= 0.5 within +-5 s of the peak - 1); at most moments.max_moments.
window:  [peak - pad_before_s, peak + pad_after_s], grown to cover a viewer clip that contains the peak, then held between
         min_window_s and max_window_s (cut around the peak).
budget:  moments are taken best first while the merged fetch (windows closer than merge_gap_s join) stays <=
         max_fetch_share x duration; the rest are kept in moments.json as dropped (reason 'fetch budget')."""
from ..util import smooth
from . import FAMILY

NEAR_S = 5          # +-s around a peak for per-signal evidence and support
SUPPORT_AT = 0.5    # a signal 'supports' a peak at >= this strength


def fuse(series, weights):
    keys = [k for k in series if weights.get(k, 0) > 0]
    if not keys: return [], keys
    n = max(len(series[k]) for k in keys); W = sum(weights[k] for k in keys)
    F = [sum(weights[k] * (series[k][i] if i < len(series[k]) else 0.0) for k in keys) / W for i in range(n)]
    return smooth(F, 2), keys


def peaks(F, min_score, gap):
    loc = [i for i in range(len(F)) if F[i] >= min_score and (i == 0 or F[i] >= F[i - 1]) and (i == len(F) - 1 or F[i] > F[i + 1])]
    out = []
    for i in sorted(loc, key=lambda i: -F[i]):
        if all(abs(i - j) >= gap for j in out): out.append(i)
    return out


def merge_windows(wins, gap):
    """[(a, b)] -> merged [[a, b, [indices]]] in time order."""
    out = []
    for i, (a, b) in sorted(enumerate(wins), key=lambda x: x[1][0]):
        if out and a <= out[-1][1] + gap: out[-1][1] = max(out[-1][1], b); out[-1][2].append(i)
        else: out.append([a, b, [i]])
    return out


def _window(p, dur, m, spans):
    a, b = p - m["pad_before_s"], p + m["pad_after_s"]
    for s, e, _v in spans or []:
        if s - 1 <= p <= e + 1: a, b = min(a, s - 3), max(b, e + 3)        # the viewer clip itself is the best edge evidence
    a, b = max(0.0, a), min(dur, b)
    lo, hi = float(m["min_window_s"]), float(m["max_window_s"])
    if b - a < lo:
        extra = lo - (b - a); a = max(0.0, a - extra / 2); b = min(dur, a + lo); a = max(0.0, b - lo)
    if b - a > hi:                       # keep the peak inside, more lead-in than tail (setup matters)
        share = m["pad_before_s"] / max(1e-6, m["pad_before_s"] + m["pad_after_s"])
        a = max(0.0, p - hi * share); b = min(dur, a + hi); a = max(0.0, b - hi)
    return round(a, 2), round(b, 2)


def score(series, dur, m, spans=None):
    """series {signal: 0..1 per second}; m = spec `moments`. -> dict with moments (kept + dropped) and windows."""
    weights = {k: float((m.get("signals") or {}).get(k, {}).get("weight", 0)) for k in series}
    F, used = fuse(series, weights)
    res = {"signals_used": used, "weights": {k: weights[k] for k in used}, "moments": [], "windows": [], "fetch_s": 0.0,
           "budget_s": round(float(m["max_fetch_share"]) * dur, 1), "dur": round(dur, 2)}
    if not F: return res
    cand = []
    for p in peaks(F, float(m["min_score"]), float(m["peak_gap_s"])):
        lo, hi = max(0, p - NEAR_S), min(len(F), p + NEAR_S + 1)
        ev = {k: round(max(series[k][lo:hi] or [0]), 3) for k in used}
        sup = sorted(k for k, v in ev.items() if v >= SUPPORT_AT)
        sc = F[p] + float(m["support_bonus"]) * max(0, len(sup) - 1)
        cand.append({"peak": float(p), "fused": round(F[p], 3), "score": round(sc, 3), "signals": ev, "support": sup,
                     "families": sorted({FAMILY[k] for k in sup}), "window": list(_window(p, dur, m, spans))})
    cand.sort(key=lambda c: (-c["score"], c["peak"]))
    kept, dropped = cand[:int(m["max_moments"])], [dict(c, dropped="max_moments") for c in cand[int(m["max_moments"]):]]
    budget, take = res["budget_s"], []
    for c in kept:
        trial = take + [c]
        tot = sum(b - a for a, b, _ in merge_windows([tuple(x["window"]) for x in trial], float(m["merge_gap_s"])))
        if tot <= budget + 1e-6: take = trial
        else: dropped.append(dict(c, dropped="fetch budget"))
    take.sort(key=lambda c: c["peak"])
    for i, c in enumerate(take, 1): c["id"] = f"M{i:03d}"
    for c in sorted(take, key=lambda c: (-c["score"], c["peak"])): c["rank"] = sorted(take, key=lambda x: (-x["score"], x["peak"])).index(c) + 1
    mw = merge_windows([tuple(c["window"]) for c in take], float(m["merge_gap_s"]))
    res["windows"] = [{"a": a, "b": b, "secs": round(b - a, 2), "moments": [take[i]["id"] for i in idx]} for a, b, idx in mw]
    for wi, w in enumerate(res["windows"]):
        for mid in w["moments"]: next(c for c in take if c["id"] == mid)["fetch_window"] = wi
    res["fetch_s"] = round(sum(w["secs"] for w in res["windows"]), 2)
    res["moments"] = take; res["dropped"] = sorted(dropped, key=lambda c: -c["score"])
    res["fused_max"] = round(max(F), 3)
    return res
