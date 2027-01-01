"""Combiner: finder candidates -> ranked, de-duplicated moments with clip edges (setup -> event -> reaction).

1. Reaction moments (chat, laughs, screams, cheers, speech punchlines, replay heat): candidates whose peaks lie within
   join_s are one moment. Fused score = noisy-OR of finder scores x finder weights (independent signals that agree
   raise it; one weak signal stays weak). Peak = the strongest time-precise signal (audio / speech) else the strongest.
2. Edges (card length): start = peak - lead_in_s, moved EARLIER to a sentence start / pause / shot cut within snap_s
   (never later: the setup is kept); end = max(peak + reaction_s, end of the evidence (the laugh, the chat burst)),
   moved later to a sentence end / pause within snap_s. Then held inside [min_s, max_s] (fixed_s wins when set):
   too long -> cut the lead-in first down to lead_min_s, then the tail; too short -> grow the lead-in.
3. Scenic / whole spans keep their own span, cut to max_s around their best part, optionally snapped to whole bars.
   For a montage card (edit.beat_cuts.on or length.follow = song) a scenic span is a SOURCE of shots: it only needs
   max(3 s, 2 x min_shot_s), and is marked edges.role = montage_source.
4. Quality bar (no quota): keep a moment when fused >= bar, and either >= 2 finders support it or one finder alone
   scores >= solo_bar. Speech is weak alone (weight 0.6) and gets two ways through: (a) the audience agrees: the line is
   followed by a chat burst / chat laugh density / laughter tag (speech_agree >= agree_min) and its own score >=
   speech_agree_bar; (b) a strong reaction phrase said loud: cue weight >= strong_cue, >= strong_loud_db over the local
   median, own score >= speech_solo_bar (a higher bar). Either sets fused to max(fused, score x speech_pass_w).
   A sound hit (audio_transient, weight 0.55) lifts a moment other finders back; it passes alone only when the finder
   was run with solo: true and marked the hit transient_solo (very sharp, >= 12 dB step); fused is then
   max(fused, score x transient_pass_w). Off by default (game sound effects in cutscenes are hits too). action_windows
   (loud + moving + few words, weight 0.5) follows the same rule with action_solo. viewer_clips (weight 0.9: viewers
   pressed "clip" on those seconds) is a reaction finder like chat_heat.
   Merge (after the bar, before dedupe): passing reaction moments whose edges touch (next start - previous end <=
   merge_gap_s, overlap included) AND that share support (both have chat evidence: a chat burst / chat laugh density,
   or a speech line the chat agreed with; or both have audio-reaction evidence: a laugh / scream / cheer tag, a sound hit,
   or a line a tag agreed with) become ONE moment: setup of the first through reaction of the last. The union is held
   to the card's max_s (fixed_s when set): the tail is cut first as long as merge_tail_min_s stays after the last member
   peak, else the head as long as lead_min_s stays before the first member peak; when neither fits the moments stay
   separate. Score = the strongest member's (merging never inflates it); peak = the strongest member's; members kept in
   merged_from. A merge that would bring a banned topic into the clip is not made. Loud speech alone is not support.
   Overlaps (IoU >= dedupe_iou or same peak) keep the stronger. Zero moments is a valid answer.
5. Topics: each moment's words (speech in the clip, chat in the clip) are checked against TOPICS (gambling, drugs,
   alcohol, sexual); hits go in `flags`. When the card bans that topic (rules.banned_topics, source.niches_banned,
   rules.no_gambling, or a banned brand logo such as stake / rainbet named in the clip), the moment is dropped with
   reason "card bans <topic>" and stays visible in moments_dropped.json with its flags.
Output rows follow campaigns/CARD_SCHEMA (moments.json): source_id, start_s, end_s, peak_s, score, signals, why (+ kind,
finders, rank, edges, text when there are words)."""
import re

import numpy as np

DEFAULT_WEIGHTS = {"chat_heat": 1.0, "audio_tags": 0.9, "audio_transient": 0.55, "speech": 0.6, "replay_heat": 0.9, "visual_scenic": 1.0, "whole_file": 1.0,
                   "action_windows": 0.5, "viewer_clips": 0.9}
DEFAULT = {"join_s": 12.0, "snap_s": 5.0, "lead_min_s": 6.0, "bar": 0.5, "solo_bar": 0.72, "dedupe_iou": 0.35, "pause_s": 0.5, "pad_s": 0.3,
           "precise": ("audio_tags", "speech"), "weights": DEFAULT_WEIGHTS,
           "agree_min": 0.25, "speech_agree_bar": 0.6, "speech_solo_bar": 0.8, "strong_cue": 0.9, "strong_loud_db": 6.0, "speech_pass_w": 0.8,
           "chat_topic_min_users": 3, "transient_pass_w": 0.7,
           "merge_gap_s": 3.0, "merge_tail_min_s": 3.0, "merge": True}
