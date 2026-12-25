#!/usr/bin/env python3
"""Payoff-aware clip endings (spec cuts.ending; docs/CAMPAIGN_SPEC.md 'Endings'). Stdlib only.

1. End-point search (choose / apply_to_clip): around the planned end (-max_trim_s .. +max_extend_s) every word boundary
   is a candidate cut. Score (weights in W):
     + complete sentence: sentence-final punctuation and / or a prosody gap >= sentence_gap_s to the next word
     + payoff right after the last sentence: a short reaction utterance (reaction words / phrases of the lexicon, e.g.
       "bro", "no way") or, when the per-second audio series is given (plan stage: signals.json), a loud / laughter burst
       without words in the pause; the reaction is kept, up to reaction_max_s
     + a conclusion phrase in the last sentence
     + a long pause after (>= long_pause_s, or no more speech)
     - a dangling last word (conjunction, preposition, article, filler, auxiliary) or phrase ("you know"), even when the
       ASR put a full stop after it ("into.")
     - extending into a new topic / setup ("so anyway", "okay so", "let's", ...) or past a pause >= topic_gap_s
     - the next word continues the thought ("because", "so", ...) with no long pause
     - distance from the planned end (small changes win ties)
   A cut never sits inside a word (candidates are word ends). The best candidate must fit cuts.max_len (tail included);
   if it does not, the start is trimmed to a later clean sentence start inside the first beat (trim_start), else the best
   candidate that fits is used and the ending is flagged for REVIEW ('limited_by_max_len').
2. Tail: the cut is the end of the last word (or reaction) + tail_s, shortened so it stops >= guard_s before the next word
   (never the first phoneme of the next speech). The renderer adds the audio fade (audio_fade_s) and, for style fade or
   video_fade_s > 0, a video fade (render_bridge: add_fades). Style loop: shrink_plan_end to an end frame that looks like
   the first frame (loop_pick), else clean (noted).
Rows written here carry times, scores and word classes only, never words (public log rule; the encrypted plans keep text).
"""
import json, os, re

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "presets")

DEFAULTS = {"enabled": False, "style": "clean", "max_extend_s": 8.0, "max_trim_s": 3.0, "tail_s": 0.5, "min_tail_s": 0.12,
            "guard_s": 0.08, "audio_fade_s": 0.25, "video_fade_s": 0.0, "reaction_max_s": 2.5, "sentence_gap_s": 0.35,
            "long_pause_s": 0.6, "topic_gap_s": 1.2, "trim_start": True, "loop_min_sim": 0.9}
STYLE_FADE_VIDEO_S = 0.35            # style 'fade' with video_fade_s 0 uses this video fade
LOOP_DECLICK_S = 0.04                # style 'loop': audio fade only long enough to avoid a click
W = {"punct": 2.0, "gap": 1.5, "both": 2.5, "dangling": -3.5, "incomplete": -3.0, "reaction": 1.5, "conclusion": 1.0, "pause": 1.0,
     "new_topic": -2.5, "topic_gap": -2.0, "continuer": -1.5, "short_tail": -1.5, "per_s": -0.12, "trim_start": -0.3}
END_PUNCT = re.compile(r"[.!?][\"')\]]*$")


def params(spec):
    p = dict(DEFAULTS); p.update(((spec or {}).get("cuts") or {}).get("ending") or {}); return p


def lexicon(campaign="_default", root=ROOT):
    def ld(c):
        try:
            with open(os.path.join(root, c, "endings.json"), encoding="utf-8") as f: return json.load(f)
        except FileNotFoundError: return {}
    d = ld("_default"); c = ld(campaign) if campaign and campaign != "_default" else {}
    keys = ("dangling_last", "dangling_phrases", "reaction_words", "reaction_phrases", "conclusion_phrases", "new_topic_starts", "continuers")
    out = {k: [str(x).lower() for x in (d.get(k) or []) + (c.get("extra_" + k) or [])] for k in keys}
    for k in c.get("remove_dangling_last") or []:
        if k in out["dangling_last"]: out["dangling_last"].remove(k)
    out["_sets"] = {k: set(out[k]) for k in ("dangling_last", "reaction_words", "continuers")}
    return out


def bare(w): return re.sub(r"[^a-z0-9']", "", str(w).lower().replace("\u2019", "'"))


def _phrase(ws, i, n): return " ".join(bare(w["w"]) for w in ws[max(0, i - n + 1):i + 1])


def _starts_with(ws, i, phrases):
    """words ws[i:] start with one of the phrases"""
    head = " ".join(bare(w["w"]) for w in ws[i:i + 4])
    return any(head == p or head.startswith(p + " ") for p in phrases)


