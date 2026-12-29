"""voice_gate: is it the STREAMER (mic) or the GAME / video (cutscene dialogue, crowd laughter, applause)?

Runs after the finders (needs speech's timed words) and re-weights the candidates that claim a streamer reaction:
  - speech punchlines (the line itself),
  - laughter / cheer tags from audio_tags (the tag's evidence span),
  - speech agreement that came from a laughter / cheer tag (a line "agreed with" by game laughter is not agreement).
Screams are NOT gated: a game scream in a crash cutscene is event evidence like a sound hit (audio_transient is not
gated either; both stay weak alone in the combiner).

How (CPU only, no keys):
1. Speaker embedding per sentence (>= 1 s, short lines padded around their centre) with a sherpa-onnx speaker model
   (default wespeaker_en_voxceleb_CAM++.onnx, Apache-2.0, 29 MB, from the k2-fsa/sherpa-onnx release
   'speaker-recongition-models'). ~0.06 CPU s per sentence.
2. Enrollment without labels: average-linkage cosine clustering (>= cluster_thr) of the sentence embeddings; the
   streamer is the cluster that is spread over the MOST distinct minutes of the analysed audio (the streamer talks all
   stream long; NPC / video voices come in scenes), ties by total seconds. It needs >= enroll_min_n sentences and
   >= enroll_min_s seconds, else the gate is skipped (no change, reason in info). Known streamer spans (e.g. early stream
   talk before the game starts) can be given as cfg enroll_spans [[a, b], ...] (absolute seconds) and win over the
   clustering.
3. p_streamer = (cosine to the enrolled centroid - lo) / (hi - lo), clipped 0..1. Candidate score x (floor + (1 - floor)
   x p). Signals added: voice_sim, voice_p, voice_gate (the factor).

Measured on voxy GTA 6 (Twitch 2965996914, 5400-6100 s), 48 sentences labelled by facecam + burned game subtitles:
AUC 0.998 (CAM++) vs 0.93 (3D-Speaker ERes2Net, 2.5x slower) vs 0.94 for facecam mouth motion (YuNet landmarks, 23x the
CPU: 183 s per 700 s at 10 fps 720p). Game lines <= 0.16, streamer lines >= 0.15 cosine -> lo 0.12, hi 0.30."""
import os

import numpy as np

from .common import read_wav

DEFAULT = {"on": True, "model": None, "threads": 1, "min_seg_s": 1.0, "cluster_thr": 0.45, "bin_s": 60.0, "enroll_min_n": 3, "enroll_min_s": 8.0, "enroll_max_n": 400,
           "lo": 0.12, "hi": 0.30, "floor": 0.2, "tag_kinds": ["laugh", "cheer"], "tag_max_s": 4.0, "enroll_spans": None, "agree_lag_s": [-2, 12]}
MODEL_NAME = "wespeaker_en_voxceleb_CAM++.onnx"
_EX = {}


def model_path(c):
    p = c.get("model") or os.environ.get("UCL_SPK_MODEL")
    if p and os.path.isdir(p): p = os.path.join(p, MODEL_NAME)
    return p if p and os.path.exists(p) else None


def extractor(path, threads=1):
    k = (path, threads)
    if k not in _EX:
        import sherpa_onnx as so
        _EX[k] = so.SpeakerEmbeddingExtractor(so.SpeakerEmbeddingExtractorConfig(model=path, num_threads=threads))
    return _EX[k]


def embed(E, x, sr, a, b, min_s=1.0):
    """samples x (starting at 0 s), span [a, b] in the same seconds -> unit embedding or None."""
    if b - a < min_s: m = (a + b) / 2; a, b = m - min_s / 2, m + min_s / 2
    seg = x[int(max(0.0, a) * sr):int(max(0.0, b) * sr)]
    if len(seg) < int(0.5 * sr): return None
    st = E.create_stream(); st.accept_waveform(sr, seg.astype(np.float32)); st.input_finished()
    if not E.is_ready(st): return None
    e = np.asarray(E.compute(st), float); n = np.linalg.norm(e)
    return e / n if n > 0 else None


