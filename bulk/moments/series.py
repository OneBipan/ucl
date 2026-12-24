"""Inputs -> one per-second strength series (0..1) per moment signal. Pure functions, stdlib only, no network.

Inputs (a directory written by bulk/moments/collect.py, or test fixtures), every file optional:
  info.json       {"duration", "platform", "heatmap": [{start_time, end_time, value}], "chapters": [{start_time, end_time, title}],
                   "description": str, "comments": [{"text", "like_count"}]}   (a slim copy of yt-dlp metadata)
  chat.json       [[t_s, text], ...]               chat replay (bulk.signals parsers)
  clip_spans.json [[start, end, views], ...]       viewer clips (bulk.signals twitch_clip_spans / kick_clip_spans)
  captions.json3 | captions.vtt | words.json       platform captions (YouTube json3 / WebVTT) or [{w, s, e}]
  audio_db.json   [dBFS per second]                audio-only loudness (collect.py audio_db)
build_all(inputs, dur, msp, cfg) -> ({signal: series}, {signal: reason}) for the switched-on signals; a signal without
its input is skipped with the reason (never an error)."""
import html, json, math, os, re

from ..util import robust_z, smooth, find_ts, parse_ts, load_json
from .. import signals as SG
from .. import discover as D


def _n(dur): return int(math.ceil(dur)) + 1


def _norm_max(s):
    m = max(s) if s else 0
    return [0.0] * len(s) if m <= 1e-12 else [x / m for x in s]


def _bumps(points, n, spread):
    """[(t, weight)] -> per-second triangular bumps of half-width `spread` s, summed."""
    S = [0.0] * n; spread = max(0.0, float(spread))
    for t, w in points:
        lo, hi = int(max(0, math.floor(t - spread))), int(min(n - 1, math.ceil(t + spread)))
        for i in range(lo, hi + 1):
            d = abs(i - t); S[i] += w * (1.0 - d / (spread + 1.0)) if d <= spread + 1e-9 else 0.0
    return S


# ---------------------------------------------------------------- caption parsers
_TAG = re.compile(r"<[^>]+>")
_VTT_TIME = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})")
_INLINE = re.compile(r"<((?:\d+:)?\d{1,2}:\d{2}[.,]\d{3})>")


def _vtt_s(m):
    h, mi, s, ms = m.groups()
    return int(h or 0) * 3600 + int(mi) * 60 + int(s) + int(ms) / 1000


def parse_vtt(text):
    """WebVTT -> words [{w, s, e}]. YouTube auto captions (inline <hh:mm:ss.mmm> word timings, each line repeated in the
    next cue) keep one copy of each word; plain cues spread their words evenly over the cue."""
    words, seen_lines = [], set()
    raw = text.replace("\r", "").split("\n"); cues = []         # cue = (timing line, text lines); YouTube puts a " " line inside cues
    for i, ln in enumerate(raw):
        if "-->" in ln: cues.append((ln, []))
        elif cues and ln.strip() and not (i + 1 < len(raw) and "-->" in raw[i + 1]):     # a line right before a timing line is a cue id
            cues[-1][1].append(ln)
    for tline, lines in cues:
        if len(_VTT_TIME.findall(tline)) < 2: continue
        a = _vtt_s(_VTT_TIME.search(tline)); e = _vtt_s(list(_VTT_TIME.finditer(tline))[1])
        for ln in lines:
            if _INLINE.search(ln):                      # word-timed line: first word at cue start, then each <t> word
                parts = _INLINE.split(ln); t = a; cur = []
                toks = [(a, parts[0])] + [(_vtt_s(_VTT_TIME.match(parts[i])), parts[i + 1]) for i in range(1, len(parts) - 1, 2)]
                for k, (t0, chunk) in enumerate(toks):
                    t1 = toks[k + 1][0] if k + 1 < len(toks) else e
                    for w in html.unescape(_TAG.sub("", chunk)).split():
                        cur.append({"w": w, "s": round(t0, 3), "e": round(max(t1, t0 + 0.05), 3)})
                words += cur; seen_lines.add(html.unescape(_TAG.sub("", ln)).strip())
                continue
            clean = html.unescape(_TAG.sub("", ln)).strip()
            if not clean or clean in seen_lines: continue      # rolling caption repeat
            seen_lines.add(clean)
            toks = clean.split(); step = (e - a) / max(1, len(toks))
            words += [{"w": w, "s": round(a + i * step, 3), "e": round(a + (i + 1) * step, 3)} for i, w in enumerate(toks)]
    words.sort(key=lambda w: w["s"])
    return words