def word_class(w, lex):
    """'dangling' / 'reaction' / 'continuer' / 'word' (used in public rows instead of the word itself)."""
    b = bare(w)
    if b in lex["_sets"]["dangling_last"]: return "dangling"
    if b in lex["_sets"]["reaction_words"]: return "reaction"
    return "word"


def dangling(ws, i, lex):
    if bare(ws[i]["w"]) in lex["_sets"]["dangling_last"]: return "last word"
    for p in lex["dangling_phrases"]:
        n = len(p.split())
        if _phrase(ws, i, n) == p: return "last phrase"
    return ""


def _sentence_start(ws, i, gap_s):
    """index of the first word of the sentence that ends at ws[i]"""
    j = i
    while j > 0 and not END_PUNCT.search(ws[j - 1]["w"].strip()) and ws[j]["s"] - ws[j - 1]["e"] < gap_s: j -= 1
    return j


def _reaction_after(ws, i, P, lex, audio=None):
    """Reaction right after ws[i]: ('words', end_s, n) for a short utterance of reaction words starting within
    long_pause_s*2 and ending within reaction_max_s; ('audio', end_s, 0) for a loud / laugh burst without words in the
    pause (per-second series); None otherwise."""
    e = ws[i]["e"]; lim = e + P["reaction_max_s"]; j = i + 1; toks = []
    if j < len(ws) and ws[j]["s"] - e <= 2 * P["long_pause_s"]:
        while j < len(ws) and ws[j]["e"] <= lim and len(toks) < 5:
            if toks and ws[j]["s"] - ws[j - 1]["e"] > P["long_pause_s"]: break
            toks.append(j)
            if END_PUNCT.search(ws[j]["w"].strip()): break
            j += 1
        if toks:
            text = " ".join(bare(ws[k]["w"]) for k in toks)
            hit = sum(1 for k in toks if bare(ws[k]["w"]) in lex["_sets"]["reaction_words"])
            phr = any(p in text for p in lex["reaction_phrases"])
            nxt = ws[toks[-1] + 1] if toks[-1] + 1 < len(ws) else None
            closed = nxt is None or nxt["s"] - ws[toks[-1]]["e"] >= P["sentence_gap_s"] or END_PUNCT.search(ws[toks[-1]]["w"].strip())
            if closed and (phr or hit / len(toks) >= 0.6):
                return ("words", ws[toks[-1]]["e"], len(toks))
    if audio and audio.get("db"):
        db = audio["db"]; lg = audio.get("laugh") or []
        v = sorted(x for x in db if x is not None and x > -200); med = v[len(v) // 2] if v else -30
        nxt = ws[i + 1]["s"] if i + 1 < len(ws) else lim + 1
        stop = min(lim, nxt - P["guard_s"])
        if stop - e >= P["sentence_gap_s"]:
            loud = lambda t: (0 <= t < len(db) and db[t] is not None and db[t] >= med - 6) or (0 <= t < len(lg) and (lg[t] or 0) >= 0.5)
            t, end = int(e + 0.1), None
            while t < stop:
                if loud(t): end = min(stop, t + 1.0)
                elif end is not None: break
                t += 1
            if end is not None and end - e >= 0.4: return ("audio", round(end, 2), 0)
    return None


def candidates(ws, s0, e0, P, lex, max_len=None, clip_len=None, min_len=None, audio=None):
    """Score every word end in [e0 - max_trim_s, e0 + max_extend_s] (ws sorted, source clock; s0/e0 = clip start / end;
    clip_len = current edited length). -> list of dicts (times, score, classes, reasons), best first."""
    out = []
    lo, hi = e0 - P["max_trim_s"], e0 + P["max_extend_s"]
    last_in = max((k for k, w in enumerate(ws) if w["s"] >= s0 - 0.05 and w["e"] <= e0 + 0.05), default=None)
    for i, w in enumerate(ws):
        if w["s"] < s0 - 0.05 or not (lo - 1e-6 <= w["e"] <= hi + 1e-6): continue
        nxt = ws[i + 1] if i + 1 < len(ws) else None
        gap = (nxt["s"] - w["e"]) if nxt else 99.0
        punct = bool(END_PUNCT.search(w["w"].strip())); pg = gap >= P["sentence_gap_s"]
        sc, why = 0.0, []
        if punct and pg: sc += W["both"]; why.append("sentence end (punctuation + pause)")
        elif punct: sc += W["punct"]; why.append("sentence end (punctuation)")
        elif pg: sc += W["gap"]; why.append(f"sentence end (pause {gap:.2f} s)")
        else: sc += W["incomplete"]; why.append("no sentence end")
        dg = dangling(ws, i, lex)
        if dg: sc += W["dangling"]; why.append(f"dangling {dg}")
        rx = _reaction_after(ws, i, P, lex, audio) if (punct or pg) and not dg else None
        end_word = w["e"]
        if rx:
            sc += W["reaction"]; end_word = rx[1]; why.append(f"reaction kept ({rx[0]}, {rx[1] - w['e']:.2f} s)")
            j = i + rx[2]; nxt = ws[j + 1] if j + 1 < len(ws) else None
            gap = (nxt["s"] - end_word) if nxt else 99.0
        j0 = _sentence_start(ws, i, P["sentence_gap_s"])
        sent = " ".join(bare(x["w"]) for x in ws[j0:i + 1])
        if any(p in sent for p in lex["conclusion_phrases"]): sc += W["conclusion"]; why.append("conclusion phrase")
        if gap >= P["long_pause_s"]: sc += W["pause"]; why.append(f"long pause after ({min(gap, 9.99):.2f} s)")
        if nxt and gap < P["long_pause_s"] and bare(nxt["w"]) in lex["_sets"]["continuers"]: sc += W["continuer"]; why.append("next word continues the thought")
        # extension past the planned end: no new topic / setup, no long pause inside
        if last_in is not None and i > last_in:
            for k in range(last_in + 1, i + 1):
                prev_end = ws[k - 1]["e"]
                new_sent = END_PUNCT.search(ws[k - 1]["w"].strip()) or ws[k]["s"] - prev_end >= P["sentence_gap_s"] or k == last_in + 1
                if new_sent and _starts_with(ws, k, lex["new_topic_starts"]): sc += W["new_topic"]; why.append("extends into a new topic / setup"); break
            if any(ws[k]["s"] - ws[k - 1]["e"] >= P["topic_gap_s"] for k in range(last_in + 1, i + 1)):
                sc += W["topic_gap"]; why.append(f"extends past a pause >= {P['topic_gap_s']} s")
        # tail: stop >= guard_s before the next word
        room = (nxt["s"] - P["guard_s"] - end_word) if nxt else P["tail_s"]
        tail = round(max(0.0, min(P["tail_s"], room)), 3)
        if tail < P["min_tail_s"]: sc += W["short_tail"]; why.append(f"tail {tail:.2f} s < {P['min_tail_s']} s (next speech close)")
        cut = round(end_word + tail, 3)
        sc += W["per_s"] * abs(cut - e0)
        c = {"i": i, "word_end": round(w["e"], 3), "end_word": round(end_word, 3), "cut": cut, "tail": tail,
             "gap_next": round(min(gap, 99.0), 3), "score": round(sc, 3), "why": why, "reaction": (rx[0], round(rx[1] - w["e"], 2)) if rx else None,
             "last_class": word_class(w["w"], lex), "complete": (punct or pg) and not dg, "delta": round(cut - e0, 3)}
        if clip_len is not None:
            c["len"] = round(clip_len + (cut - e0), 3)
            if min_len and c["len"] < min_len and cut < e0: continue          # never trim a clip below min_len
        out.append(c)
    out.sort(key=lambda c: (-c["score"], abs(c["delta"])))
    return out


def _clean_start(ws, s_lo, s_hi, gap_s):
    """first sentence start in [s_lo, s_hi]: the word after sentence-final punctuation or a pause >= gap_s"""
    for k, w in enumerate(ws):
        if w["s"] < s_lo or w["s"] > s_hi or k == 0: continue
        if END_PUNCT.search(ws[k - 1]["w"].strip()) or w["s"] - ws[k - 1]["e"] >= gap_s: return k
    return None


def _span(x):
    a, b = str(x).split("-", 1) if not isinstance(x, list) else x
    return float(a), float(b)


def apply_to_clip(clip, words, spec, lex, max_len=None, min_len=None, audio=None):
    """Edit clip['beats'] in place to the chosen ending. -> row (no text): {status, old_end, new_end, cut, tail, score,
    reaction, trim_start, review[], top[]}. status: off | no_words | moved | kept"""
    P = params(spec)
    if not P.get("enabled"): return {"status": "off"}
    beats = clip.get("beats") or []
    if not beats or not words: return {"status": "no_words"}
    ws = sorted(words, key=lambda w: w["s"])
    sp = lambda b: _span(b["span"])
    cuts = (spec or {}).get("cuts") or {}
    max_len = float(max_len if max_len is not None else cuts.get("max_len", 60)); min_len = float(min_len if min_len is not None else cuts.get("min_len", 0))
    last = max(beats, key=lambda b: sp(b)[1]); first = min(beats, key=lambda b: sp(b)[0])
    s0, e0 = sp(first)[0], sp(last)[1]; L = sum(sp(b)[1] - sp(b)[0] for b in beats)
    straddle = any(w["s"] + 0.02 < e0 < w["e"] - 0.02 for w in ws)
    C = candidates(ws, s0, e0, P, lex, max_len, L, min_len, audio)
    row = {"status": "kept", "old_end": round(e0, 3), "new_end": round(e0, 3), "old_cut_inside_word": straddle, "review": [],
           "top": [{k: c[k] for k in ("cut", "score", "tail", "last_class", "complete")} for c in C[:5]], "trim_start": None}
    if not C: row["review"].append("no word end near the planned end"); return row
    best = C[0]; pick = best
    if best["len"] > max_len + 1e-6:
        over = best["len"] - max_len; fs, fe = sp(first)
        k = _clean_start(ws, fs + over, fe - 1.0, P["sentence_gap_s"]) if P.get("trim_start", True) else None
        if k is not None:
            new_s = round(max(fs, ws[k]["s"] - 0.05), 3)
            if new_s - fs >= over - 1e-6:
                row["trim_start"] = {"old": round(fs, 3), "new": new_s}
                first["span"] = f"{new_s:.2f}-{fe:.2f}"
                pick = dict(best, score=round(best["score"] + W["trim_start"], 3))
            else: k = None
        if k is None:
            fit = [c for c in C if c["len"] <= max_len + 1e-6]
            pick = fit[0] if fit else None
            row["review"].append("limited_by_max_len: the best ending makes the clip longer than cuts.max_len and the start has no clean sentence start to trim")
            if pick is None: return row
    ls, _ = sp(last)
    last["span"] = f"{ls:.2f}-{pick['cut']:.2f}"
    if not pick["complete"]: row["review"].append("no complete sentence end within the search window")
    if pick["tail"] < P["min_tail_s"]: row["review"].append("tail shorter than min_tail_s (next speech close)")
    row.update(status="moved" if abs(pick["cut"] - e0) > 0.005 or row["trim_start"] else "kept", new_end=pick["cut"], cut=pick["cut"],
               last_word_end=pick["end_word"], tail=pick["tail"], score=pick["score"], reaction=pick["reaction"], last_class=pick["last_class"],
               complete=pick["complete"], why=pick["why"], delta=pick["delta"], gap_next=pick["gap_next"])
    return row


# ------------------------------------------------------------------ render side (plan dicts of the engine, render_bridge)
def render_cfg(spec):
    """-> {'enabled', 'style', 'audio_fade_s', 'video_fade_s'} the renderer applies (style rules in the module doc)."""
    P = params(spec)
    if not P.get("enabled"): return {"enabled": False}
    st = P.get("style", "clean"); af = float(P["audio_fade_s"]); vf = float(P["video_fade_s"])
    if st == "fade" and vf <= 0: vf = STYLE_FADE_VIDEO_S
    if st == "loop": af, vf = min(af, LOOP_DECLICK_S) if af > 0 else LOOP_DECLICK_S, 0.0
    return {"enabled": True, "style": st, "audio_fade_s": round(af, 3), "video_fade_s": round(vf, 3)}


def add_fades(cmd, D, audio_fade_s, video_fade_s):
    """engine ffmpeg argv (editplan.build_ffmpeg) -> same argv with afade before the final [ao] label and fade before
    [vo]. -> (cmd, report). Raises ValueError when the labels are not where expected (caller records 'not applied')."""
    cmd = list(cmd); i = cmd.index("-filter_complex"); fc = cmd[i + 1]; rep = {}
    if audio_fade_s > 0:
        k = fc.rfind("[ao]")
        if k < 0 or not (k + 4 == len(fc) or fc[k + 4] == ";"): raise ValueError("final audio label [ao] not found")
        f = f",afade=t=out:st={max(0.0, D - audio_fade_s):.3f}:d={audio_fade_s:.3f}"
        fc = fc[:k] + f + fc[k:]; rep["afade"] = f[1:]
    if video_fade_s > 0:
        k = fc.rfind("null[vo]")
        if k < 0: raise ValueError("final video label null[vo] not found")
        f = f",fade=t=out:st={max(0.0, D - video_fade_s):.3f}:d={video_fade_s:.3f}"
        fc = fc[:k + 4] + f + fc[k + 4:]; rep["vfade"] = f[1:]
    cmd[i + 1] = fc
    return cmd, rep


def last_word_out(plan, words):
    """-> (last word end, next word start) on the output clock (None when unknown), from the plan's last beat and the
    clip's local words (sub-job clock, same as the plan's beats)."""
    beats = (plan.get("director") or {}).get("beats") or []
    if not beats or not words: return None, None
    b = max(beats, key=lambda x: x.get("at") or 0)
    inside = [w for w in words if b["s"] - 0.05 <= w["s"] and w["e"] <= b["e"] + 0.05]
    nxt = next((w for w in sorted(words, key=lambda w: w["s"]) if w["s"] >= b["e"] - 0.02 and (not inside or w is not inside[-1])), None)
    at = float(b.get("at") or 0)
    lw = round(at + inside[-1]["e"] - b["s"], 3) if inside else None
    nx = round(at + nxt["s"] - b["s"], 3) if nxt else None
    return lw, nx


def shrink_plan_end(plan, new_D):
    """Cut the plan's end back to new_D s (output clock): video / audio clips, duration, director beats, graphics,
    captions words, sfx, window segments. Only shrinks. -> seconds removed."""
    D = float(plan.get("duration") or 0)
    if not D or new_D >= D - 1e-3 or new_D <= 0: return 0.0
    def cl(clips):
        out = []
        for c in clips:
            at = float(c.get("at", 0)); n = float(c["out"]) - float(c["in"])
            if at >= new_D - 1e-3: continue
            if at + n > new_D: c = dict(c, out=round(float(c["in"]) + new_D - at, 3))
            out.append(c)
        return out
    for L in plan.get("video") or []:
        L["clips"] = cl(L.get("clips") or [])
        win = (((L.get("layout") or {}).get("panel") or {}).get("win") or {})
        if win.get("segs_out"):
            win["segs_out"] = [dict(g, t1=min(g["t1"], round(new_D, 3))) for g in win["segs_out"] if g["t0"] < new_D - 1e-3]
    for A in (plan.get("audio") or {}).get("layers") or []: A["clips"] = cl(A.get("clips") or [])
    au = plan.get("audio") or {}
    au["sfx"] = [s for s in au.get("sfx") or [] if s.get("t", 0) < new_D]
    for k in ("bleeps", "mutes"):
        if au.get(k): au[k] = [[a, min(b, new_D)] for a, b in au[k] if a < new_D]
    bs = (plan.get("director") or {}).get("beats") or []
    keep = []
    for b in bs:
        at = float(b.get("at") or 0)
        if at >= new_D - 1e-3: continue
        if at + (b["e"] - b["s"]) > new_D: b = dict(b, e=round(b["s"] + new_D - at, 3))
        keep.append(b)
    if bs: plan["director"]["beats"] = keep
    gs = []
    for g in plan.get("graphics") or []:
        if g.get("t0", 0) >= new_D - 1e-3: continue
        if g.get("t1") is not None and g["t1"] > new_D: g = dict(g, t1=round(new_D, 3))
        gs.append(g)
    plan["graphics"] = gs
    cap = plan.get("captions")
    if cap and cap.get("words"):
        cap["words"] = [dict(w, e=min(w["e"], round(new_D, 3))) for w in cap["words"] if isinstance(w, dict) and w.get("s", 0) < new_D - 0.05]
    plan["duration"] = round(new_D, 3)
    return round(D - new_D, 3)


def frame_sim(a, b):
    """normalised correlation of two equal-length grey byte strings (0..1, 1 = same picture)"""
    n = min(len(a), len(b))
    if not n: return 0.0
    ma = sum(a[:n]) / n; mb = sum(b[:n]) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(a[:n], b[:n]))
    da = sum((x - ma) ** 2 for x in a[:n]) ** 0.5; db = sum((y - mb) ** 2 for y in b[:n]) ** 0.5
    if da < 1e-6 or db < 1e-6: return 1.0 if da < 1e-6 and db < 1e-6 and abs(ma - mb) < 2 else 0.0
    return max(0.0, num / (da * db))


