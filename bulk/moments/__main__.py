"""python -m bulk.moments <command>

  signals [--campaign C] [--overrides O]          every moment signal: on/off, weight, platforms, status (no network)
  collect <url|-> <inputs_dir> [--url-file F] [--campaign C] [--overrides O] [--overrides-env VAR] [--dur S]
                                                  runner only (network): metadata, captions, chat, viewer clips, audio dB
  run <inputs_dir> <out_dir> --source ID [--campaign C] [--overrides O] [--overrides-env VAR] [--dur S] [--job-id J] [--force]
                                                  -> moments.json, fetch_plan.json, fetch_answer.json, fetch_sections.sh,
                                                     candidates.json (+ agent_request.json), summary.json
  fv2 <out_dir> --source ID (--url-file F | --from-finders DIR) [--campaign C] [--overrides-env VAR] [--card card.json]
      [--job-id J] [--dur S] [--threads N] [--work D] [--force]
                                                  runner (network + models): finders-v2 pipeline (bulk/finders) instead of
                                                  collect + run, same output files (bulk/moments/fv2.py; switch
                                                  moments.finders_v2 / bulk.yml input finders=v2)
  winpack <engine_dir> <job.json> <moments_dir> <job_dir> --source ID [--campaign C] [--overrides-env VAR] [--work D] [--log F]
                                                  runner only (engine + network): fetch + analyse ONLY the moment windows ->
                                                  pack in <job_dir>, candidates_win.json, signals_win.json, winpack.json
                                                  (bulk/moments/winpack.py; render path stage=render from_moments=true)
  shards <moments_dir> [--campaign C] [--overrides-env VAR] [--github-output F]
                                                  winpack shard plan (LPT over N = ceil(cost / 40 s) <= 20 jobs) -> shards.json,
                                                  shards_public.json; F gets shards=[0, 1, ...] (bulk/moments/shards.py)
  winpack-shard <engine_dir> <job.json> <moments_dir> <k> <out_dir> --source ID [--campaign C] [--overrides-env VAR]
                                                  runner: analyse shard k's windows (next window prefetched) -> winrows_<k>.json
  winpack-join <engine_dir> <job.json> <moments_dir> <job_dir> <rows_dir> --source ID [--campaign C] [--overrides-env VAR]
                                                  runner: all shard rows -> the same pack + files as winpack
  clamp <plans.json> <job_dir> <fid>               after bulk/plan.py on a window pack: trim / drop beats outside the analysed
                                                  windows (never lengthens)
  summary <out_dir>                               print summary.json (verdict-style: counts, seconds, scores; no text, no url)

`run` refuses when the resolved spec has moments.enabled false (campaign / type decides; --force for a local look)."""
import json, os, sys

from .. import spec as SP
from .. import discover as D
from ..util import dump_json, load_json
from . import SIGNALS, VERSION, series as SE, score as SC, fetchplan as FP


def _opt(a, k, d=None): return a[a.index(k) + 1] if k in a else d


def _spec(a):
    ov = _opt(a, "--overrides", "")
    if "--overrides-env" in a: ov = os.environ.get(_opt(a, "--overrides-env"), "")
    return SP.resolve(_opt(a, "--campaign", "_default"), None, ov)


def signals_table(S):
    m = S.get("moments") or {}; rows = []
    for k, d in SIGNALS.items():
        c = (m.get("signals") or {}).get(k) or {}
        rows.append({"signal": k, "on": bool(c.get("enabled")) and float(c.get("weight", 0)) > 0, "weight": c.get("weight"),
                     "family": d["family"], "platforms": list(d["platforms"]), "status": d["status"], "doc": d["doc"]})
    return rows


def run(inputs, out, source, S, dur=None, job_id="job", force=False):
    m = S.get("moments") or {}
    if not m.get("enabled") and not force:
        raise SystemExit(f"moments.enabled is false for campaign {S.get('campaign')!r} (type {S.get('type') or '-'}); switch it on in the campaign / "
                         "type preset or the run overrides (moments.enabled=true)")
    I = SE.load_inputs(inputs)
    dur = float(dur or (I["info"] or {}).get("duration") or 0)
    if dur <= 0: raise SystemExit("source duration unknown: info.json duration or --dur")
    series, why, off = SE.build_all(I, dur, m, S)
    res = SC.score(series, dur, m, spans=I.get("clip_spans"))
    plan = FP.fetch_plan(res, source, dur)
    cands = FP.candidates(res, I.get("words"), S, plan)
    os.makedirs(out, exist_ok=True)
    moments = {"version": VERSION, "campaign": S.get("campaign"), "type": S.get("type"), "spec_sha256": SP.sha(S), "source": source,
               "dur": round(dur, 2), "signals": {"used": res["signals_used"], "weights": res["weights"], "why": why, "off": off},
               "settings": {k: v for k, v in m.items() if k != "signals"}, "fused_max": res.get("fused_max"),
               "moments": res["moments"], "dropped": res.get("dropped", []), "windows": res["windows"], "fetch_s": res["fetch_s"], "budget_s": res["budget_s"]}
    dump_json(moments, os.path.join(out, "moments.json"))
    dump_json(plan, os.path.join(out, "fetch_plan.json"))
    dump_json(FP.fetch_answer(plan), os.path.join(out, "fetch_answer.json"))
    with open(os.path.join(out, "fetch_sections.sh"), "w") as f: f.write(FP.fetch_commands(plan))
    dump_json(cands, os.path.join(out, "candidates.json"))
    rq = D.agent_request(cands, job_id, source)
    if rq: dump_json(rq, os.path.join(out, "agent_request.json"))
    summ = summary_of(moments, plan, cands, rq, I.get("collect"))
    dump_json(summ, os.path.join(out, "summary.json"))
    return summ


