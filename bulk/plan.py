#!/usr/bin/env python3
"""Discovery candidates -> engine planner (ucl/planner.py) -> answer.json -> one render item per clip.

The engine planner's own candidate source (ucl/bulk.discover, transcript-only, max 5) is replaced by bulk/discover.py's
ranked multi-signal list; everything else in the planner (sentence-snapped beats, layout, captions, heading, sfx, checks)
is reused unchanged. Candidates an agent rejected (agent_response.json for the discovery request) are dropped first.

usage: python -m bulk.plan <engine_dir> <job_dir> <fid> <candidates.json> <work_dir> <plans_out.json>
       [--source ID] [--profile profiles/x.json] [--max-clips 20] [--response disc_response.json] [--preset-dir presets/<campaign>]
       [--signals signals.json] [--min-len 15] [--max-len 60] [--spec spec.json]

--spec (resolved campaign spec, python -m bulk.spec): cuts.min_len / max_len (unless --min-len / --max-len are given),
cuts.finish_thought, cuts.ending (bulk/endings.py: payoff-aware end search + tail, after finish_thought; per-second audio
and laughter from --signals feed its reaction detection), hashtags (post caption).

Length guard (bench 1: clips came out 8-14 s because the engine drops every transcript gap >= 1.2 s as dead air, even when
the gap is the reaction itself): a clip whose edited length is under min_len gets back, in this order, (1) the non-quiet
seconds of its dropped gaps (audio >= stream median - 25 dB: laughing, shouting, a video playing), nearest the payoff
first; (2) the next whole sentences after the clip, up to max_len; a clip still under 0.9 x min_len is dropped, never
rendered short.
"""
import json, os, re, sys

QUIET_BELOW_MEDIAN_DB = 25.0


def _span(x): a, b = str(x).split("-", 1) if not isinstance(x, list) else x; return float(a), float(b)


def _loud_runs(a, b, audio, quiet):
    """Runs inside (a, b), in whole seconds, whose audio is above the quiet line (each >= 0.8 s)."""
    runs, cur = [], None
    for t in range(int(a), int(b) + 1):
        lo, hi = max(a, t), min(b, t + 1)
        if hi - lo <= 0.05: continue
        v = audio[t] if 0 <= t < len(audio) else None
        if v is not None and v >= quiet:
            cur = [cur[0], hi] if cur else [lo, hi]
        elif cur:
            runs.append(cur); cur = None
    if cur: runs.append(cur)
    return [(round(x, 2), round(y, 2)) for x, y in runs if y - x >= 0.8]


FIELD_CUT = 160          # the engine planner cuts payoff / event / cause at 160 characters, often mid-word


def spoken_evidence(clip):
    """payoff / event / cause as title evidence: one field per line (a sentence never runs from one field into the
    next), a field cut at FIELD_CUT without closing punctuation loses its unfinished last sentence (no 'righ' words),
    repeated fields once."""
    out = []
    for k in ("payoff", "event", "cause"):
        t = re.sub(r"\s+", " ", str(clip.get(k) or "")).strip()
        if len(t) >= FIELD_CUT and not re.search(r"[.!?]$", t):
            m = list(re.finditer(r"[.!?](?=\s)", t)); t = t[:m[-1].end()] if m else ""
        if t and t not in out: out.append(t)
    return "\n".join(out)


def clean_heading(clip, comp, spec=None, campaign="_default"):
    """Hook title for the clip (bulk/titles.py; spec title.rules). The engine heading is the first words of the clip with a
    'Name:' prefix, cut mid-phrase; an agent title may be generic hype. Kept only when it passes the title gate (specific,
    concrete, supported by the clip's words, length / emoji rules); otherwise the best passing candidate built from the
    clip's own sentences (payoff / event / cause, plus any screen text the agent recorded in clip['title_evidence']).
    None passes -> no heading at all (better than a generic one). Natural case is kept: the title style sets the case.
    -> picked title ('' when none); clip['title_gate'] carries the verdict and candidates."""
    from . import titles as TT
    R = TT.rules_of(spec); lex = TT.lexicon(campaign)
    spoken = spoken_evidence(clip)
    ev = {"spoken": spoken, "screen": str(clip.get("title_evidence") or "")}
    given = str(clip.get("title") or clip.get("heading") or "").strip()
    pick, gate = "", {}
    if given:
        v = TT.evaluate(given, ev if any(ev.values()) else None, R, lex)
        gate = {"given": given, "ok": v["ok"], "reasons": v["reasons"], "score": v["score"]}
        if v["ok"]: pick = given
    if not pick:
        cands = TT.candidates(ev, R, lex, n=3); gate["candidates"] = cands
        pick = cands[0]["title"] if cands else ""
    for k in ("heading", "title"):
        if k in clip or pick: clip[k] = pick
    if not pick and clip.get("opening") == "heading": clip["opening"] = "none"
    clip["title_gate"] = gate
    return pick