def loop_pick(D, last_word, next_word, P, frame_at, step=1 / 15):
    """Style loop: the end time in [last_word + min_tail_s, D] (never past next_word - guard_s) whose frame is closest to
    the first frame (frame_at(t_out) -> grey bytes). -> {'end', 'sim', 'ok', 'why'}; ok False = use clean."""
    if last_word is None: return {"ok": False, "why": "loop: last word unknown; clean ending used"}
    lo = last_word + P["min_tail_s"]; hi = D if next_word is None else min(D, next_word - P["guard_s"])
    f0 = frame_at(0.0)
    if not f0 or hi <= lo: return {"ok": False, "why": "loop: no frames / no room after the last word; clean ending used"}
    best = (0.0, None); t = hi
    while t >= lo - 1e-6:
        f = frame_at(max(0.0, t - 1 / 30))
        s = frame_sim(f0, f) if f else 0.0
        if s > best[0]: best = (s, round(t, 3))
        t -= step
    ok = best[1] is not None and best[0] >= P["loop_min_sim"]
    return {"ok": ok, "end": best[1], "sim": round(best[0], 3),
            "why": (f"loop: end frame similarity {best[0]:.3f} at {best[1]} s" if ok else
                    f"loop: no end frame close to the first frame (best {best[0]:.3f} < {P['loop_min_sim']}); clean ending used")}