def agglomerate(X, thr):
    """Average-linkage clustering on cosine similarity of unit rows -> [[row indices]] (Lance-Williams update, O(n^2) per
    merge; enroll() caps n)."""
    n = len(X)
    if n == 0: return []
    S = (X @ X.T).astype(float); np.fill_diagonal(S, -np.inf); size = np.ones(n); alive = np.ones(n, bool); members = [[i] for i in range(n)]
    while alive.sum() > 1:
        M = np.where(alive[:, None] & alive[None, :], S, -np.inf); k = int(np.argmax(M)); i, j = divmod(k, n)
        if M[i, j] < thr: break
        S[i, :] = (size[i] * S[i, :] + size[j] * S[j, :]) / (size[i] + size[j]); S[:, i] = S[i, :]; S[i, i] = -np.inf
        size[i] += size[j]; alive[j] = False; members[i] += members[j]; members[j] = []
    return [m for m in members if m]


def enroll(segs, c):
    """segs [{s, e, emb}] -> (centroid or None, info). Streamer = cluster spread over the most distinct bin_s bins."""
    if len(segs) > c["enroll_max_n"]:                 # long streams: an even sample over time is enough to find the streamer
        idx = np.linspace(0, len(segs) - 1, c["enroll_max_n"]).round().astype(int); segs = [segs[i] for i in sorted(set(idx))]
    X = np.array([g["emb"] for g in segs]) if segs else np.zeros((0, 1))
    cl = agglomerate(X, c["cluster_thr"])
    def spread(k): return len({int(segs[i]["s"] // c["bin_s"]) for i in k})
    def secs(k): return sum(segs[i]["e"] - segs[i]["s"] for i in k)
    cl.sort(key=lambda k: (-spread(k), -secs(k)))
    info = {"clusters": len(cl), "top": [{"n": len(k), "secs": round(secs(k), 1), "bins": spread(k)} for k in cl[:3]]}
    if not cl or len(cl[0]) < c["enroll_min_n"] or secs(cl[0]) < c["enroll_min_s"]:
        return None, dict(info, skipped="no streamer cluster (too little speech to enroll)")
    cen = X[cl[0]].mean(0); cen /= np.linalg.norm(cen)
    return cen, info


def p_of(sim, c):
    return float(np.clip((sim - c["lo"]) / max(1e-6, c["hi"] - c["lo"]), 0.0, 1.0))


def factor(p, c):
    return c["floor"] + (1.0 - c["floor"]) * p


def _audio_reader(ctx):
    """-> fn(a, b) -> (samples, sr) for absolute seconds, from the analysed audio (one file or the around windows)."""
    segs = getattr(ctx, "speech_segs", None) or ctx.audio_segments("all")
    def rd(a, b):
        for off, wav in segs:
            x, sr = read_wav(wav)
            dur = len(x) / sr
            if off - 0.5 <= a and b <= off + dur + 0.5: return x, sr, off
        return None, None, None
    cache = {}
    def get(a, b):
        for (o, d), v in cache.items():
            if o - 0.5 <= a and b <= o + d + 0.5: return v
        x, sr, off = rd(a, b)
        if x is None: return None
        cache[(off, len(x) / sr)] = (x, sr, off); return cache[(off, len(x) / sr)]
    return get


def apply(ctx, cands, cfg=None):
    """Re-weight cands in place. -> info dict (counts, enrollment, skipped reason)."""
    c = dict(DEFAULT, **(cfg or {}))
    if not c.get("on", True): return {"skipped": "off"}
    mp = model_path(c)
    if not mp: return {"skipped": f"no speaker model ({MODEL_NAME}; cfg model or $UCL_SPK_MODEL)"}
    if not ctx.words: return {"skipped": "no timed words (speech finder did not run)"}
    from .speech import sentences
    E = extractor(mp, c["threads"]); get = _audio_reader(ctx)
    segs = []
    for snt in sentences(ctx.words):
        A = get(snt["s"] - 0.5, snt["e"] + 0.5)
        if A is None: continue
        x, sr, off = A; e = embed(E, x, sr, snt["s"] - off, snt["e"] - off, c["min_seg_s"])
        if e is not None: segs.append({"s": snt["s"], "e": snt["e"], "emb": e})
    if c.get("enroll_spans"):
        en = [g for g in segs if any(a <= (g["s"] + g["e"]) / 2 <= b for a, b in c["enroll_spans"])]
        if en:
            cen = np.mean([g["emb"] for g in en], 0); cen /= np.linalg.norm(cen); info = {"enroll": "spans", "n": len(en)}
        else: cen, info = enroll(segs, c)
    else: cen, info = enroll(segs, c)
    info = dict(info, sentences=len(segs))
    if cen is None: return info

    def sim_span(a, b):
        A = get(a, b)
        if A is None: return None
        x, sr, off = A; e = embed(E, x, sr, a - off, b - off, c["min_seg_s"])
        return None if e is None else float(e @ cen)

    def sent_sim(a, b):
        hit = [g for g in segs if g["s"] < b + 0.05 and g["e"] > a - 0.05]
        if hit:                                         # the sentence(s) of this candidate, weighted by length
            w = np.array([max(0.1, g["e"] - g["s"]) for g in hit]); return float(np.dot(w, [g["emb"] @ cen for g in hit]) / w.sum())
        return sim_span(a, b)

    n = {"speech": 0, "tags": 0, "agree": 0, "game": 0}
    tag_p = []                                          # (start, end, p) of gated laughter / cheer tags, for speech agreement
    for x in cands:
        if x["finder"] == "audio_tags" and x["kind"] in c["tag_kinds"]:
            a, b = x["start_s"], min(x["end_s"], x["start_s"] + c["tag_max_s"])
            s = sim_span(a, max(b, a + 1.0))
            if s is None: continue
            p = p_of(s, c); f = factor(p, c); n["tags"] += 1; n["game"] += p < 0.5
            tag_p.append((x["start_s"], x["end_s"], p))
            x["score"] = round(x["score"] * f, 3); x["signals"].update(voice_sim=round(s, 3), voice_p=round(p, 3), voice_gate=round(f, 3))
            x["why"] += f" | voice: {'streamer' if p >= 0.5 else 'not the streamer'} (sim {s:.2f})"
    lo, hi = c["agree_lag_s"]
    ser = getattr(ctx, "series", None) or {}; memo = {}

    def agree_p(src, t_end):
        """p of the laughter / cheer the line was agreed with: the tag curve's peak in the agreement window, embedded
        over [peak - 1, peak + 2] s (curves are per second from ctx.t0). A gated tag candidate covering it wins."""
        v = ser.get(src)
        if v is None: return None
        a, b = max(0, int(t_end - ctx.t0 + lo)), min(len(v), int(t_end - ctx.t0 + hi) + 1)
        if b <= a or max(v[a:b]) <= 0: return None
        i = a + int(np.argmax(v[a:b])); t = ctx.t0 + i
        for ta, tb, tp in tag_p:
            if ta - 0.5 <= t <= tb + 0.5: return tp
        if i not in memo:
            sm = sim_span(t - 1.0, t + 2.0); memo[i] = None if sm is None else p_of(sm, c)
        return memo[i]

    for x in cands:
        if x["finder"] != "speech": continue
        s = sent_sim(x["start_s"], x["end_s"])
        if s is None: continue
        p = p_of(s, c); f = factor(p, c); n["speech"] += 1; n["game"] += p < 0.5
        sg = x["signals"]; src = str(sg.get("speech_agree_src") or "")
        if src.startswith("tag_"):                      # agreement from a tag: only as much as that laughter is the streamer
            q = agree_p(src, x["end_s"])
            if q is not None:
                old = float(sg.get("speech_agree") or 0); new = round(old * q, 3)
                if new < old:
                    sg["speech_agree"] = new; sg["speech_agree_gated_from"] = old; n["agree"] += 1
                    x["score"] = round(max(0.0, x["score"] - 0.3 * (old - new)), 3)
        x["score"] = round(x["score"] * f, 3); sg.update(voice_sim=round(s, 3), voice_p=round(p, 3), voice_gate=round(f, 3))
        x["why"] += f" | voice: {'streamer' if p >= 0.5 else 'not the streamer'} (sim {s:.2f})"
    return dict(info, gated=n, model=os.path.basename(mp))