def restore_length(clip, audio, words, min_len, max_len):
    """Edits clip['beats'] / clip['dropped'] in place. -> (status, edited_s, added list). status ok | restored | short"""
    beats = [dict(b) for b in clip.get("beats") or []]
    if not beats: return "short", 0.0, []
    sp = lambda b: _span(b["span"])
    D = lambda: sum(sp(b)[1] - sp(b)[0] for b in beats)
    if D() >= min_len: return "ok", round(D(), 2), []
    added = []
    if audio:
        v = sorted(x for x in audio if x is not None and x > -200)
        quiet = (v[len(v) // 2] if v else -20) - QUIET_BELOW_MEDIAN_DB
        pay = sp(beats[-1])[0]
        gaps = []
        for d in clip.get("dropped") or []:
            if not str(d.get("why", "")).startswith("dead air"): continue
            a, b = _span(d["span"])
            gaps += _loud_runs(a, b, audio, quiet)
        for a, b in sorted(gaps, key=lambda r: abs(r[1] - pay)):       # nearest the payoff first
            if D() >= min_len: break
            beats.append({"span": f"{a:.2f}-{b:.2f}", "role": "build", "why": "reaction / sound kept (not quiet)"}); added.append([a, b])
            beats.sort(key=lambda b: sp(b)[0])
    if D() < min_len and words:
        end = max(sp(b)[1] for b in beats)
        sents, cur = [], []
        for w in (w for w in words if w["s"] >= end - 0.01):
            if cur and w["s"] - cur[-1]["e"] >= 1.2: break                # stop at the next dead air: a new topic
            cur.append(w)
            if w["w"].rstrip().endswith((".", "!", "?")): sents.append((cur[0]["s"], cur[-1]["e"], " ".join(x["w"] for x in cur))); cur = []
        for s0, e0, txt in sents:
            if D() >= min_len or D() + (e0 - s0) > max_len: break
            last = beats[-1]; ls, le = sp(last)
            if s0 - le < 0.3: last["span"] = f"{ls:.2f}-{e0:.2f}"; last["why"] = (last.get("why", "") + " " + txt)[:90]
            else: beats.append({"span": f"{s0:.2f}-{e0:.2f}", "role": "payoff", "why": txt[:90]})
            added.append([round(s0, 2), round(e0, 2)])
    # roles: first cause, last payoff, the rest keep theirs
    for i, b in enumerate(beats):
        if i == 0 and len(beats) > 1: b["role"] = "cause"
        elif i == len(beats) - 1: b["role"] = "payoff"
        elif b["role"] in ("cause", "payoff"): b["role"] = "build"
    keep = []
    for d in clip.get("dropped") or []:
        a, b = _span(d["span"]); parts = [(a, b)]
        for x, y in added:
            parts = [q for (p0, p1) in parts for q in ((p0, min(p1, x)), (max(p0, y), p1)) if q[1] - q[0] > 0.05]
        keep += [{"span": f"{p0:.2f}-{p1:.2f}", "why": d["why"]} for p0, p1 in parts]
    clip["beats"], clip["dropped"] = beats, keep
    st = "restored" if D() >= min_len * 0.9 else "short"
    return st, round(D(), 2), added


FILLERS = {"and", "but", "so", "because", "like", "or", "the", "a", "an", "to", "of", "if", "then", "um", "uh", "with", "that"}
CONTINUERS = {"because", "so", "and", "but", "cause", "which"}


def _bare(w): return re.sub(r"[^a-z']", "", str(w).lower())


def unfinished(last_word):
    """The thought is open: ends on a conjunction / filler, or without sentence-final punctuation."""
    w = str(last_word).strip()
    return _bare(w) in FILLERS or not re.search(r"[.!?][\"')\]]*$", w)


def finish_thought(clip, words, max_len, ft):
    """Extend the clip end by whole following sentences so it does not stop mid-thought (spec cuts.finish_thought).
    Starts when the clip ends unfinished (or when='always'), or when the next sentence opens with a continuation word
    ('because', 'so', ...). Each sentence is taken whole while: its first word starts within continue_gap_s of the current
    end, no gap inside it reaches stop_gap_s (a pause that long = a new topic), total length <= max_len and the extension
    <= max_extend_s. Edits clip['beats'] in place. -> list of added [s, e, text]."""
    if not ft or not ft.get("enabled") or not words: return []
    beats = clip.get("beats") or []
    if not beats: return []
    sp = lambda b: _span(b["span"])
    D = lambda: sum(sp(b)[1] - sp(b)[0] for b in beats)
    end = max(sp(b)[1] for b in beats); start = min(sp(b)[0] for b in beats)
    inside = [w for w in words if start - 0.05 <= w["s"] and w["e"] <= end + 0.05]
    after = [w for w in words if w["s"] >= end - 0.02]
    if not inside or not after: return []
    cg, sg, mx = ft.get("continue_gap_s", 1.5), ft.get("stop_gap_s", 1.2), ft.get("max_extend_s", 8.0)
    open_ = ft.get("when") == "always" or unfinished(inside[-1]["w"]) or _bare(after[0]["w"]) in CONTINUERS
    if not open_: return []
    sents, cur = [], []
    for w in after:
        if cur and w["s"] - cur[-1]["e"] >= sg: break                   # topic break inside the next sentence: stop there
        cur.append(w)
        if re.search(r"[.!?][\"')\]]*$", w["w"].strip()): sents.append(cur); cur = []
    added, ext, cur_end = [], 0.0, end
    for snt in sents:
        s0, e0 = snt[0]["s"], snt[-1]["e"]
        if s0 - cur_end > cg: break
        if D() + (e0 - cur_end) > max_len or ext + (e0 - cur_end) > mx: break
        last = max(beats, key=lambda b: sp(b)[1]); ls, le = sp(last)
        last["span"] = f"{ls:.2f}-{e0:.2f}"; last["why"] = (last.get("why", "") + " +finish: " + " ".join(x["w"] for x in snt))[:120]
        ext += e0 - cur_end; cur_end = e0; added.append([round(s0, 2), round(e0, 2), " ".join(x["w"] for x in snt)[:80]])
        if not unfinished(snt[-1]["w"]) and ft.get("when") != "always":
            nxt = next((w for w in words if w["s"] >= e0 - 0.02 and w is not snt[-1]), None)
            if not nxt or _bare(nxt["w"]) not in CONTINUERS: break        # thought closed
    return added


def load_response(p):
    if not p or not os.path.exists(p): return set()
    r = json.load(open(p))
    return {a["id"].rsplit("-selection", 1)[0] for a in r.get("answers", []) if a.get("action") == "reject_clip"}


def main(a):
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    eng, jd, fid, cp, work, outp = a[:6]
    sys.path.insert(0, eng); os.chdir(eng)
    from ucl import planner as PL, bulk as B
    C = json.load(open(cp)); rej = load_response(opt("--response"))
    cands = [c for c in C["candidates"] if c["id"] not in rej]
    n = int(opt("--max-clips", 20))
    top = sorted(cands, key=lambda c: c["rank"])[:n]
    rows = [{"s": c["s"], "e": c["e"], "score": c["score"], "text": c["text"], "keys": sorted(c["cues"])[:6] or [c["category"]],
             "kind": "speech", "status": "UNREVIEWED", "id": c["id"], "evidence": {"signals": c["signals"], "reason": c["reason"]}} for c in top]
    orig = B.discover
    B.discover = lambda words, timeline, duration, limit=40, audience=(): rows if limit != 200 else orig(words, timeline, duration, limit, audience)
    prof = json.load(open(os.path.join(eng, opt("--profile")))) if opt("--profile") else {}
    P = PL.plan(jd, fid, work, prof, max_clips=n, thr=0.0)          # discovery already asked the agent about uncertain moments
    R = PL.finalize(work, jd)
    ans = json.load(open(os.path.join(work, "answer.json")))
    by_s = {round(c["s"], 2): c for c in top}
    sigp = opt("--signals"); audio = []
    if sigp and os.path.exists(sigp):
        sg = json.load(open(sigp)); audio = (sg.get("series", sg) or {}).get("audio_db") or []
    wp = os.path.join(jd, "cache", f"{fid}_words.json"); words = json.load(open(wp)) if os.path.exists(wp) else []
    words = sorted(words.get("words", []) if isinstance(words, dict) else words, key=lambda w: w["s"])
    S = json.load(open(opt("--spec"))) if opt("--spec") and os.path.exists(opt("--spec")) else {}
    cuts = S.get("cuts") or {}
    from . import endings as EN
    elex = EN.lexicon(S.get("campaign") or "_default"); eaud = None
    if sigp and os.path.exists(sigp):
        _sr = (sg.get("series", sg) or {}); eaud = {"db": _sr.get("audio_db") or [], "laugh": _sr.get("laugh") or []}
    lo, hi = float(opt("--min-len", cuts.get("min_len", 15))), float(opt("--max-len", cuts.get("max_len", 60)))
    ft = cuts.get("finish_thought") or {}
    ht = S.get("hashtags") or {}
    meta, keep = [], []
    pc = [c for c in P["clips"] if c["status"] != "rejected"]
    for pclip, aclip, r in zip(pc, ans["clips"], R["clips"]):
        src = min(top, key=lambda c: abs(c["s"] - float(pclip["span"][0] if isinstance(pclip["span"], list) else str(pclip["span"]).split("-")[0])))
        if r["state"] != "ready_to_render":
            meta.append({"plan_id": pclip["id"], "candidate": src["id"], "dropped": r["problems"] + r["stops"]}); continue
        st, edited, added = restore_length(aclip, audio, words, lo, hi)
        fin = finish_thought(aclip, words, hi, ft) if st != "short" else []
        if fin: edited = round(sum(_span(b["span"])[1] - _span(b["span"])[0] for b in aclip["beats"]), 2)
        endrow = EN.apply_to_clip(aclip, words, S, elex, hi, lo, eaud) if st != "short" else {"status": "skipped (short)"}
        if endrow.get("status") == "moved": edited = round(sum(_span(b["span"])[1] - _span(b["span"])[0] for b in aclip["beats"]), 2)
        if st == "short":
            meta.append({"plan_id": pclip["id"], "candidate": src["id"], "dropped": [f"edited {edited} s < min {lo:g} s after restoring sound and next sentences"]}); continue
        comp = src["compliance"]
        clean_heading(aclip, comp, S, S.get("campaign") or "_default")
        cap = (aclip.get("heading") or aclip.get("title") or "").strip()
        if comp.get("money_exact"): cap += " (" + ", ".join(comp["money_exact"][:3]) + ")"
        tags = list(comp.get("hashtags", []))
        if S:                                          # spec hashtags: own tags + campaign compliance tags, capped
            tags = (list(ht.get("tags") or []) + (tags if ht.get("from_compliance", True) else [])) if ht.get("enabled", True) else []
            tags = list(dict.fromkeys(tags))[:int(ht.get("max", 5))]
        aclip["layout"] = "split" if aclip.get("layout") in ("split", "activity", "auto", None) else aclip["layout"]
        keep.append(aclip)
        meta.append({"plan_id": pclip["id"], "candidate": src["id"], "rank": src["rank"], "span": [src["s"], src["e"]], "category": src["category"],
                     "reason": src["reason"], "signals": src["signals"], "compliance": comp,
                     "edited_s": edited, "length_fix": {"status": st, "added": added, "finish_thought": fin, "ending": endrow},
                     "post_caption": (cap + " " + " ".join(tags)).strip(), "title_gate": aclip.pop("title_gate", {}),
                     "title_evidence": aclip.pop("title_evidence", "")})
    plans = {"version": "ucl-bulk-plans-1", "discovery": C.get("version"), "items": [{"source": opt("--source", fid), "fid": fid,
             "profile": opt("--profile", ""), "answer": {"clips": keep, "rejected": ans.get("rejected", [])}, "meta": meta}],
             "rejected_by_agent": sorted(rej)}
    json.dump(plans, open(outp, "w"), indent=1, ensure_ascii=False)
    print(f"plan: {len(keep)} clips ready_to_render of {len(top)} candidates (agent rejected {len(rej)}; dropped {len(top) - len(keep) - 0})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
