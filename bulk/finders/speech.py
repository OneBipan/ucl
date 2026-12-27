"""speech: faster-whisper (MIT code; OpenAI Whisper weights MIT) on the AUDIO ONLY, int8 on CPU, word timestamps + VAD.
Gives (1) timed words for every other step (edge snapping to sentence ends, hook/caption text, compliance words) and
(2) punchline / quote candidates: exclamations and reaction phrases, weighted by how loud they were said (word RMS vs the
local median) and whether laughter follows.

scope 'all' transcribes the whole analysed range; scope 'around' only +-around_s windows around earlier finders'
candidates (cheap on long streams: CPU scales with the windows, not the stream)."""
import re

import numpy as np

from .common import cand, read_wav, loudness_db, peaks, smooth

DEFAULT = {"model": "base.en", "compute_type": "int8", "threads": 2, "beam_size": 1, "scope": "all", "around_s": 30, "thr": 0.45, "gap_s": 20,
           "language": "en"}
CUES = [  # (regex on lowercase text, weight, label)
    (r"\b(oh my god|oh my gosh|omg)\b", 1.0, "omg"), (r"\bno way\b", 1.0, "no_way"), (r"\bwhat the (hell|heck|fuck|f)\b", 1.0, "wtf"),
    (r"\b(let'?s go+|lets go+|let's goo+)\b", 0.9, "lets_go"), (r"\b(are you (kidding|serious)|you'?re kidding)\b", 0.9, "kidding"),
    (r"\b(i'?m (dead|dying|crying))\b", 0.9, "dead"), (r"\b(bro+|bruh+|dude)\b", 0.4, "bro"), (r"\b(holy (shit|crap|moly)?)\b", 0.9, "holy"),
    (r"\b(ha(ha)+|hehe+|lol)\b", 0.7, "laugh_word"), (r"\b(what+\?|what!|wait what)\b", 0.7, "what"), (r"\b(oh no+|nooo+)\b", 0.8, "oh_no"),
    (r"\b(insane|crazy|unbelievable|ridiculous)\b", 0.6, "insane"), (r"\b(yo+|yooo+)\b", 0.5, "yo"), (r"\b(run|go go|get out)\b", 0.4, "action"),
    (r"\b(shut up|stop)\b", 0.5, "stop"), (r"\b(i can'?t believe)\b", 0.8, "cant_believe"), (r"!", 0.3, "exclaim"),
]
CUES_RX = [(re.compile(p), w, l) for p, w, l in CUES]
_MODELS = {}


def model(name, compute_type, threads):
    k = (name, compute_type, threads)
    if k not in _MODELS:
        from faster_whisper import WhisperModel
        _MODELS[k] = WhisperModel(name, device="cpu", compute_type=compute_type, cpu_threads=threads)
    return _MODELS[k]


def transcribe(x, sr, c, offset=0.0):
    m = model(c["model"], c["compute_type"], c["threads"])
    segs, _info = m.transcribe(x.astype(np.float32), language=c.get("language") or None, beam_size=c["beam_size"], word_timestamps=True,
                               vad_filter=True, condition_on_previous_text=False)
    words = []
    for s in segs:
        for w in s.words or []:
            words.append({"w": w.word.strip(), "s": round(w.start + offset, 3), "e": round(w.end + offset, 3), "p": round(w.probability, 3)})
    return words


def sentences(words, gap=0.6):
    """words -> [{s, e, text, i0, i1}] split at . ! ? or pauses >= gap."""
    out, cur = [], []
    for i, w in enumerate(words):
        if cur and w["s"] - words[i - 1]["e"] >= gap:
            out.append(cur); cur = []
        cur.append(i)
        if re.search(r"[.!?]$", w["w"]): out.append(cur); cur = []
    if cur: out.append(cur)
    return [{"s": words[g[0]]["s"], "e": words[g[-1]]["e"], "text": " ".join(words[i]["w"] for i in g), "i0": g[0], "i1": g[-1]} for g in out]


def cue_hits(text):
    t = text.lower(); return [(l, w) for rx, w, l in CUES_RX if rx.search(t)]


def run(ctx, cfg=None):
    c = dict(DEFAULT, **(cfg or {}))
    try: wav = ctx.audio()
    except Exception as ex: return {"candidates": [], "series": {}, "info": {"skipped": f"no audio: {str(ex)[:200]}"}}
    x, sr = read_wav(wav)
    if c["scope"] == "around" and ctx.prior:
        wins = sorted((max(0, p["peak_s"] - ctx.t0 - c["around_s"]), min(len(x) / sr, p["peak_s"] - ctx.t0 + c["around_s"])) for p in ctx.prior)
        merged = []
        for a, b in wins:
            if merged and a <= merged[-1][1]: merged[-1][1] = max(merged[-1][1], b)
            else: merged.append([a, b])
        words = []
        for a, b in merged: words += transcribe(x[int(a * sr):int(b * sr)], sr, c, offset=a)
        covered = sum(b - a for a, b in merged)
    else:
        words = transcribe(x, sr, c); covered = len(x) / sr
    ctx.words = [dict(w, s=round(w["s"] + ctx.t0, 3), e=round(w["e"] + ctx.t0, 3)) for w in words]      # absolute times for the combiner
    db = loudness_db(x, sr, 0.25); med = float(np.median(db)) if len(db) else -40.0
    n = int(np.ceil(len(x) / sr)) + 1; S = np.zeros(n); notes = {}
    for snt in sentences(words):
        hits = cue_hits(snt["text"])
        if not hits: continue
        q0, q1 = int(snt["s"] / 0.25), max(int(snt["s"] / 0.25) + 1, int(snt["e"] / 0.25))
        loud = float(np.max(db[q0:q1]) - med) if q1 <= len(db) and q1 > q0 else 0.0
        energy = float(np.clip(loud / 18.0, 0, 1))
        wsum = min(1.5, sum(w for _l, w in hits))
        val = min(1.0, 0.35 * wsum + 0.5 * energy + (0.15 if len(snt["text"].split()) <= 12 else 0.0))
        t = int(snt["e"])
        if t < n and val > S[t]: S[t] = val; notes[t] = (snt, hits, loud)
    Ssm = smooth(S, 1)
    out = []
    for i in peaks(S, c["thr"], c["gap_s"]):
        snt, hits, loud = notes[i]
        out.append(cand("speech", "punchline", ctx.t0 + snt["e"], float(S[i]), ctx.t0 + snt["s"], ctx.t0 + snt["e"],
                        why=f"said \"{snt['text'][:90]}\" ({', '.join(l for l, _w in hits)}; {loud:+.0f} dB vs median)",
                        speech_cue=float(sum(w for _l, w in hits)), speech_loud_db=loud, text=snt["text"][:200]))
    return {"candidates": out, "series": {"speech_cue": np.clip(Ssm, 0, 1).round(3).tolist()},
            "info": {"model": f"faster-whisper {c['model']} {c['compute_type']}", "words": len(words), "seconds_transcribed": round(covered, 1), "scope": c["scope"]}}