# ------------------------------------------------------------------ snap (cuts.ending.snap, repo renderer, before render)
SNAP_DEFAULTS = {"enabled": False, "start": True, "end": True, "max_move_s": 2.5, "quiet_db": 14.0}
START_LEAD_S = 0.06          # the clip starts at least this long before its first word


def snap_params(spec):
    p = dict(SNAP_DEFAULTS); p.update((((spec or {}).get("cuts") or {}).get("ending") or {}).get("snap") or {}); return p


def audio_env(path, a, b, rate=100):
    """Source audio a..b s -> (t0, [dBFS per 1/rate s]) or None (ffmpeg / file missing). Stdlib (array of int16)."""
    import array, math, subprocess
    if not path or not os.path.exists(path) or b <= a: return None
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, a):.3f}", "-t", f"{b - max(0.0, a):.3f}", "-i", path, "-vn", "-ac", "1",
                        "-ar", "16000", "-f", "s16le", "-"], capture_output=True)
    if r.returncode or len(r.stdout) < 3200: return None
    x = array.array("h"); x.frombytes(r.stdout[: len(r.stdout) // 2 * 2]); n = 16000 // rate; out = []
    for k in range(0, len(x) - n + 1, n):
        s = sum(v * v for v in x[k:k + n]) / n
        out.append(round(10 * math.log10(s / (32768.0 ** 2) + 1e-12), 1))
    return max(0.0, a), out


def _level(env, t0, t1):
    if not env: return None
    a, v = env; i, j = int((t0 - a) * 100), int((t1 - a) * 100) + 1
    seg = v[max(0, i):max(0, j)]
    return max(seg) if seg else None


def _speech_db(env):
    if not env: return None
    v = sorted(env[1]); return v[int(len(v) * 0.8)] if v else None


def _src_dur(path):
    import subprocess
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], capture_output=True, text=True)
        return float(r.stdout.strip())
    except Exception: return None