def summary_of(moments, plan, cands, rq, collect=None):
    """Verdict-style, non-sensitive: counts, seconds, scores, signal names and statuses. No transcript, chat, url or title."""
    return {"version": VERSION, "campaign": moments["campaign"], "type": moments["type"], "spec_sha256": moments["spec_sha256"],
            "dur_s": moments["dur"], "signals_used": moments["signals"]["used"], "signals_off": moments["signals"]["off"],
            "signals_missing": sorted(k for k in moments["signals"]["why"] if k not in moments["signals"]["used"]),
            "collect": {k: {kk: v.get(kk) for kk in ("status", "secs") if kk in v} for k, v in ((collect or {}).get("inputs") or {}).items()},
            "moments": len(moments["moments"]), "dropped": len(moments["dropped"]),
            "dropped_by": {r: sum(1 for x in moments["dropped"] if x.get("dropped") == r) for r in sorted({x.get("dropped") for x in moments["dropped"]})},
            "windows": [{"a": w["a"], "b": w["b"], "moments": len(w["moments"]), "cache_key": w["cache_key"]} for w in plan["windows"]],
            "fetch_s": plan["total_s"], "budget_s": plan["budget_s"], "share_of_source": plan["share_of_source"],
            "scores": [{"id": c["id"], "peak": c["peak"], "score": c["score"], "support": len(c["support"])} for c in moments["moments"]],
            "candidates": cands["selected"], "uncertain": len(rq["questions"]) if rq else 0,
            "verdict": "OK" if moments["moments"] else "NO_MOMENTS"}


def main(a):
    if not a or a[0] in ("-h", "--help"): print(__doc__); return 0
    try:
        if a[0] == "signals":
            S = _spec(a); m = S.get("moments") or {}
            print(f"moments.enabled={str(bool(m.get('enabled'))).lower()} campaign={S['campaign']} type={S.get('type') or '-'}")
            for r in signals_table(S):
                print(f"  {'ON ' if r['on'] else 'off'} {r['signal']:20s} w={r['weight']!s:4s} {r['family']:10s} {','.join(r['platforms']):26s} {r['status']}")
            return 0
        if a[0] == "collect" and len(a) >= 3:
            from .collect import collect
            url = a[1]
            if url == "-":                    # url from a file (runner: never on a command line or in a log)
                with open(_opt(a, "--url-file")) as f: url = f.read().strip()
            S = _spec(a); rep = collect(url, a[2], S.get("moments") or {}, float(_opt(a, "--dur")) if _opt(a, "--dur") else None)
            print(json.dumps({k: {kk: v.get(kk) for kk in ("status", "secs")} for k, v in rep["inputs"].items()})); return 0
        if a[0] == "run" and len(a) >= 3:
            src = _opt(a, "--source")
            if not src or not SP._name_ok(src): print("run needs --source <id> (letters, digits, _ -)", file=sys.stderr); return 2
            summ = run(a[1], a[2], src, _spec(a), _opt(a, "--dur"), _opt(a, "--job-id", "job"), "--force" in a)
            print(f"moments: {summ['moments']} kept, {summ['dropped']} dropped, {len(summ['windows'])} windows, fetch {summ['fetch_s']} s "
                  f"of {summ['dur_s']} s ({summ['share_of_source'] * 100:.1f} %), signals {','.join(summ['signals_used']) or '-'}, verdict {summ['verdict']}")
            return 0
        if a[0] == "fv2":
            from . import fv2 as F2
            return F2.main(a[1:])
        if a[0] == "winpack":
            from . import winpack as WP
            return WP.main(a[1:])
        if a[0] == "shards":
            from . import shards as SH
            return SH.main(a[1:])
        if a[0] == "winpack-shard":
            from . import winpack as WP
            return WP.main_shard(a[1:])
        if a[0] == "winpack-join":
            from . import winpack as WP
            return WP.main_join(a[1:])
        if a[0] == "clamp" and len(a) >= 4:
            from . import winpack as WP
            print(json.dumps(WP.clamp_plans(a[1], a[2], a[3]))); return 0
        if a[0] == "summary" and len(a) >= 2:
            print(json.dumps(load_json(os.path.join(a[1], "summary.json"), {}), indent=1)); return 0
    except SP.SpecError as ex:
        print(str(ex), file=sys.stderr); return 2
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
