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
