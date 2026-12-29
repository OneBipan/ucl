"""Scored moments -> fetch plan + candidates (pure, stdlib).

fetch_plan.json  {"version", "source", "pad_s", "windows": [{"i", "a", "b", "secs", "moments", "seg_key", "cache_key",
                  "fetch_a", "fetch_b"}], "total_s", "budget_s"}
                 seg_key = bulk.util.seg_key(source, a, b) = the formula bulk.yml's render matrix uses (sha1 of
                 "<source>:<a>-<b>" of a clip's beat spans), so a window fetched once is the seg-v1-<key> cache entry.
fetch_answer.json the input `ucl/sections.py fetch <job.json> <src> <job_dir> <fid> <answer.json> <out_dir>` accepts:
                 {"clips": [{"title": "moment window N", "beats": [{"span": "a-b"}]}]}; sections.py adds its own 3 s pad
                 (fetch_a / fetch_b record it) and merges windows < 1 s apart.
fetch_sections.sh yt-dlp --download-sections lines for the same padded windows; the source url is NOT written: the
                 script reads it from $SOURCE_URL (job specs are encrypted; nothing here names the source).
candidates.json  bulk/discover.py's candidate format (id, rank, s, e, peak, score, category, families, signals, cues,
                 reason, text, compliance, confidence, uncertain, uncertain_why) so bulk/plan.py reads it unchanged."""
import math, re, shlex

from ..util import seg_key
from .. import discover as D

SECTIONS_PAD_S = 3.0          # ucl/sections.py clip_window pad (engine), recorded so the plan says what is really fetched
FORMAT = "1080p60/1080p/best[height<=1080][ext=mp4]/best[height<=1080]"     # ucl/sections.py production_format default


def fetch_plan(res, source, dur):
    wins = []
    for i, w in enumerate(res["windows"]):
        a, b = round(w["a"], 2), round(w["b"], 2)
        k = seg_key(source, a, b)
        wins.append({"i": i, "a": a, "b": b, "secs": round(b - a, 2), "moments": w["moments"], "seg_key": k, "cache_key": f"seg-v1-{k}",
                     "fetch_a": round(max(0.0, a - SECTIONS_PAD_S), 2), "fetch_b": round(min(dur, b + SECTIONS_PAD_S), 2)})
    return {"version": "ucl-moments-fetch-1", "source": source, "pad_s": SECTIONS_PAD_S, "windows": wins,
            "total_s": round(sum(w["fetch_b"] - w["fetch_a"] for w in wins), 2), "budget_s": res["budget_s"],
            "share_of_source": round(sum(w["fetch_b"] - w["fetch_a"] for w in wins) / max(dur, 1e-6), 4)}


def fetch_answer(plan):
    return {"version": "ucl-moments-fetch-answer-1",
            "clips": [{"title": f"moment window {w['i'] + 1}", "beats": [{"span": f"{w['a']:.2f}-{w['b']:.2f}"}], "moments": w["moments"]}
                      for w in plan["windows"]]}


def fetch_commands(plan, fmt=FORMAT, out_dir="seg"):
    src = re.sub(r"[^A-Za-z0-9_-]", "_", plan["source"])
    lines = ["#!/usr/bin/env bash", "# moment windows only (bulk/moments); the url comes from the environment, never from this file",
             'set -euo pipefail; : "${SOURCE_URL:?set SOURCE_URL}"', f"mkdir -p {shlex.quote(out_dir)}"]
    for w in plan["windows"]:
        out = f"{out_dir}/{src}_w{w['i'] + 1:02d}_{int(w['fetch_a'])}.mp4"
        lines.append("yt-dlp --no-progress -f " + shlex.quote(fmt) + f" --download-sections '*{w['fetch_a']:.2f}-{w['fetch_b']:.2f}'"
                     f" --merge-output-format mp4 -N 4 -o {shlex.quote(out)} \"$SOURCE_URL\"   # {w['cache_key']} moments {','.join(w['moments'])}")
    return "\n".join(lines) + "\n"