def parse_json3(js):
    """YouTube json3 captions -> words [{w, s, e}] (segment offsets when given, else spread over the event)."""
    out = []
    for ev in (js or {}).get("events") or []:
        segs = ev.get("segs") or []
        if not segs: continue
        a = ev.get("tStartMs", 0) / 1000; d = ev.get("dDurationMs", 0) / 1000
        toks = []
        for sg in segs:
            txt = (sg.get("utf8") or "").replace("\n", " ")
            for w in txt.split(): toks.append((a + sg.get("tOffsetMs", 0) / 1000 if "tOffsetMs" in sg else None, w))
        if not toks: continue
        for i, (t, w) in enumerate(toks):
            s = t if t is not None else a + d * i / len(toks)
            nxt = toks[i + 1][0] if i + 1 < len(toks) and toks[i + 1][0] is not None else s + max(0.2, d / len(toks))
            out.append({"w": w, "s": round(s, 3), "e": round(max(nxt, s + 0.05), 3)})
    out.sort(key=lambda w: w["s"])
    return out


def load_words(inputs):
    p = lambda f: os.path.join(inputs, f)
    if os.path.exists(p("words.json")):
        w = load_json(p("words.json"), []); return (w.get("words", []) if isinstance(w, dict) else w), "words.json"
    if os.path.exists(p("captions.json3")): return parse_json3(load_json(p("captions.json3"), {})), "captions.json3"
    if os.path.exists(p("captions.vtt")):
        with open(p("captions.vtt"), encoding="utf-8") as f: return parse_vtt(f.read()), "captions.vtt"
    return None, "no captions / words file"


# ---------------------------------------------------------------- description / comment timestamps
_LINE_TS = re.compile(r"^\s*[\[(]?((?:\d{1,2}:)?\d{1,2}:\d{2})[\])]?\s*[-:|.)]*\s*(.*)$")


def description_chapters(desc):
    """YouTube's own rule: a description chapter list = >= 3 lines that start with a timestamp, the first at 0:00, rising.
    -> ([(t, title)], [loose timestamps elsewhere in the description])."""
    rows, loose = [], []
    for ln in (desc or "").splitlines():
        m = _LINE_TS.match(ln)
        if m and parse_ts(m.group(1)) is not None: rows.append((parse_ts(m.group(1)), m.group(2).strip()))
        else: loose += find_ts(ln)
    chap = rows if len(rows) >= 3 and rows[0][0] == 0 and all(b[0] > a[0] for a, b in zip(rows, rows[1:])) else []
    if not chap: loose += [t for t, _ in rows]
    return chap, loose


def comment_points(comments, dur, max_comments=400):
    """Comments -> [(t, weight)]: each comment counts once per distinct time it names (<= dur), weight
    1 + 0.5 * log10(1 + likes); comments after max_comments are ignored."""
    out = []
    for c in (comments or [])[:max_comments]:
        txt = c.get("text") if isinstance(c, dict) else str(c)
        likes = (c.get("like_count") or 0) if isinstance(c, dict) else 0
        for t in sorted(set(find_ts(txt))):
            if 0 <= t <= dur: out.append((float(t), 1.0 + 0.5 * math.log10(1 + max(0, likes))))
    return out


# ---------------------------------------------------------------- per-signal builders: (inputs, dur, sig_cfg, cfg) -> (series | None, reason)
def b_viewer_clips(I, dur, c, cfg):
    spans = I.get("clip_spans")
    if not spans: return None, "no viewer clips (clip_spans.json missing or empty)"
    return _norm_max(SG.spans_series([tuple(x) for x in spans], dur)), f"{len(spans)} viewer clips"


def b_youtube_heatmap(I, dur, c, cfg):
    hm = (I.get("info") or {}).get("heatmap") or []
    if not hm: return None, "no Most replayed heatmap in the metadata"
    n = _n(dur); S = [0.0] * n
    for h in hm:
        for t in range(max(0, int(h["start_time"])), min(n, int(math.ceil(h["end_time"])))): S[t] = max(S[t], float(h["value"]))
    v = sorted(S); q = v[min(len(v) - 1, int(len(v) * (1 - float(c.get("top_share", 0.25)))))]; top = v[-1]
    if top - q <= 1e-9: return [0.0] * n, f"{len(hm)} heat segments, flat"
    return [max(0.0, (x - q) / (top - q)) for x in S], f"{len(hm)} heat segments, top {c.get('top_share', 0.25):g} kept"


