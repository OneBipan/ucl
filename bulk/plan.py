#!/usr/bin/env python3
"""Discovery candidates -> engine planner (ucl/planner.py) -> answer.json -> one render item per clip.

The engine planner's own candidate source (ucl/bulk.discover, transcript-only, max 5) is replaced by bulk/discover.py's
ranked multi-signal list; everything else in the planner (sentence-snapped beats, layout, captions, heading, sfx, checks)
is reused unchanged. Candidates an agent rejected (agent_response.json for the discovery request) are dropped first.

usage: python -m bulk.plan <engine_dir> <job_dir> <fid> <candidates.json> <work_dir> <plans_out.json>
       [--source ID] [--profile profiles/x.json] [--max-clips 20] [--response disc_response.json] [--preset-dir presets/<campaign>]
"""
import json, os, sys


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
    meta, keep = [], []
    pc = [c for c in P["clips"] if c["status"] != "rejected"]
    for pclip, aclip, r in zip(pc, ans["clips"], R["clips"]):
        src = min(top, key=lambda c: abs(c["s"] - float(pclip["span"][0] if isinstance(pclip["span"], list) else str(pclip["span"]).split("-")[0])))
        if r["state"] != "ready_to_render":
            meta.append({"plan_id": pclip["id"], "candidate": src["id"], "dropped": r["problems"] + r["stops"]}); continue
        comp = src["compliance"]
        cap = (aclip.get("heading") or aclip.get("title") or "").strip()
        if comp.get("money_exact"): cap += " (" + ", ".join(comp["money_exact"][:3]) + ")"
        aclip["layout"] = "split" if aclip.get("layout") in ("split", "activity", "auto", None) else aclip["layout"]
        keep.append(aclip)
        meta.append({"plan_id": pclip["id"], "candidate": src["id"], "rank": src["rank"], "span": [src["s"], src["e"]], "category": src["category"],
                     "reason": src["reason"], "signals": src["signals"], "compliance": comp,
                     "post_caption": (cap + " " + " ".join(comp.get("hashtags", []))).strip()})
    plans = {"version": "ucl-bulk-plans-1", "discovery": C.get("version"), "items": [{"source": opt("--source", fid), "fid": fid,
             "profile": opt("--profile", ""), "answer": {"clips": keep, "rejected": ans.get("rejected", [])}, "meta": meta}],
             "rejected_by_agent": sorted(rej)}
    json.dump(plans, open(outp, "w"), indent=1, ensure_ascii=False)
    print(f"plan: {len(keep)} clips ready_to_render of {len(top)} candidates (agent rejected {len(rej)}; dropped {len(top) - len(keep) - 0})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