def end_problems(ws, cut, P):
    """-> list of reasons the clip end at source time `cut` is not clean (the ending QA rules, word-based)."""
    last = [w for w in ws if w["e"] <= cut + 0.02]; nxt = [w for w in ws if w["s"] >= cut - 0.02 and w["e"] > cut + 0.02]
    why = []
    if any(w["s"] + 0.02 < cut < w["e"] - 0.02 for w in ws): why.append("cut inside a word")
    if last and cut - last[-1]["e"] < P["min_tail_s"] - 0.005: why.append(f"tail {cut - last[-1]['e']:.2f} s < min_tail_s")
    if nxt and nxt[0]["s"] - cut < P["guard_s"] - 0.005: why.append(f"next word {nxt[0]['s'] - cut:.2f} s after the cut < guard_s")
    return why


def snap_end_cut(ws, cut, P, SP, lex, env=None, lo=None, hi=None):
    """Nearest clean end (source clock) for a cut that breaks the ending rules: a word gap that holds min_tail_s + guard_s
    after the last word, inside [lo, hi] and within max_move_s, quiet in the audio when measured (quiet_db below speech);
    sentence ends (punctuation / pause, not dangling) first, then distance. -> (new cut, row) or (None, row)."""
    sp_db = _speech_db(env); row = {"old": round(cut, 3), "problems": end_problems(ws, cut, P), "cands": 0}
    lo = cut - SP["max_move_s"] if lo is None else max(lo, cut - SP["max_move_s"]); hi = cut + SP["max_move_s"] if hi is None else min(hi, cut + SP["max_move_s"])
    C = []
    for i, w in enumerate(ws):
        nx = ws[i + 1]["s"] if i + 1 < len(ws) else w["e"] + 10.0
        a, b = w["e"] + P["min_tail_s"] + 0.01, nx - P["guard_s"] - 0.01
        if b < a or b < lo or a > hi: continue
        a, b = max(a, lo), min(b, hi)
        c = min(b, w["e"] + max(P["min_tail_s"] + 0.01, min(P["tail_s"], (nx - w["e"]) / 2)))
        c = max(a, min(b, c))
        if env:                                            # the quietest 10 ms in the allowed range, then the check
            best = None; t = a
            while t <= b + 1e-6:
                lv = _level(env, t - 0.02, t + 0.02)
                if lv is not None and (best is None or lv < best[0] - 0.5): best = (lv, t)
                t += 0.01
            if best: c = round(best[1], 3)
            lv = _level(env, c - 0.03, c + 0.03)
            if sp_db is not None and lv is not None and lv > sp_db - SP["quiet_db"]: continue
        complete = (bool(END_PUNCT.search(w["w"].strip())) or nx - w["e"] >= P["sentence_gap_s"]) and not dangling(ws, i, lex)
        C.append({"cut": round(c, 3), "complete": complete, "dist": abs(c - cut), "word_end": w["e"], "gap": round(nx - w["e"], 3)})
    row["cands"] = len(C)
    if not C: row["why"] = "no clean pause within max_move_s"; return None, row
    pick = min(C, key=lambda x: (not x["complete"], x["dist"]))
    row.update(new=pick["cut"], complete=pick["complete"], moved=round(pick["cut"] - cut, 3), gap=pick["gap"])
    return pick["cut"], row