def b_chat_velocity(I, dur, c, cfg):
    msgs = I.get("chat")
    if not msgs: return None, "no chat replay (chat.json missing or empty)"
    C = SG.chat_series([tuple(m) for m in msgs], dur)["chat_msgs"]
    C = D.chat_lagged(C, int(c.get("lag_s", 6)))
    return [z / 4.0 for z in robust_z(smooth(C, 2))], f"{len(msgs)} chat messages, lag {int(c.get('lag_s', 6))} s"


def b_comment_timestamps(I, dur, c, cfg):
    info = I.get("info") or {}
    pts = comment_points(info.get("comments"), dur, int(c.get("max_comments", 400)))
    _, loose = description_chapters(info.get("description"))
    pts += [(float(t), 1.0) for t in loose if 0 <= t <= dur]
    if not pts: return None, "no timestamps in comments / description"
    return _norm_max(_bumps(pts, _n(dur), c.get("spread_s", 8))), f"{len(pts)} timestamp mentions"


def b_chapters(I, dur, c, cfg):
    info = I.get("info") or {}
    ch = [(float(x["start_time"]), x.get("title", "")) for x in info.get("chapters") or [] if x.get("start_time") is not None]
    if not ch: ch, _ = description_chapters(info.get("description"))
    ch = [(t, n) for t, n in ch if 0 < t <= dur]          # 0:00 is the stream start, not a moment
    if not ch: return None, "no chapters"
    return _norm_max(_bumps([(t, 1.0) for t, _ in ch], _n(dur), c.get("spread_s", 6))), f"{len(ch)} chapter starts"


def b_transcript_keywords(I, dur, c, cfg):
    words = I.get("words")
    if not words: return None, I.get("words_why") or "no captions"
    dc = {"cue_weights": D.DEFAULT["cue_weights"], "extra_cues": (cfg.get("discovery") or {}).get("extra_cues") or {}}
    ser, hits = D.cue_series(words, _n(dur), dc)
    I["_cue_hits"] = hits
    return [min(4.0, 5 * x) / 4.0 for x in smooth(ser, 2)], f"{len(words)} caption words ({I.get('words_why')}), {sum(len(v) for v in hits.values())} cue hits"


def b_audio_energy(I, dur, c, cfg):
    a = I.get("audio_db")
    if not a: return None, "no audio-only loudness (audio_db.json missing; signal is off by default)"
    s = (list(a) + [None] * _n(dur))[:_n(dur)]
    return [z / 4.0 for z in robust_z(s)], f"{sum(1 for x in a if x is not None)} s of audio loudness"


BUILDERS = {"viewer_clips": b_viewer_clips, "youtube_heatmap": b_youtube_heatmap, "chat_velocity": b_chat_velocity,
            "comment_timestamps": b_comment_timestamps, "chapters": b_chapters, "transcript_keywords": b_transcript_keywords,
            "audio_energy": b_audio_energy}


def load_inputs(inputs):
    p = lambda f: os.path.join(inputs, f)
    I = {"info": load_json(p("info.json"), {}) or {}, "chat": load_json(p("chat.json"), []), "clip_spans": load_json(p("clip_spans.json"), []),
         "audio_db": load_json(p("audio_db.json"), None)}
    I["words"], I["words_why"] = load_words(inputs)
    I["collect"] = load_json(p("collect.json"), {}) or {}
    return I


def build_all(I, dur, msp, cfg):
    """msp = spec `moments`; cfg = the whole resolved spec. -> (series, reasons, off) for every signal in SIGNALS order."""
    series, why, off = {}, {}, []
    sigs = msp.get("signals") or {}
    for name, fn in BUILDERS.items():
        c = sigs.get(name) or {}
        if not c.get("enabled") or float(c.get("weight", 0)) <= 0: off.append(name); continue
        s, r = fn(I, dur, c, cfg)
        why[name] = r
        if s is not None: series[name] = [max(0.0, min(1.0, float(x))) for x in (list(s) + [0.0] * _n(dur))[:_n(dur)]]
    return series, why, off
