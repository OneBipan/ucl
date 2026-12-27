"""laughs / cheers / screams: AudioSet tags from CED-tiny (Apache-2.0, int8 ONNX through sherpa-onnx, CPU) on the audio
track only. 2 s windows, hop 1 s; per second the max probability of each class group. A candidate is a peak of the
smoothed class curve >= its threshold; its evidence span is where the curve stays >= half the peak (the laugh itself).

Model: sherpa-onnx-ced-tiny-audio-tagging-2024-04-19 (sha256 of the tar 84baf315...), dir from cfg model_dir or
$UCL_CED_DIR. Fallback when the model is missing: a loudness-burst heuristic (labelled 'heuristic', lower trust)."""
import os

import numpy as np

from .common import cand, read_wav, smooth, peaks, extent, loudness_db, robust_z, rolling_baseline

GROUPS = {
    "laugh": ("Laughter", "Giggle", "Belly laugh", "Chuckle, chortle", "Snicker", "Baby laughter"),
    "scream": ("Screaming", "Shout", "Yell", "Battle cry", "Children shouting", "Whoop"),
    "cheer": ("Cheering", "Applause", "Crowd", "Clapping"),
}
DEFAULT = {"win_s": 2.0, "hop_s": 1.0, "thr": {"laugh": 0.22, "scream": 0.30, "cheer": 0.35}, "gap_s": 20, "threads": 2,
           "kinds": ["laugh", "scream", "cheer"]}


def tagger(model_dir, threads=2):
    import sherpa_onnx as so
    return so.AudioTagging(so.AudioTaggingConfig(model=so.AudioTaggingModelConfig(ced=os.path.join(model_dir, "model.int8.onnx"), num_threads=threads),
                                                 labels=os.path.join(model_dir, "class_labels_indices.csv"), top_k=50))


def tag_curves(x, sr, T, win_s=2.0, hop_s=1.0):
    """samples -> {group: per-second max prob}."""
    n = int(np.ceil(len(x) / sr)) + 1; out = {k: np.zeros(n) for k in GROUPS}
    W, H = int(win_s * sr), int(hop_s * sr)
    for s0 in range(0, max(1, len(x) - sr // 2), H):
        seg = x[s0:s0 + W]
        if len(seg) < sr // 2: break
        st = T.create_stream(); st.accept_waveform(sr, seg.astype(np.float32)); ev = {e.name: e.prob for e in T.compute(st)}
        a = int(s0 / sr); b = min(n, int(np.ceil((s0 + len(seg)) / sr)))
        for k, names in GROUPS.items():
            v = max((ev.get(nm, 0.0) for nm in names), default=0.0)
            out[k][a:b] = np.maximum(out[k][a:b], v)
    return out


def heuristic_curves(x, sr):
    db = loudness_db(x, sr); z = robust_z(db - rolling_baseline(db, 120))
    v = np.clip((z - 1.5) / 4, 0, 1)
    return {"laugh": v * 0.0, "scream": v, "cheer": v * 0.0}


def run(ctx, cfg=None):
    c = dict(DEFAULT, **(cfg or {})); thr = dict(DEFAULT["thr"], **(c.get("thr") or {}))
    try: wav = ctx.audio()
    except Exception as ex: return {"candidates": [], "series": {}, "info": {"skipped": f"no audio: {str(ex)[:200]}"}}
    x, sr = read_wav(wav)
    md = c.get("model_dir") or os.environ.get("UCL_CED_DIR")
    how = "CED-tiny int8 (sherpa-onnx)"
    if md and os.path.exists(os.path.join(md, "model.int8.onnx")):
        curves = tag_curves(x, sr, tagger(md, c["threads"]), c["win_s"], c["hop_s"])
    else:
        curves = heuristic_curves(x, sr); how = "heuristic loudness bursts (CED model missing)"
    db = loudness_db(x, sr)
    out, series = [], {}
    for k in c["kinds"]:
        cur = smooth(curves[k], 1); series[f"tag_{k}"] = np.clip(cur, 0, 1).round(3).tolist()
        for i in peaks(cur, thr[k], c["gap_s"]):
            a, b = extent(cur, i, 0.5, thr[k] * 0.6)
            dur_s = b - a
            loud = float(db[min(i, len(db) - 1)] - np.median(db)) if len(db) else 0.0
            score = float(np.clip(0.4 + (cur[i] - thr[k]) / max(1e-6, 0.75 - thr[k]) * 0.5 + min(0.1, 0.03 * max(0, dur_s - 1)), 0, 1))
            out.append(cand("audio_tags", k, ctx.t0 + i, score, ctx.t0 + a, ctx.t0 + b,
                            why=f"{k} p={cur[i]:.2f} for {dur_s} s ({how}), {loud:+.0f} dB vs median",
                            **{f"tag_{k}": float(cur[i]), "tag_secs": float(dur_s), "loud_db_vs_median": loud}))
    return {"candidates": out, "series": series, "info": {"model": how, "seconds": round(len(x) / sr, 1),
                                                         "per_kind": {k: sum(1 for o in out if o["kind"] == k) for k in c["kinds"]},
                                                         "p95": {k: round(float(np.percentile(curves[k], 95)), 3) for k in c["kinds"]}}}
