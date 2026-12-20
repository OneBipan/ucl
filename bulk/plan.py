#!/usr/bin/env python3
"""Discovery candidates -> engine planner (ucl/planner.py) -> answer.json -> one render item per clip.

The engine planner's own candidate source (ucl/bulk.discover, transcript-only, max 5) is replaced by bulk/discover.py's
ranked multi-signal list; everything else in the planner (sentence-snapped beats, layout, captions, heading, sfx, checks)
is reused unchanged. Candidates an agent rejected (agent_response.json for the discovery request) are dropped first.

usage: python -m bulk.plan <engine_dir> <job_dir> <fid> <candidates.json> <work_dir> <plans_out.json>
       [--source ID] [--profile profiles/x.json] [--max-clips 20] [--response disc_response.json] [--preset-dir presets/<campaign>]
       [--signals signals.json] [--min-len 15] [--max-len 60]

Length guard (bench 1: clips came out 8-14 s because the engine drops every transcript gap >= 1.2 s as dead air, even when
the gap is the reaction itself): a clip whose edited length is under min_len gets back, in this order, (1) the non-quiet
seconds of its dropped gaps (audio >= stream median - 25 dB: laughing, shouting, a video playing), nearest the payoff
first; (2) the next whole sentences after the clip, up to max_len; a clip still under 0.9 x min_len is dropped, never
rendered short.
"""
import json, os, sys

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


def clean_heading(clip, comp):
    """The engine heading is the first words of the clip with a 'Name:' prefix, cut mid-phrase. Hook title instead: the
    shortest complete sentence (3-9 words) of the payoff / event with an exact money amount or a strong cue word, never a
    speaker label (owner: no name text on screen). None good -> no heading at all (better than a broken one)."""
    import re as _re
    strong = _re.compile(r"\$|\d|million|thousand|\bk\b|win|won|lost|insane|crazy|no way|oh my god|let'?s go|funded|giveaway|giving", _re.I)
    txt = " ".join(str(clip.get(k) or "") for k in ("payoff", "event", "cause"))
    sents = [x.strip() for x in _re.split(r"(?<=[.!?])\s+", txt) if x.strip()]
    sents = [_re.sub(r"^[A-Z][A-Za-z0-9_ ]{0,20}:\s*", "", x) for x in sents]
    good = [x for x in sents if 3 <= len(x.split()) <= 9 and strong.search(x)]
    seen, uniq = set(), []
    for x in good:
        k = _re.sub(r"\W+", "", x.lower())
        if k not in seen: seen.add(k); uniq.append(x)
    pick = min(uniq, key=lambda x: (0 if _re.search(r"\$|\d", x) else 1, len(x))) if uniq else ""
    for k in ("heading", "title"):
        if k in clip: clip[k] = pick.upper() if k == "heading" else pick
    if not pick and clip.get("opening") == "heading": clip["opening"] = "none"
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
    lo, hi = float(opt("--min-len", 15)), float(opt("--max-len", 60))
    meta, keep = [], []
    pc = [c for c in P["clips"] if c["status"] != "rejected"]
    for pclip, aclip, r in zip(pc, ans["clips"], R["clips"]):
        src = min(top, key=lambda c: abs(c["s"] - float(pclip["span"][0] if isinstance(pclip["span"], list) else str(pclip["span"]).split("-")[0])))
        if r["state"] != "ready_to_render":
            meta.append({"plan_id": pclip["id"], "candidate": src["id"], "dropped": r["problems"] + r["stops"]}); continue
        st, edited, added = restore_length(aclip, audio, words, lo, hi)
        if st == "short":
            meta.append({"plan_id": pclip["id"], "candidate": src["id"], "dropped": [f"edited {edited} s < min {lo:g} s after restoring sound and next sentences"]}); continue
        comp = src["compliance"]
        clean_heading(aclip, comp)
        cap = (aclip.get("heading") or aclip.get("title") or "").strip()
        if comp.get("money_exact"): cap += " (" + ", ".join(comp["money_exact"][:3]) + ")"
        aclip["layout"] = "split" if aclip.get("layout") in ("split", "activity", "auto", None) else aclip["layout"]
        keep.append(aclip)
        meta.append({"plan_id": pclip["id"], "candidate": src["id"], "rank": src["rank"], "span": [src["s"], src["e"]], "category": src["category"],
                     "reason": src["reason"], "signals": src["signals"], "compliance": comp,
                     "edited_s": edited, "length_fix": {"status": st, "added": added},
                     "post_caption": (cap + " " + " ".join(comp.get("hashtags", []))).strip()})
    plans = {"version": "ucl-bulk-plans-1", "discovery": C.get("version"), "items": [{"source": opt("--source", fid), "fid": fid,
             "profile": opt("--profile", ""), "answer": {"clips": keep, "rejected": ans.get("rejected", [])}, "meta": meta}],
             "rejected_by_agent": sorted(rej)}
    json.dump(plans, open(outp, "w"), indent=1, ensure_ascii=False)
    print(f"plan: {len(keep)} clips ready_to_render of {len(top)} candidates (agent rejected {len(rej)}; dropped {len(top) - len(keep) - 0})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