def snap_start_cut(ws, s0, P, SP, env=None, lo=0.0, hi=None):
    """Nearest clean start (source clock): the previous word ends >= guard_s before it (no bleed in), it is in a pause
    (no word straddles it), the first word starts >= START_LEAD_S after it; sentence starts first. -> (cut, row)."""
    def bad(s):
        why = []
        if any(w["s"] + 0.02 < s < w["e"] - 0.02 for w in ws): why.append("start inside a word")
        prev = [w for w in ws if w["e"] <= s + 0.02]
        if prev and s - prev[-1]["e"] < P["guard_s"] - 0.005: why.append("previous word bleeds in")
        return why
    row = {"old": round(s0, 3), "problems": bad(s0)}
    if not row["problems"]: return None, row
    hi = s0 + SP["max_move_s"] if hi is None else min(hi, s0 + SP["max_move_s"]); lo = max(lo, s0 - SP["max_move_s"]); sp_db = _speech_db(env); C = []
    for i, w in enumerate(ws):
        pe = ws[i - 1]["e"] if i else w["s"] - 10.0
        a, b = pe + P["guard_s"] + 0.01, w["s"] - START_LEAD_S
        if b < a or b < lo or a > hi: continue
        a, b = max(a, lo), min(b, hi); c = b
        if env:
            lv = _level(env, c - 0.03, c + 0.03)
            if sp_db is not None and lv is not None and lv > sp_db - SP["quiet_db"]: continue
        sent = i == 0 or bool(END_PUNCT.search(ws[i - 1]["w"].strip())) or w["s"] - pe >= P["sentence_gap_s"]
        C.append({"cut": round(c, 3), "sentence": sent, "dist": abs(c - s0)})
    if not C: row["why"] = "no clean pause within max_move_s"; return None, row
    pick = min(C, key=lambda x: (not x["sentence"], x["dist"]))
    row.update(new=pick["cut"], moved=round(pick["cut"] - s0, 3), sentence=pick["sentence"]); return pick["cut"], row


