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
           "language": "en", "agree_lag_s": [-2, 12], "agree_w": 0.3}
# Agreement: a line the audience reacts to. After each sentence, the strongest of the earlier finders' curves (chat burst,
# chat laugh density, laughter / cheer tags) within agree_lag_s of its end. Chat lags speech by seconds; tags are near.
AGREE_SERIES = ("chat_heat", "chat_laugh", "tag_laugh", "tag_cheer")
CUES = [  # (regex on lowercase text, weight, label)
    (r"\b((oh )?my (god|gosh)|omg)\b", 1.0, "omg"), (r"\bno way\b", 1.0, "no_way"), (r"\bwhat the (hell|heck|fuck|f)\b", 1.0, "wtf"),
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
    try: segs = ctx.audio_segments(c["scope"], c["around_s"])
    except Exception as ex: return {"candidates": [], "series": {}, "info": {"skipped": f"no audio: {str(ex)[:200]}"}}
    ctx.speech_segs = list(segs)                  # voice_gate embeds sentences from the same audio
    words, covered, chunks = [], 0.0, []
    for off, wav in segs:                         # words in seconds from ctx.t0
        x, sr = read_wav(wav); covered += len(x) / sr; rel = off - ctx.t0
        words += transcribe(x, sr, c, offset=rel); chunks.append((rel, x, sr))
    ctx.words = [dict(w, s=round(w["s"] + ctx.t0, 3), e=round(w["e"] + ctx.t0, 3)) for w in words]      # absolute times for the combiner
    n = int(np.ceil(ctx.dur)) + 1; S = np.zeros(n); notes = {}
    db = np.full(int(n / 0.25) + 4, np.nan)
    for rel, x, sr in chunks:
        d = loudness_db(x, sr, 0.25); i0 = int(max(0, rel) / 0.25); L = max(0, min(len(d), len(db) - i0)); db[i0:i0 + L] = d[:L]
    med = float(np.nanmedian(db)) if np.isfinite(db).any() else -40.0
    db = np.nan_to_num(db, nan=med)
    ser = {k: np.asarray(ctx.series[k], float) for k in AGREE_SERIES if k in (getattr(ctx, "series", None) or {})}
    lo, hi = c["agree_lag_s"]

    def agree(t_end):
        best, src = 0.0, None
        for k, v in ser.items():
            a, b = max(0, int(t_end + lo)), min(len(v), int(t_end + hi) + 1)
            m = float(v[a:b].max()) if b > a else 0.0
            if k.startswith("tag_"): m = min(1.0, m / 0.3)              # tag probabilities: 0.3 is already a clear laugh
            if m > best: best, src = m, k
        return best, src

    for snt in sentences(words):
        hits = cue_hits(snt["text"])
        ag, ag_src = agree(snt["e"])
        if not hits and ag < 0.25: continue
        q0, q1 = int(snt["s"] / 0.25), max(int(snt["s"] / 0.25) + 1, int(snt["e"] / 0.25))
        loud = float(np.max(db[q0:q1]) - med) if q1 <= len(db) and q1 > q0 else 0.0
        energy = float(np.clip(loud / 18.0, 0, 1))
        wsum = min(1.5, sum(w for _l, w in hits))
        val = min(1.0, 0.35 * wsum + 0.45 * energy + (0.1 if len(snt["text"].split()) <= 12 else 0.0) + c["agree_w"] * ag)
        t = int(snt["e"])
        if t < n and val > S[t]: S[t] = val; notes[t] = (snt, hits, loud, ag, ag_src)
    Ssm = smooth(S, 1)
    out = []
    for i in peaks(S, c["thr"], c["gap_s"]):
        snt, hits, loud, ag, ag_src = notes[i]
        lab = ", ".join(l for l, _w in hits) or "no cue"
        out.append(cand("speech", "punchline", ctx.t0 + snt["e"], float(S[i]), ctx.t0 + snt["s"], ctx.t0 + snt["e"],
                        why=f"said \"{snt['text'][:90]}\" ({lab}; {loud:+.0f} dB vs median" + (f"; {ag_src} {ag:.2f} after)" if ag_src and ag >= 0.1 else ")"),
                        speech_cue=float(sum(w for _l, w in hits)), speech_loud_db=loud, speech_agree=round(ag, 3), speech_agree_src=ag_src or "",
                        text=snt["text"][:200]))
    return {"candidates": out, "series": {"speech_cue": np.clip(Ssm, 0, 1).round(3).tolist()},
            "info": {"model": f"faster-whisper {c['model']} {c['compute_type']}", "words": len(words), "seconds_transcribed": round(covered, 1), "scope": c["scope"]}}