TOPICS = {
    "gambling": r"\b(casino|gambl\w*|gamble|roulette|blackjack|baccarat|slots?|poker|jackpot|parlays?|sportsbook|wager\w*|betting|bet365|"
                r"stake(?:\.com|\.us)?|rainbet|roobet|shuffle\.com|bc\.?game|plinko|bonus buy|free spins|crash game|kalshi|polymarket)\b",
    "drugs": r"\b(weed|cocaine|meth|mdma|xanax|percs|shrooms|edibles)\b",
    "alcohol": r"\b(beer|vodka|tequila|whiskey|drunk|liquor|hennessy)\b",
    "sexual": r"\b(onlyfans|nsfw|porn\w*|nudes?|sex|sexy|stripper|strip club)\b",
}
TOPICS_RX = {k: re.compile(v, re.I) for k, v in TOPICS.items()}
LEN = {"min_s": 10.0, "max_s": 70.0, "fixed_s": None, "lead_in_s": 14.0, "reaction_s": 7.0}
REACTION = {"chat_heat", "audio_tags", "audio_transient", "speech", "replay_heat", "action_windows", "viewer_clips"}


def card_length(card):
    L = dict(LEN)
    for k, v in ((card or {}).get("length") or {}).items():
        if v is not None and k in L: L[k] = float(v)
    return L


def noisy_or(vals):
    p = 1.0
    for v in vals: p *= 1.0 - max(0.0, min(1.0, v))
    return 1.0 - p


def cluster(cands, join_s):
    out = []
    for c in sorted(cands, key=lambda c: c["peak_s"]):
        if out and c["peak_s"] - out[-1][-1]["peak_s"] <= join_s: out[-1].append(c)
        else: out.append([c])
    return out


def pauses(words, pause_s):
    """Sentence / pause boundaries from timed words: (starts, ends)."""
    st, en = [], []
    for i, w in enumerate(words or []):
        if i == 0 or w["s"] - words[i - 1]["e"] >= pause_s or re.search(r"[.!?]$", words[i - 1]["w"]): st.append(w["s"])
        if i == len(words) - 1 or words[i + 1]["s"] - w["e"] >= pause_s or re.search(r"[.!?]$", w["w"]): en.append(w["e"])
    return st, en


def snap_start(t, starts, cuts, snap_s, pad_s=0.0):
    """Move t EARLIER to the nearest sentence start / shot cut within snap_s. A sentence start gets pad_s of pre-roll
    (word timestamps clip the first consonant); a shot cut gets none (pre-roll would flash the previous shot)."""
    opts = [x for x in list(starts) + list(cuts) if t - snap_s <= x <= t + 0.01]
    if not opts: return t, "raw"
    x = max(opts)
    return (x, "sentence/cut") if x in cuts else (x - pad_s, "sentence/cut")


def snap_end(t, ends, cuts, snap_s):
    opts = [x for x in list(ends) + list(cuts) if t - 0.01 <= x <= t + snap_s]
    return (min(opts), "sentence/cut") if opts else (t, "raw")


def fit_len(s, e, peak, L, lead_min, dur):
    """Hold [s, e] inside the card window, keeping the peak and as much lead-in as possible."""
    lo, hi = (L["fixed_s"], L["fixed_s"]) if L.get("fixed_s") else (L["min_s"], L["max_s"])
    if e - s > hi:
        s = max(s, min(peak - lead_min, e - hi))
        if e - s > hi: e = s + hi
    if e - s < lo:
        need = lo - (e - s); s2 = max(0.0, s - need); e = e + (need - (s - s2)); s = s2
    return max(0.0, s), min(dur, e) if dur else e


def iou(a, b):
    inter = max(0.0, min(a[1], b[1]) - max(a[0], b[0])); uni = max(a[1], b[1]) - min(a[0], b[0])
    return inter / uni if uni > 0 else 0.0


def card_bans(card):
    """Topics the card bans (lower-case) + banned brand words (logos named in speech count as that brand's topic)."""
    card = card or {}; r = card.get("rules") or {}; src = card.get("source") or {}
    bans = {str(x).lower() for x in (r.get("banned_topics") or []) + (src.get("niches_banned") or [])}
    if r.get("no_gambling"): bans.add("gambling")
    bans = {("gambling" if any(w in b for w in ("gambl", "casino", "betting")) else "sexual" if any(w in b for w in ("sexual", "nsfw")) else
             "drugs" if "drug" in b else "alcohol" if "alcohol" in b else b) for b in bans}
    logos = [str(x).lower() for x in ((card.get("brand") or {}).get("ban_logos") or [])]
    return bans, logos