def extend_plan_end(plan, d):
    """Lengthen the plan's end by d s (output clock) when its last clip can show more source: video / audio last clip,
    duration, last beat, whole-clip graphics, the last window segment. Never used with captions (their words would be
    missing). -> d applied."""
    D = float(plan.get("duration") or 0)
    if d <= 0: return 0.0
    for L in (plan.get("video") or [])[:1] + [A for A in (plan.get("audio") or {}).get("layers") or []]:
        cl = L.get("clips") or []
        if not cl: continue
        last = max(cl, key=lambda c: float(c["at"])); last["out"] = round(float(last["out"]) + d, 3)
    for L in plan.get("video") or []:
        win = (((L.get("layout") or {}).get("panel") or {}).get("win") or {})
        if win.get("segs_out"): win["segs_out"][-1]["t1"] = round(float(win["segs_out"][-1]["t1"]) + d, 3)
    bs = (plan.get("director") or {}).get("beats") or []
    if bs: b = max(bs, key=lambda x: x.get("at") or 0); b["e"] = round(b["e"] + d, 3)
    for g in plan.get("graphics") or []:
        if g.get("t1") is not None and abs(float(g["t1"]) - D) < 0.05: g["t1"] = round(D + d, 3)
    plan["duration"] = round(D + d, 3)
    return round(d, 3)


