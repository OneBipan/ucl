"""replay_heat: YouTube "Most replayed" (heatmap, ~100 segments, normalised so the top segment = 1.0).

The curve is relative inside one video, so the top segment is always 1.0 even in a flat video. A segment counts only by
its LIFT over the video's median and its prominence over its neighbours (SpikeClip idea, MIT: normalise, merge adjacent
spikes). Segments in the first `skip_head` share of the video (everyone starts there) are ignored. The evidence span
is the merged run of hot segments; the peak is the hottest segment's middle."""
import numpy as np

from .common import cand

DEFAULT = {"min_lift": 1.8, "min_value": 0.45, "skip_head": 0.03, "merge_gap_segments": 1}


def run(ctx, cfg=None):
    c = dict(DEFAULT, **(cfg or {}))
    try: hm = ctx.heatmap()
    except Exception as ex: return {"candidates": [], "series": {}, "info": {"skipped": str(ex)[:200]}}
    hm = sorted(hm, key=lambda h: h["start_time"]); v = np.array([float(h["value"]) for h in hm])
    if len(v) < 10: return {"candidates": [], "series": {}, "info": {"skipped": f"only {len(v)} heat segments"}}
    med = float(np.median(v)); total = hm[-1]["end_time"]
    lift = v / max(med, 1e-3)
    nb = np.array([np.median(np.r_[v[max(0, i - 3):i], v[i + 1:i + 4]]) for i in range(len(v))])
    prom = v - nb
    hot = []
    for i, h in enumerate(hm):
        if h["start_time"] < c["skip_head"] * total: continue          # everyone watches the start: not a moment signal
        if lift[i] >= c["min_lift"] and v[i] >= c["min_value"]: hot.append(i)
    groups = []
    for i in hot:
        if groups and i - groups[-1][-1] <= c["merge_gap_segments"] + 1: groups[-1].append(i)
        else: groups.append([i])
    out = []
    for g in groups:
        k = max(g, key=lambda i: v[i]); h = hm[k]
        score = float(np.clip(0.35 + 0.25 * (lift[k] - c["min_lift"]) / 2.0 + 0.4 * max(0.0, prom[k]) / max(1e-3, 1 - med), 0, 1))
        a, b = hm[g[0]]["start_time"], hm[g[-1]]["end_time"]
        out.append(cand("replay_heat", "replayed", (h["start_time"] + h["end_time"]) / 2, score, a, b,
                        why=f"Most replayed {v[k]:.2f} = x{lift[k]:.1f} the video median ({med:.2f}), +{prom[k]:.2f} over neighbours; run {a:.0f}-{b:.0f} s",
                        replay_value=float(v[k]), replay_lift=float(lift[k]), replay_prom=float(prom[k])))
    n = int(np.ceil(total)) + 1; S = np.zeros(n)
    for h, x in zip(hm, v): S[int(h["start_time"]):int(np.ceil(h["end_time"]))] = x
    rel = np.clip((S - med) / max(1e-3, 1 - med), 0, 1)
    return {"candidates": out, "series": {"replay_heat": rel.round(3).tolist()},
            "info": {"segments": len(v), "median": round(med, 3), "segment_s": round(total / len(v), 2), "hot_runs": len(out)}}