def topic_flags(text, chat_msgs, logos, min_users=3):
    """-> {topic: 'speech: w1, w2' / 'chat: w x n users'} for the clip's words and chat."""
    out = {}
    for k, rx in TOPICS_RX.items():
        hs = sorted({m.group(0).lower() for m in rx.finditer(text or "")})
        if hs: out[k] = "speech: " + ", ".join(hs[:5])
        users = {}
        for _t, u, x in chat_msgs:
            for m in rx.finditer(x or ""): users.setdefault(m.group(0).lower(), set()).add(u)
        big = {w: len(v) for w, v in users.items() if len(v) >= min_users}
        if big and k not in out: out[k] = "chat: " + ", ".join(f"{w} x{n} users" for w, n in sorted(big.items(), key=lambda kv: -kv[1])[:4])
    for lg in logos:
        if lg and re.search(r"\b" + re.escape(lg) + r"\b", text or "", re.I): out.setdefault("brand:" + lg, f"speech: {lg}")
    return out


def speech_pass(g2, c):
    """Speech-only cluster: the audience agreed, or a strong phrase said loud (higher bar). -> (ok, how)."""
    sp = [x for x in g2 if x["finder"] == "speech"]
    if not sp: return False, None
    x = max(sp, key=lambda x: x["score"]); sg = x["signals"]
    if sg.get("speech_agree", 0) >= c["agree_min"] and x["score"] >= c["speech_agree_bar"]: return True, f"speech + {sg.get('speech_agree_src') or 'reaction'} agree"
    if sg.get("speech_cue", 0) >= c["strong_cue"] and sg.get("speech_loud_db", 0) >= c["strong_loud_db"] and x["score"] >= c["speech_solo_bar"]:
        return True, "strong reaction phrase, loud"
    return False, None


def support_channels(r, c):
    """Which kinds of audience / audio evidence a moment has: {'chat', 'audio'} (loud speech alone is neither)."""
    f = set(r.get("finders") or []); sg = r.get("signals") or {}; ch = set()
    if "chat_heat" in f: ch.add("chat")
    if f & {"audio_tags", "audio_transient"}: ch.add("audio")
    src = str(sg.get("speech_agree_src") or "")
    if src and float(sg.get("speech_agree") or 0) >= c["agree_min"]:
        ch.add("chat" if src.startswith("chat") else "audio" if src.startswith("tag_") else "other")
    ch.discard("other")
    return ch


def _fit_union(s, e, peaks, L, c):
    """Union [s, e] of merged members -> held to max_s (fixed_s when set) or None when the member peaks do not fit."""
    hi = L["fixed_s"] or L["max_s"]
    if e - s <= hi + 1e-6: return s, e
    if s + hi >= max(peaks) + c["merge_tail_min_s"]: return s, s + hi                   # cut the tail first
    if e - hi <= min(peaks) - c["lead_min_s"]: return e - hi, e                        # else the head
    return None


def _merge_rows(grp, s, e, c, words, chat, logos):
    best = max(grp, key=lambda r: r["score"])
    sig = {}
    for r in grp:
        for k, v in r["signals"].items():
            if k not in sig or (isinstance(v, (int, float)) and isinstance(sig[k], (int, float)) and v > sig[k]): sig[k] = v
    finders = sorted({f for r in grp for f in r["finders"]})
    kinds = sorted({k for r in grp for k in r["kind"].split("+")})
    peaks = [r["peak_s"] for r in grp]
    m = dict(best, start_s=round(s, 2), end_s=round(e, 2), signals=sig, finders=finders, support=len(finders), kind="+".join(kinds),
             why=" || ".join(r["why"] for r in sorted(grp, key=lambda r: -r["score"]))[:900],
             merged_from=[{"start_s": r["start_s"], "end_s": r["end_s"], "peak_s": r["peak_s"], "score": r["score"]} for r in sorted(grp, key=lambda r: r["start_s"])],
             edges=dict(best["edges"], start=grp[0]["edges"].get("start"), end=grp[-1]["edges"].get("end"), lead_in_s=round(min(peaks) - s, 2),
                        reaction_s=round(e - max(peaks), 2), len_s=round(e - s, 2), merged=len(grp)))
    if words is not None and "text" in best:
        m["text"] = " ".join(w["w"] for w in words if s <= w["s"] < e)[:1200]
    txt = " ".join(w["w"] for w in (words or []) if s <= w["s"] < e)
    fl = topic_flags(txt, [x for x in (chat or []) if s <= x[0] < e + 8], logos, c["chat_topic_min_users"])
    m.pop("flags", None)
    if fl: m["flags"] = fl
    return m