def shift_plan_start(plan, d):
    """Move the clip start by d s of source (d > 0 trims the opening, d < 0 shows d s more before it, when the first clip's
    source has them). Every output-clock time shifts by -d: clips, beats, graphics, caption words, sfx, mutes / bleeps,
    window segments and keys, cam keys. -> d applied (0 when impossible)."""
    V = plan.get("video") or []
    if not V or not V[0].get("clips"): return 0.0
    first = min(V[0]["clips"], key=lambda c: float(c["at"]))
    n = float(first["out"]) - float(first["in"])
    if d >= n - 0.3 or float(first["in"]) + d < 0: return 0.0
    sh = lambda t: round(max(0.0, float(t) - d), 3)
    for L in V[:1] + [A for A in (plan.get("audio") or {}).get("layers") or []]:
        for c in L.get("clips") or []:
            if abs(float(c["at"]) - float(first["at"])) < 1e-6 and abs(float(c["in"]) - float(first["in"])) < 1e-6: c["in"] = round(float(c["in"]) + d, 3)
            else: c["at"] = sh(c["at"])
    for L in V:
        lay = L.get("layout") or {}; pn = lay.get("panel") or {}; win = pn.get("win") or {}
        if win.get("segs_out"):
            for k, g in enumerate(win["segs_out"]):
                g["t0"] = 0.0 if k == 0 else sh(g["t0"]); g["t1"] = sh(g["t1"])
                g["keys"] = [[sh(t), x, y] for t, x, y in g.get("keys") or []]
                if g["keys"]: g["keys"][0][0] = g["t0"]
            win["segs_out"] = [g for g in win["segs_out"] if g["t1"] > g["t0"] + 1e-3] or win["segs_out"][-1:]
        if pn.get("keys"): pn["keys"] = [[sh(t), x, y] for t, x, y in pn["keys"]]
        cam = lay.get("cam") or {}
        if cam.get("cam_keys"): cam["cam_keys"] = [[sh(t), x, y] for t, x, y in cam["cam_keys"]]
    bs = (plan.get("director") or {}).get("beats") or []
    for b in bs:
        if abs(float(b.get("at") or 0) - float(first["at"])) < 1e-6: b["s"] = round(b["s"] + d, 3)
        else: b["at"] = sh(b.get("at") or 0)
    D = float(plan.get("duration") or 0)
    for g in plan.get("graphics") or []:
        if "t0" in g: g["t0"] = sh(g["t0"])
        if g.get("t1") is not None: g["t1"] = sh(g["t1"]) if abs(float(g["t1"]) - D) > 0.05 else round(D - d, 3)
    cap = plan.get("captions")
    if cap and cap.get("words"):
        cap["words"] = [dict(w, s=sh(w["s"]), e=sh(w["e"])) for w in cap["words"] if isinstance(w, dict) and float(w["e"]) - d > 0.02]
    au = plan.get("audio") or {}
    au["sfx"] = [dict(x, t=sh(x["t"])) for x in au.get("sfx") or [] if float(x.get("t", 0)) - d >= 0]
    for k in ("bleeps", "mutes"):
        if au.get(k): au[k] = [[sh(a), sh(b)] for a, b in au[k] if float(b) - d > 0]
    plan["duration"] = round(D - d, 3)
    return round(d, 3)


def snap_plan(plan, words, spec, src_path=None):
    """cuts.ending.snap on one plan before render (render_bridge, render.engine=repo): end then start moved to clean pauses
    when the word / audio rules say they are not. Words = the clip's local words (same clock as the beats). -> report
    (times, classes; no text)."""
    P = params(spec); SP = snap_params(spec); rep = {"enabled": bool(SP.get("enabled") and P.get("enabled"))}
    if not rep["enabled"] or not words: rep["why"] = "off" if not rep["enabled"] else "no words"; return rep
    beats = (plan.get("director") or {}).get("beats") or []
    if not beats: rep["why"] = "no beats"; return rep
    ws = sorted(words, key=lambda w: w["s"]); lex = lexicon((spec or {}).get("campaign") or "_default")
    caps = bool((plan.get("captions") or {}).get("words"))
    if SP.get("end", True):
        b = max(beats, key=lambda x: x.get("at") or 0); cut = float(b["e"])
        if end_problems(ws, cut, P):
            sd = _src_dur(src_path) if src_path else None
            room = 0.0 if caps or sd is None else max(0.0, sd - 0.05 - (float(b["e"]) + 0.0))
            env = audio_env(src_path, cut - SP["max_move_s"] - 0.3, cut + room + 0.3) if src_path else None
            ml = float(((spec or {}).get("cuts") or {}).get("min_len", 0)); D = float(plan.get("duration") or 0)
            lo = max(float(b["s"]) + 1.0, cut - max(0.0, D - ml))            # never shorter than cuts.min_len
            new, row = snap_end_cut(ws, cut, P, SP, lex, env, lo=lo, hi=cut + room)
            row["audio"] = bool(env)
            if new is not None and new < cut - 1e-3: row["applied_s"] = -shrink_plan_end(plan, round(float(plan["duration"]) - (cut - new), 3))
            elif new is not None and new > cut + 1e-3: row["applied_s"] = extend_plan_end(plan, round(new - cut, 3))
            rep["end"] = row
        else: rep["end"] = {"old": round(cut, 3), "problems": [], "why": "clean"}
    if SP.get("start", True):
        b = min(beats, key=lambda x: x.get("at") or 0); s0 = float(b["s"])
        env = audio_env(src_path, s0 - SP["max_move_s"] - 0.3, s0 + SP["max_move_s"] + 0.3) if src_path else None
        ml = float(((spec or {}).get("cuts") or {}).get("min_len", 0)); D = float(plan.get("duration") or 0)
        new, row = snap_start_cut(ws, s0, P, SP, env, lo=0.0, hi=min(float(b["e"]) - 1.0, s0 + max(0.0, D - ml)))
        if new is not None and abs(new - s0) > 1e-3: row["applied_s"] = shift_plan_start(plan, round(new - s0, 3))
        rep["start"] = row
    return rep
