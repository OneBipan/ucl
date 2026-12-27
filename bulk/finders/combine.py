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
   scores >= solo_bar. Overlaps (IoU >= dedupe_iou or same peak) keep the stronger. Zero moments is a valid answer.
Output rows follow campaigns/CARD_SCHEMA (moments.json): source_id, start_s, end_s, peak_s, score, signals, why (+ kind,
finders, rank, edges, text when there are words)."""
import re

import numpy as np

DEFAULT_WEIGHTS = {"chat_heat": 1.0, "audio_tags": 0.9, "speech": 0.6, "replay_heat": 0.9, "visual_scenic": 1.0, "whole_file": 1.0}
DEFAULT = {"join_s": 12.0, "snap_s": 5.0, "lead_min_s": 6.0, "bar": 0.5, "solo_bar": 0.72, "dedupe_iou": 0.35, "pause_s": 0.5,
           "precise": ("audio_tags", "speech"), "weights": DEFAULT_WEIGHTS}
LEN = {"min_s": 10.0, "max_s": 70.0, "fixed_s": None, "lead_in_s": 14.0, "reaction_s": 7.0}
REACTION = {"chat_heat", "audio_tags", "speech", "replay_heat"}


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


def snap_start(t, starts, cuts, snap_s):
    opts = [x for x in list(starts) + list(cuts) if t - snap_s <= x <= t + 0.01]
    return (max(opts), "sentence/cut") if opts else (t, "raw")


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


def combine(cands, source_id, dur, card=None, words=None, cuts=None, cfg=None, bar_s=None, url=None):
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
        prec = [x for x in g2 if x["finder"] in c["precise"]]
        anchor = max(prec or g2, key=lambda x: x["score"] * W.get(x["finder"], 0.7))
        peak = anchor["peak_s"]
        ev_end = max([x["end_s"] for x in g2 if x["finder"] != "replay_heat"] or [peak])
        s0 = peak - L["lead_in_s"]; e0 = max(peak + L["reaction_s"], min(ev_end, peak + L["reaction_s"] + 15))
        s1, how_s = snap_start(s0, starts, cuts, c["snap_s"]); e1, how_e = snap_end(e0, ends, cuts, c["snap_s"])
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
                     "kind": "+".join(kinds), "finders": finders, "support": len(finders),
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
    keep = []
    for r in sorted(rows, key=lambda r: -r["score"]):
        solo_ok = r["support"] >= 2 or r["score"] >= c["solo_bar"] or r["finders"][0] in ("visual_scenic", "whole_file")
        if r["score"] < c["bar"] or not solo_ok: r["dropped"] = "below quality bar"; continue
        if r["edges"].get("short_for_card"): r["dropped"] = "shorter than the card's min length"; continue
        if any(iou((r["start_s"], r["end_s"]), (k["start_s"], k["end_s"])) >= c["dedupe_iou"] or abs(r["peak_s"] - k["peak_s"]) < c["join_s"] for k in keep):
            r["dropped"] = "overlaps a stronger moment"; continue
        keep.append(r)
    for i, r in enumerate(keep, 1):
        r["rank"] = i
        if url: r["url"] = url
    return keep, [r for r in rows if "dropped" in r]