def merge_adjacent(rows, L, c, words=None, chat=None, bans=(), logos=()):
    """Passing moments -> adjacent ones (gap <= merge_gap_s, shared chat / audio support, union fits max_s) merged.
    Only reaction moments merge (scenic / whole spans keep their own span)."""
    react = sorted([r for r in rows if set(r["finders"]) <= REACTION], key=lambda r: r["start_s"])
    other = [r for r in rows if not set(r["finders"]) <= REACTION]
    out, grp = [], []
    for r in react:
        if grp:
            s, e = min(x["start_s"] for x in grp), max(x["end_s"] for x in grp)
            shared = set.union(*(support_channels(x, c) for x in grp)) & support_channels(r, c)
            fit = _fit_union(s, max(e, r["end_s"]), [x["peak_s"] for x in grp] + [r["peak_s"]], L, c) if (r["start_s"] - e <= c["merge_gap_s"] and shared) else None
            if fit:
                cand_m = _merge_rows(grp + [r], fit[0], fit[1], c, words, chat, logos)
                if not [k for k in (cand_m.get("flags") or {}) if k in bans or k.startswith("brand:")]:
                    grp.append(r); continue
        if grp: out.append(grp)
        grp = [r]
    if grp: out.append(grp)
    for g in out:
        if len(g) == 1: other.append(g[0]); continue
        s, e = _fit_union(min(x["start_s"] for x in g), max(x["end_s"] for x in g), [x["peak_s"] for x in g], L, c)
        m = _merge_rows(g, s, e, c, words, chat, logos); other.append(m)
        for x in g: x["dropped"] = f"merged into {m['start_s']}-{m['end_s']}"
    return other