def _snap(words, s, e, lo, hi):
    """Clip edges to sentence edges inside [lo, hi] when captions exist."""
    if not words: return s, e
    S = D._sentences([w for w in words if lo <= w["s"] and w["e"] <= hi])
    st = [x["s"] for x in S if x["s"] <= s + 0.5]
    en = [x["e"] for x in S if x["e"] >= e - 0.5]
    return (st[-1] if st else s), (en[0] if en else e)


def candidates(res, words, S, plan):
    """Kept moments -> candidates in bulk/discover.py's format. S = resolved spec (cuts, compliance, discovery)."""
    cuts = S.get("cuts") or {}; lo_len, hi_len = float(cuts.get("min_len", 10)), float(cuts.get("max_len", 70))
    lead, tail = float(D.DEFAULT["setup_s"]) + 2, float(D.DEFAULT["tail_s"]) + 2          # owner floor: >= 14 s lead-in, >= 7 s reaction
    ccfg = {"compliance": S.get("compliance") or {}}
    cpats = {k: re.compile(p, re.I) for k, p in D.CUES.items()}
    rows = []
    for m in res["moments"]:
        p = m["peak"]; wa, wb = m["window"]
        if m.get("clip"):                 # finders-v2 moment (bulk/moments/fv2.py): its own snapped edges, kept inside the window
            s, e = max(wa, float(m["clip"][0])), min(wb, float(m["clip"][1]))
        else:
            s, e = max(wa, p - lead), min(wb, p + tail)
            s, e = _snap(words, s, e, wa, wb)
        if e - s > hi_len: s = max(wa, p - min(lead, hi_len - tail)); e = min(wb, s + hi_len)
        if e - s < lo_len: e = min(wb, s + lo_len); s = max(wa, e - lo_len)
        text = " ".join(w["w"] for w in (words or []) if s <= w["s"] < e)
        cues = {}
        idx = [i for i, w in enumerate(words or []) if s <= w["s"] < e]
        for k, pat in cpats.items():
            hits = [[round(words[i]["s"], 1), mm.group(0)] for i in idx
                    for mm in [pat.match(" ".join(x["w"] for x in words[i:i + 3]).lower())] if mm]
            if hits: cues[k] = hits[:6]
        kind = max(cues, key=lambda k: len(cues[k]) * D.DEFAULT["cue_weights"].get(k, .5)) if cues else \
            ("chat_explosion" if "chat_velocity" in m["support"] else "audience_pick" if "audience" in m["families"] else "moment")
        comp = D.compliance(text, ccfg)
        lead_sig = sorted(m["signals"].items(), key=lambda kv: -kv[1])[:3]
        reason = "; ".join(f"{k} {v:.2f}" for k, v in lead_sig if v > 0) + f" | fused {m['fused']}, support {len(m['support'])}"
        why = []
        if len(m["support"]) <= 1: why.append("one signal only")
        if not words: why.append("no transcript yet (captions missing): text and compliance unchecked")
        if not comp["ok"]: why += comp["flags"]
        conf = round(max(0.05, min(0.95, 0.35 + 0.15 * len(m["support"]) + 0.3 * m["fused"] - (0.4 if not comp["ok"] else 0))), 2)
        rows.append({"id": m["id"], "rank": m["rank"], "s": round(s, 2), "e": round(e, 2), "peak": p, "score": m["score"], "category": kind,
                     "families": m["families"], "signals": m["signals"], "cues": cues, "reason": reason, "text": text, "compliance": comp,
                     "edges": "moment window (viewer clip edges when one covers the peak)", "confidence": conf,
                     "uncertain": (bool(why) and conf < 0.6) or not comp["ok"], "uncertain_why": why,
                     "fetch_window": m.get("fetch_window"), "seg_key": plan["windows"][m["fetch_window"]]["seg_key"] if m.get("fetch_window") is not None else None})
    return {"version": "ucl-moments-candidates-1", "dur": res["dur"], "hours": round(res["dur"] / 3600, 3), "selected": len(rows),
            "signals_available": res["signals_used"], "source": "bulk/moments (moment-first ingest)", "candidates": rows,
            "per_hour_rate": round(len(rows) / max(res["dur"] / 3600, 1e-6), 1)}
