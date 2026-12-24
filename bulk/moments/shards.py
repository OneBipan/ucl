"""Winpack shard plan (stage=render from_moments=true, 2026-12-24; research timing.md section 5.2 design A).

The moment windows that winpack analyses (merge_windows with the analysis tail pad, exactly the windows run() uses) are
split over N parallel shard jobs:
  cost(window) = FIXED_S + PER_S * seconds        (3 s fetch + 0.125 s of coarse map + ASR per source second, measured
                                                    on the TJR whole-source analyse: coarse 199 s + ASR 363 s / 4492 s)
  N = clamp(ceil(total cost / TARGET_S), 1, min(windows, CAP))   (TARGET_S 40 s ~ one heavy job's start-up; CAP 20 jobs)
  LPT: windows sorted by cost, longest first, each to the shard with the least cost so far (within 4/3 of optimal).
Inside a shard the windows run longest first, the next one prefetched while the current one is analysed (winpack.analyse).
shards.json (in the moments dir, encrypted with it) + a public summary (counts and seconds only).
CLI: python -m bulk.moments shards <moments_dir> [--campaign C] [--overrides-env V] [--github-output FILE] [--target-s S]
(--target-s: a smaller per-shard target, for tests / simulations; the workflow uses the default 40 s)"""
import json, math, os

from ..util import dump_json, load_json

VERSION = "ucl-winshards-1"
FIXED_S, PER_S, TARGET_S, CAP = 3.0, 0.125, 40.0, 20


def cost(w): return round(FIXED_S + PER_S * (float(w["b"]) - float(w["a"])), 3)


def lpt(windows, n):
    bins = [{"k": k, "windows": [], "cost_s": 0.0} for k in range(n)]
    for w in sorted(windows, key=lambda w: (-cost(w), w["i"])):
        b = min(bins, key=lambda b: (b["cost_s"], b["k"])); b["windows"].append(w); b["cost_s"] = round(b["cost_s"] + cost(w), 3)
    return bins


def plan(fetch_plan, dur, S, target_s=TARGET_S, cap=CAP):
    from .winpack import merge_windows, tail_pad
    ws = merge_windows(fetch_plan, tail=tail_pad(S), dur=dur)
    total = round(sum(cost(w) for w in ws), 3)
    n = max(1, min(len(ws) or 1, int(cap), int(math.ceil(total / float(target_s))) if total else 1))
    bins = lpt(ws, n) if ws else [{"k": 0, "windows": [], "cost_s": 0.0}]
    lb = max([total / n] + [cost(w) for w in ws]) if ws else 0.0
    return {"version": VERSION, "n": n, "shards": bins, "windows": len(ws), "cost_total_s": total, "max_shard_cost_s": max(b["cost_s"] for b in bins),
            "lower_bound_s": round(lb, 3), "analysed_s": round(sum(w["b"] - w["a"] for w in ws), 2),
            "model": {"fixed_s": FIXED_S, "per_s": PER_S, "target_s": target_s, "cap": cap, "tail_pad_s": tail_pad(S)}}


def load(mdir): return load_json(os.path.join(mdir, "shards.json"))


def windows_of(sh, k):
    return next((b["windows"] for b in sh["shards"] if b["k"] == k), [])


def all_windows(sh):
    return sorted((w for b in sh["shards"] for w in b["windows"]), key=lambda w: w["i"])


def public(sh):
    """Counts and seconds only (no text, no url)."""
    return {"version": sh["version"], "n": sh["n"], "windows": sh["windows"], "analysed_s": sh["analysed_s"], "cost_total_s": sh["cost_total_s"],
            "max_shard_cost_s": sh["max_shard_cost_s"], "lower_bound_s": sh["lower_bound_s"],
            "per_shard": [{"k": b["k"], "windows": len(b["windows"]), "cost_s": b["cost_s"], "seconds": round(sum(w["b"] - w["a"] for w in b["windows"]), 2)}
                          for b in sh["shards"]], "model": sh["model"]}


def main(a):
    from .. import spec as SP
    if not a: print(__doc__); return 2
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    mdir = a[0]; ov = os.environ.get(opt("--overrides-env"), "") if opt("--overrides-env") else opt("--overrides", "")
    S = SP.resolve(opt("--campaign", "_default"), None, ov)
    fp = load_json(os.path.join(mdir, "fetch_plan.json")); dur = float(load_json(os.path.join(mdir, "moments.json"))["dur"])
    sh = plan(fp, dur, S, target_s=float(opt("--target-s", TARGET_S))); dump_json(sh, os.path.join(mdir, "shards.json")); dump_json(public(sh), os.path.join(mdir, "shards_public.json"))
    if opt("--github-output"):
        with open(opt("--github-output"), "a") as f: f.write("shards=" + json.dumps([b["k"] for b in sh["shards"]]) + "\n")
    print(json.dumps(public(sh))); return 0