def combine(cands, source_id, dur, card=None, words=None, cuts=None, cfg=None, bar_s=None, url=None, chat=None):
    c = dict(DEFAULT, **(cfg or {})); W = dict(DEFAULT_WEIGHTS, **(c.get("weights") or {}))
    L = card_length(card); starts, ends = pauses(words, c["pause_s"]); cuts = cuts or []
    rows = []
    react = [x for x in cands if x["finder"] in REACTION]
    for g in cluster(react, c["join_s"]):
        best = {}
        for x in g:                                        # one vote per finder kind (the strongest)
            k = (x["finder"], x["kind"])
            if k not in best or x["score"] > best[k]["score"]: best[k] = x
        g2 = list(best.values()); finders = sorted({x["finder"] for x in g2})
        fused = noisy_or([x["score"] * W.get(x["finder"], 0.7) for x in g2])
        sp_ok, sp_how = speech_pass(g2, c)
        if sp_ok: fused = max(fused, max(x["score"] for x in g2 if x["finder"] == "speech") * c["speech_pass_w"])
        tr_ok = any(x["finder"] == "audio_transient" and x["signals"].get("transient_solo") for x in g2)
        if tr_ok: fused = max(fused, max(x["score"] for x in g2 if x["finder"] == "audio_transient") * c["transient_pass_w"])
        ac_ok = any(x["finder"] == "action_windows" and x["signals"].get("action_solo") for x in g2)       # opt-in (cfg solo)
        if ac_ok: fused = max(fused, max(x["score"] for x in g2 if x["finder"] == "action_windows") * c["transient_pass_w"]); tr_ok = True
        prec = [x for x in g2 if x["finder"] in c["precise"]]
        anchor = max(prec or g2, key=lambda x: x["score"] * W.get(x["finder"], 0.7))
        peak = anchor["peak_s"]
        ev_end = max([x["end_s"] for x in g2 if x["finder"] != "replay_heat"] or [peak])
        s0 = peak - L["lead_in_s"]; e0 = max(peak + L["reaction_s"], min(ev_end, peak + L["reaction_s"] + 15))
        s1, how_s = snap_start(s0, starts, cuts, c["snap_s"], c["pad_s"]); e1, how_e = snap_end(e0, ends, cuts, c["snap_s"])
        s2, e2 = fit_len(s1, e1, peak, L, c["lead_min_s"], dur)
        kinds = sorted({x["kind"] for x in g2})
        signals = {}
        for x in g2:
            for k, v in x["signals"].items():
                if k not in signals or (isinstance(v, (int, float)) and isinstance(signals[k], (int, float)) and v > signals[k]): signals[k] = v
            signals[f"score_{x['finder']}_{x['kind']}"] = x["score"]
        text = " ".join(w["w"] for w in (words or []) if s2 <= w["s"] < e2)
        rows.append({"source_id": source_id, "start_s": round(s2, 2), "end_s": round(e2, 2), "peak_s": round(peak, 2), "score": round(fused, 3),
                     "signals": signals, "why": " | ".join(x["why"] for x in sorted(g2, key=lambda x: -x["score"]))[:600],
                     "kind": "+".join(kinds), "finders": finders, "support": len(finders), **({"speech_pass": sp_how} if sp_ok else {}), **({"transient_pass": True} if tr_ok else {}),
                     "edges": {"lead_in_s": round(peak - s2, 2), "reaction_s": round(e2 - peak, 2), "start": how_s, "end": how_e, "len_s": round(e2 - s2, 2)},
                     **({"text": text[:1200]} if words else {})})
    edit = ((card or {}).get("edit") or {}).get("beat_cuts") or {}
    montage = bool(edit.get("on")) or ((card or {}).get("length") or {}).get("follow") == "song"
    shot_min = max(3.0, float(edit.get("min_shot_s") or 0) * 2) if montage else None       # a montage takes shots from a span
    for x in [x for x in cands if x["finder"] not in REACTION]:
        s, e = x["start_s"], x["end_s"]; hi = L["fixed_s"] or L["max_s"]
        if e - s > hi: m = x["peak_s"]; s = max(s, min(m - hi / 2, e - hi)); e = s + hi
        if bar_s and x["finder"] == "visual_scenic":
            from .beats import snap_len
            e = s + snap_len(e - s, bar_s, min(L["min_s"], e - s), hi)
        need = shot_min if (montage and x["finder"] == "visual_scenic") else (L["fixed_s"] or L["min_s"])
        ok_len = (e - s) >= need - 1e-6
        rows.append({"source_id": source_id, "start_s": round(s, 2), "end_s": round(e, 2), "peak_s": x["peak_s"], "score": round(x["score"] * W.get(x["finder"], 1.0), 3),
                     "signals": dict(x["signals"], **{f"score_{x['finder']}": x["score"]}), "why": x["why"], "kind": x["kind"], "finders": [x["finder"]], "support": 1,
                     "edges": {"len_s": round(e - s, 2), "start": "finder span", "end": "finder span", "short_for_card": not ok_len,
                               **({"role": "montage_source"} if montage and x["finder"] == "visual_scenic" else {})}})
    bans, logos = card_bans(card); chat = chat or []
    for r in rows:
        txt = " ".join(w["w"] for w in (words or []) if r["start_s"] <= w["s"] < r["end_s"])
        cm = [m for m in chat if r["start_s"] <= m[0] < r["end_s"] + 8]          # chat lags the clip by seconds
        fl = topic_flags(txt, cm, logos, c["chat_topic_min_users"])
        if fl: r["flags"] = fl
    passing = []
    for r in sorted(rows, key=lambda r: -r["score"]):
        solo_ok = (r["support"] >= 2 or r["score"] >= c["solo_bar"] or r["finders"][0] in ("visual_scenic", "whole_file") or bool(r.get("speech_pass"))
                   or bool(r.get("transient_pass")))
        banned = [k for k in (r.get("flags") or {}) if k in bans or k.startswith("brand:")]
        if banned: r["dropped"] = "card bans " + ", ".join(banned) + " (" + "; ".join(r["flags"][k] for k in banned) + ")"; continue
        if r["score"] < c["bar"] or not solo_ok: r["dropped"] = "below quality bar"; continue
        if r["edges"].get("short_for_card"): r["dropped"] = "shorter than the card's min length"; continue
        passing.append(r)
    if c.get("merge", True):
        passing = merge_adjacent(passing, L, c, words, chat, bans, logos)
    keep = []
    for r in sorted(passing, key=lambda r: -r["score"]):
        if any(iou((r["start_s"], r["end_s"]), (k["start_s"], k["end_s"])) >= c["dedupe_iou"] or abs(r["peak_s"] - k["peak_s"]) < c["join_s"] for k in keep):
            r["dropped"] = "overlaps a stronger moment"
            if r.get("merged_from"): rows.append(r)
            continue
        keep.append(r)
    for i, r in enumerate(keep, 1):
        r["rank"] = i
        if url: r["url"] = url
    return keep, [r for r in rows if "dropped" in r]
