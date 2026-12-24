"""Moments -> render bridge (2026-12-24): fetch ONLY the moment windows, analyse ONLY those windows, write a pack in the
layout every later stage already reads, rebuild the candidates on the window transcript.

Why: bulk/plan.py (engine planner) and the render job (ucl/sections.py subjob, ucl/produce.py, bulk/qa_output.py) read an
evidence pack (`decisions/analysis_<fid>.json`, `cache/<fid>_words.json`, `cache/media_map_<fid>.json`,
`cache/timeline_<fid>.json`, rules.json / job_state.json / understanding.json) that analyze.yml makes from the WHOLE source.
This module makes the same files from the fetched windows only, all times in SOURCE seconds:

  fetch_plan.json windows (padded fetch_a..fetch_b, merged when they touch)
    -> fetch each window with the engine's own section fetch (ucl/sections.fetch_section: HLS segments / yt-dlp
       --download-sections), at the source's analysis format (low-res proxy; render fetches its own full-quality section)
    -> per window: engine mediamap.coarse (cuts, silences, loudness) + engine ASR (universal.get_words), shifted by the
       window's real start (HLS snaps outward to segment edges; the fetch reports the real start)
    -> window footage deleted at once (never cached, never uploaded)
    -> pack: words (de-duplicated where windows overlap), media_map (whole-source duration, cuts / silences from the
       windows, `coverage` = the analysed windows), timeline rows for the windows, analysis_<fid>.json (version
       ucl-winpack-1, dur = whole source, windows, coverage share), rules / job_state / understanding via the engine's own
       ucl.analyze._job_files (same rules an analyze pack gets)
    -> signals_win.json {"series": {"audio_db": per-second dBFS, None outside the windows}} for plan.py --signals
       (length restore + endings read it; None = unknown, both already skip None)
    -> candidates_win.json: fetchplan.candidates() again with the window words (sentence snap, text, cues, compliance).
       A candidate that fails campaign compliance is NOT planned (there is no agent step inside one render run; in the
       discover flow it would go to the agent): it is listed in winpack.json `dropped_compliance` (count) and
       candidates_win.json `dropped_compliance` (ids). Uncertain but compliant candidates are planned (as in the discover
       flow) and listed in agent_request_win.json for a later look.

Pure parts (merge_windows, shift_*, build_pack, recandidates, summary) are stdlib and tested offline with fake fetch /
coarse / asr functions; `run()` takes the engine functions (runner only).
CLI: python -m bulk.moments winpack <engine_dir> <job.json> <moments_dir> <job_dir> --source ID --campaign C
     [--overrides-env VAR] [--work DIR]   -> <job_dir> (pack), <moments_dir>/{candidates_win.json, signals_win.json,
     winpack.json (verdict-style), agent_request_win.json}"""
import json, math, os, re, shutil, sys, time

from ..util import dump_json, load_json

VERSION = "ucl-winpack-1"
ANALYSIS_FORMAT = "360p/360p30/best[height<=360][ext=mp4]/best[height<=360]"     # = ucl/analyze.py analysis_format default
JOIN_GAP_S = 1.0                                                                   # = ucl/sections.py merge gap


def tail_pad(S):
    """Extra analysed seconds after each window: plan.py may extend a clip past the moment window (finish_thought up to
    cuts.finish_thought.max_extend_s, then the ending tail), so the transcript must reach that far. = max_extend_s + 2."""
    ft = ((S or {}).get("cuts") or {}).get("finish_thought") or {}
    return float(ft.get("max_extend_s", 8.0)) + 2.0 if ft.get("enabled", True) else 2.0


def merge_windows(plan, gap=JOIN_GAP_S, tail=0.0, dur=None):
    """fetch_plan windows -> [{"a", "b", "moments": [...], "keys": [...]}] on the padded fetch edges (+ `tail` s after,
    held inside the source), merged when < gap apart."""
    hi = (lambda x: min(float(dur), x)) if dur else (lambda x: x)
    rows = sorted(({"a": float(w["fetch_a"]), "b": hi(float(w["fetch_b"]) + tail), "moments": list(w.get("moments") or []),
                    "keys": [w.get("cache_key")]} for w in plan.get("windows") or []), key=lambda r: r["a"])
    out = []
    for r in rows:
        if out and r["a"] <= out[-1]["b"] + gap:
            out[-1]["b"] = max(out[-1]["b"], r["b"]); out[-1]["moments"] += r["moments"]; out[-1]["keys"] += r["keys"]
        else: out.append(dict(r))
    for i, r in enumerate(out): r["i"] = i; r["a"] = round(r["a"], 2); r["b"] = round(r["b"], 2)
    return out


def shift_words(words, a, lo=None, hi=None):
    """Window-local words -> source time; keep words inside [lo, hi] (source time) when given."""
    out = []
    for w in (words.get("words", []) if isinstance(words, dict) else words or []):
        s, e = round(float(w["s"]) + a, 3), round(float(w["e"]) + a, 3)
        if lo is not None and s < lo - 0.01: continue
        if hi is not None and e > hi + 0.01: continue
        out.append(dict(w, s=s, e=e))
    return out


def dedupe_words(words):
    """Overlapping windows hear the same word twice: keep the first, drop any later word starting before the kept end."""
    out = []
    for w in sorted(words, key=lambda w: (w["s"], w["e"])):
        if out and w["s"] < out[-1]["e"] - 0.05: continue
        out.append(w)
    return out


def per_second_db(rows, dur):
    """[(a, db_10hz list)] -> per-second mean dBFS over the whole source, None where nothing was analysed."""
    n = int(math.ceil(dur)); acc = [[] for _ in range(n)]
    for a, db in rows:
        for k, v in enumerate(db or []):
            t = int(a + k / 10.0)
            if 0 <= t < n and v is not None: acc[t].append(float(v))
    return [round(sum(x) / len(x), 1) if x else None for x in acc]


def timeline_rows(win_rows, words, step=10):
    """10 s rows (engine timeline shape) for the analysed windows only."""
    starts = sorted(w["s"] for w in words); rows = []
    from bisect import bisect_left
    for r in win_rows:
        a = r["a"]
        while a < r["b"] - 0.5:
            b = min(r["b"], a + step); db = [v for k, v in enumerate(r.get("db_10hz") or []) if a <= r["a"] + k / 10.0 < b]
            nw = bisect_left(starts, b) - bisect_left(starts, a)
            rows.append({"s": round(a, 2), "e": round(b, 2), "loud_db": round(sum(db) / len(db), 1) if db else None, "onset_max": None,
                         "motion": None, "cuts": sum(1 for c in r.get("cuts") or [] if a <= c < b), "wpm": round(nw * 60 / max(1e-6, b - a)),
                         "chat_x": 0, "window": r["i"]})
            a = b
    return rows


def build_pack(jd, fid, dur, win_rows, job_spec=None, src_id=None, job_files=None):
    """Write the pack files for `fid` into job dir `jd` from analysed windows (source time). win_rows:
    [{"i", "a", "b", "words", "cuts", "silences", "db_10hz", "probe": {w, h, fps, has_audio}, "secs": {...}, "status"}]
    job_files(spec, jd) = the engine's ucl.analyze._job_files (rules / job_state / understanding / decision_request);
    without it minimal stand-ins are written (offline tests). -> analysis dict."""
    for d in ("cache", "decisions"): os.makedirs(os.path.join(jd, d), exist_ok=True)
    if job_files and job_spec is not None:
        src = next(s for s in job_spec["sources"] if s["id"] == src_id)
        sp = {**job_spec, **{k: v for k, v in src.items() if k in ("requirements", "rules", "brand", "facts", "clips_per_source")}}
        job_files(sp, os.path.abspath(jd))
    else:
        bp = os.path.join(jd, "brief.txt"); open(bp, "w").close()
        dump_json({}, os.path.join(jd, "rules.json"))
        dump_json({"argv": [bp, os.path.join(jd, "footage"), jd], "prepared_by": "bulk/moments/winpack.py"}, os.path.join(jd, "job_state.json"))
        dump_json({"route": "mixed"}, os.path.join(jd, "understanding.json"))
        dump_json({"route": "mixed", "k": 2, "candidates": []}, os.path.join(jd, "decisions", "decision_request.json"))
    ok = [r for r in win_rows if r.get("status") == "ok"]
    words = dedupe_words([w for r in ok for w in r["words"]])
    dump_json(words, os.path.join(jd, "cache", f"{fid}_words.json"), indent=None)
    pr = next((r["probe"] for r in ok if r.get("probe")), {}) or {}
    cov = [[r["a"], r["b"]] for r in ok]; cov_s = round(sum(b - a for a, b in cov), 2)
    mm = {"version": VERSION, "source": {"path": "", "dur": round(dur, 3), "w": pr.get("w"), "h": pr.get("h"), "fps": pr.get("fps"),
                                         "has_audio": pr.get("has_audio", True), "key": f"winpack:{fid}", "analysed": "moment windows only"},
          "cuts": sorted(round(c, 2) for r in ok for c in r.get("cuts") or []),
          "audio": {"silences": sorted([round(s, 2), round(e, 2)] for r in ok for s, e in r.get("silences") or [])},
          "windows": {}, "coverage": cov, "quality": {"flags": []}, "transcript": {"words": len(words)}}
    dump_json(mm, os.path.join(jd, "cache", f"media_map_{fid}.json"), indent=None)
    dump_json(timeline_rows(ok, words), os.path.join(jd, "cache", f"timeline_{fid}.json"), indent=None)
    db_all = [v for r in ok for v in r.get("db_10hz") or []]
    active = round(sum(1 for v in db_all if v > -40) / len(db_all), 3) if db_all else 0.0
    an = {"version": VERSION, "fid": fid, "dur": round(dur, 2), "src": f"winpack:{fid}",
          "signals": {"audio_active": active, "face_frames": 0, "multi_face_frames": 0, "text_tokens": 0,
                      "wpm": round(len(words) * 60 / max(1.0, cov_s))},
          "decisions": [{"capability": "asr", "on": True, "why": "moment windows: ASR on every fetched window"},
                        {"capability": "faces", "on": False, "why": "not measured here; the render job's framing router measures faces per clip"},
                        {"capability": "ocr", "on": False, "why": "not measured here; output QA reads the rendered clip"}],
          "detectors": ["sheet"], "windows": [{"id": f"W{r['i'] + 1}", "s": r["a"], "e": r["b"]} for r in ok],
          "coverage_s": cov_s, "coverage_share": round(cov_s / max(dur, 1e-6), 4), "quality_flags": [],
          "timing_s": {k: round(sum((r.get("secs") or {}).get(k, 0) for r in win_rows), 1) for k in ("fetch", "coarse", "asr")}}
    dump_json(an, os.path.join(jd, "decisions", f"analysis_{fid}.json"))
    return an, words


def recandidates(mdir, words, S):
    """moments.json + fetch_plan.json -> candidates rebuilt on the window words (bulk/moments/fetchplan.candidates)."""
    from . import fetchplan as FP
    mj = load_json(os.path.join(mdir, "moments.json")); plan = load_json(os.path.join(mdir, "fetch_plan.json"))
    res = {"moments": mj["moments"], "dur": mj["dur"], "signals_used": (mj.get("signals") or {}).get("used", [])}
    C = FP.candidates(res, words, S, plan)
    keep = [c for c in C["candidates"] if (c.get("compliance") or {}).get("ok", True)]
    drop = [c["id"] for c in C["candidates"] if c not in keep]
    for r, c in enumerate(sorted(keep, key=lambda c: c["rank"]), 1): c["rank"] = r
    C["candidates"] = keep; C["selected"] = len(keep); C["dropped_compliance"] = drop
    C["source"] = "bulk/moments winpack (moment windows, window transcript)"
    return C


def _engine_fns(engine, fetch, coarse, asr, job_files):
    if engine and engine not in sys.path: sys.path.insert(0, engine)
    if engine: os.chdir(engine)                       # same cwd as analyze.yml runs ucl/analyze.py (engine root)
    if fetch is None:
        import ucl.sections as SEC; fetch = SEC.fetch_section
    if coarse is None:
        import mediamap; coarse = mediamap.coarse
    if asr is None:
        import universal as UV; asr = UV.get_words
    if job_files is None and engine:
        import ucl.analyze as AN; job_files = AN._job_files
    return fetch, coarse, asr, job_files


def analyse(windows, fsrc, source, dur, work, fetch, coarse, asr, prefetch=True):
    """Fetch + coarse + ASR each window (source time). prefetch: window i+1 downloads (network-bound, one thread) while
    window i is analysed (CPU). -> (rows, errors). A failed window keeps the others; its message goes to errors only."""
    from concurrent.futures import ThreadPoolExecutor
    os.makedirs(work, exist_ok=True); rows, errs = [], []
    outp = lambda w: os.path.join(work, f"{source}_mw{w['i'] + 1:02d}.mp4")
    def get(w):
        t = time.time(); g = fetch(fsrc, w["a"], w["b"], outp(w)); return g, round(time.time() - t, 1)
    ex = ThreadPoolExecutor(max_workers=1) if prefetch else None
    fut = ex.submit(get, windows[0]) if (ex and windows) else None
    try:
        for n, w in enumerate(windows):
            r = {"i": w["i"], "a": w["a"], "b": w["b"], "moments": w.get("moments", []), "keys": w.get("keys", []), "status": "ok", "secs": {}}
            out = outp(w)
            try:
                if ex:
                    cur = fut; fut = ex.submit(get, windows[n + 1]) if n + 1 < len(windows) else None
                    got, r["secs"]["fetch"] = cur.result()
                else: got, r["secs"]["fetch"] = get(w)
                a0 = float(got.get("a", w["a"])); b0 = float(got.get("b", w["b"])); path = got.get("path", out)
                r["a"], r["b"], r["bytes"] = round(a0, 2), round(min(dur, b0), 2), got.get("bytes")
                t = time.time(); m, _ = coarse(path); r["secs"]["coarse"] = round(time.time() - t, 1)
                src_info = m.get("source") or {}
                r["probe"] = {k: src_info.get(k) for k in ("w", "h", "fps", "has_audio")}
                r["cuts"] = [round(float(c) + a0, 2) for c in m.get("cuts") or []]
                r["silences"] = [[round(float(s) + a0, 2), round(float(e) + a0, 2)] for s, e in (m.get("audio") or {}).get("silences") or []]
                r["db_10hz"] = list((m.get("audio") or {}).get("db_10hz") or [])
                t = time.time(); lw = asr(path, os.path.join(work, f"{source}_mw{w['i'] + 1:02d}_words.json")); r["secs"]["asr"] = round(time.time() - t, 1)
                r["words"] = shift_words(lw, a0, hi=min(dur, b0))
            except Exception as e:                    # message may carry a url / page text: encrypted log only
                r["status"] = f"failed: {type(e).__name__}"; errs.append({"window": w["i"], "error": f"{type(e).__name__}: {e}"[:2000]})
            finally:
                for p in (out, out + ".d"):
                    if os.path.isdir(p): shutil.rmtree(p, ignore_errors=True)
                    elif os.path.exists(p): os.remove(p)
            rows.append(r)
    finally:
        if ex: ex.shutdown(wait=True)
        for w in windows:                             # a prefetched window never analysed (error path): delete it too
            for p in (outp(w), outp(w) + ".d"):
                if os.path.isdir(p): shutil.rmtree(p, ignore_errors=True)
                elif os.path.exists(p): os.remove(p)
    return rows, errs


def finish(rows, mdir, jd, source, S, dur, job=None, job_files=None):
    """Analysed rows (all windows, any order) -> pack in jd, signals_win.json, candidates_win.json, agent_request_win.json,
    winpack.json (verdict-style). -> summary."""
    rows = sorted(rows, key=lambda r: r["i"])
    an, words = build_pack(jd, source, dur, rows, job, source, job_files)
    dump_json({"version": "ucl-signals-1", "series": {"audio_db": per_second_db([(r["a"], r.get("db_10hz")) for r in rows if r["status"] == "ok"], dur)},
               "sources": {"audio_db": "moment windows only (bulk/moments/winpack.py); None outside them"}},
              os.path.join(mdir, "signals_win.json"), indent=None)
    C = recandidates(mdir, words, S)
    dump_json(C, os.path.join(mdir, "candidates_win.json"))
    from .. import discover as D
    rq = D.agent_request(C, "winpack", source)
    if rq: dump_json(rq, os.path.join(mdir, "agent_request_win.json"))
    summ = summary(rows, an, C, dur)
    dump_json(summ, os.path.join(mdir, "winpack.json"))
    return summ


def _setup(engine, job_json, mdir, source, S):
    job = load_json(job_json); src = next(s for s in job["sources"] if s["id"] == source)
    fsrc = dict(src, production_format=src.get("analysis_format", ANALYSIS_FORMAT))     # low-res: analysis only
    mj = load_json(os.path.join(mdir, "moments.json")); plan = load_json(os.path.join(mdir, "fetch_plan.json"))
    dur = float(mj["dur"])
    return job, fsrc, plan, dur


def run(engine, job_json, mdir, jd, source, S, work, fetch=None, coarse=None, asr=None, job_files=None, log=None, prefetch=True):
    """Serial (one job): fetch + analyse every window, write the pack, candidates_win.json, signals_win.json, winpack.json.
    fetch(src, a, b, out) -> {"a", "b", "path"}; coarse(path) -> (map, _); asr(path, cache_path) -> words; job_files(spec, jd)."""
    job_json, mdir, jd, work = (os.path.abspath(x) for x in (job_json, mdir, jd, work))
    if log: log = os.path.abspath(log)
    fetch, coarse, asr, job_files = _engine_fns(engine, fetch, coarse, asr, job_files)
    job, fsrc, plan, dur = _setup(engine, job_json, mdir, source, S)
    rows, errs = analyse(merge_windows(plan, tail=tail_pad(S), dur=dur), fsrc, source, dur, work, fetch, coarse, asr, prefetch)
    if log: dump_json(errs, log)
    return finish(rows, mdir, jd, source, S, dur, job, job_files)


def run_shard(engine, job_json, mdir, k, out_dir, source, S, work, fetch=None, coarse=None, asr=None, prefetch=True):
    """One shard of shards.json (bulk/moments/shards.py): analyse its windows only -> out_dir/winrows_<k>.json (rows with
    words: encrypted artifact) + winerr_<k>.json. -> {"k", "windows", "ok", "secs"} (counts only)."""
    from . import shards as SH
    job_json, mdir, out_dir, work = (os.path.abspath(x) for x in (job_json, mdir, out_dir, work))
    fetch, coarse, asr, _ = _engine_fns(engine, fetch, coarse, asr, False)
    job, fsrc, plan, dur = _setup(engine, job_json, mdir, source, S)
    sh = SH.load(mdir); mine = SH.windows_of(sh, k)
    t = time.time(); rows, errs = analyse(mine, fsrc, source, dur, work, fetch, coarse, asr, prefetch)
    os.makedirs(out_dir, exist_ok=True)
    dump_json({"version": SH.VERSION, "k": k, "rows": rows}, os.path.join(out_dir, f"winrows_{k}.json"), indent=None)
    dump_json(errs, os.path.join(out_dir, f"winerr_{k}.json"))
    return {"k": k, "windows": len(mine), "ok": sum(r["status"] == "ok" for r in rows), "secs": round(time.time() - t, 1),
            "timing_s": {x: round(sum((r.get("secs") or {}).get(x, 0) for r in rows), 1) for x in ("fetch", "coarse", "asr")}}


def join(engine, job_json, mdir, jd, rows_dir, source, S, job_files=None):
    """Join the shard rows (rows_dir/winrows_*.json) -> the same pack + files as run(). A window of shards.json with no row
    (its shard job failed or uploaded nothing) is recorded as failed ('shard missing'); the others are kept."""
    from . import shards as SH
    job_json, mdir, jd, rows_dir = (os.path.abspath(x) for x in (job_json, mdir, jd, rows_dir))
    _, _, _, job_files = _engine_fns(engine, False, False, False, job_files)
    job, _, plan, dur = _setup(engine, job_json, mdir, source, S)
    got = {}
    for f in sorted(os.listdir(rows_dir)) if os.path.isdir(rows_dir) else []:
        if re.fullmatch(r"winrows_\d+\.json", f):
            for r in load_json(os.path.join(rows_dir, f)).get("rows") or []: got[r["i"]] = r
    sh = SH.load(mdir); rows = []
    for w in SH.all_windows(sh):
        rows.append(got.get(w["i"]) or {"i": w["i"], "a": w["a"], "b": w["b"], "moments": w.get("moments", []), "keys": w.get("keys", []),
                                       "status": "failed: shard missing", "secs": {}})
    summ = finish(rows, mdir, jd, source, S, dur, job, job_files)
    summ["shards"] = {"n": sh["n"], "rows_found": len(got), "missing_windows": [r["i"] for r in rows if r["status"] == "failed: shard missing"]}
    dump_json(summ, os.path.join(mdir, "winpack.json"))
    return summ


def clamp_plans(plans_path, jd, fid):
    """Safety net after bulk/plan.py: a beat must lie in analysed footage (media_map coverage). A beat end past its
    window's coverage is trimmed to it; a beat starting outside every window is dropped; a clip left without beats is
    dropped (and its meta row marked). Never lengthens anything. -> counts."""
    mm = load_json(os.path.join(jd, "cache", f"media_map_{fid}.json")); cov = [tuple(x) for x in mm.get("coverage") or []]
    P = load_json(plans_path); n = {"trimmed": 0, "beats_dropped": 0, "clips_dropped": 0}
    for it in P.get("items") or []:
        keep, metas = [], [m for m in it.get("meta") or [] if "rank" in m]
        for ci, c in enumerate(it["answer"]["clips"]):
            beats = []
            for b in c.get("beats") or []:
                mt = re.match(r"\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)", str(b.get("span")))
                if not mt: beats.append(b); continue
                a, e = float(mt.group(1)), float(mt.group(2))
                w = next(((lo, hi) for lo, hi in cov if lo - 0.05 <= a <= hi), None)
                if not w: n["beats_dropped"] += 1; continue
                if e > w[1] + 0.05:
                    b = dict(b, span=f"{a:.2f}-{w[1]:.2f}", why=(str(b.get("why", "")) + " | trimmed to the analysed window")[:160]); n["trimmed"] += 1
                if float(b["span"].split("-")[1]) - a > 0.3: beats.append(b)
                else: n["beats_dropped"] += 1
            if beats:
                c["beats"] = beats; keep.append(c)
            else:
                n["clips_dropped"] += 1
                if ci < len(metas): metas[ci]["dropped"] = ["no beat inside the analysed moment windows"]; metas[ci].pop("rank", None)
        it["answer"]["clips"] = keep
    dump_json(P, plans_path)
    return n


def summary(rows, an, C, dur):
    """Verdict-style: counts and seconds only (no text, no url)."""
    ok = [r for r in rows if r["status"] == "ok"]
    return {"version": VERSION, "dur_s": round(dur, 2), "windows": len(rows), "windows_ok": len(ok),
            "windows_failed": [{"i": r["i"], "status": r["status"]} for r in rows if r["status"] != "ok"],
            "analysed_s": an["coverage_s"], "analysed_share": an["coverage_share"], "words": sum(len(r.get("words") or []) for r in ok),
            "timing_s": an["timing_s"], "bytes": sum(r.get("bytes") or 0 for r in ok),
            "candidates": C["selected"], "dropped_compliance": len(C.get("dropped_compliance") or []),
            "verdict": "OK" if ok and C["selected"] else ("NO_WINDOWS" if not ok else "NO_CANDIDATES")}


def main(a):
    from .. import spec as SP
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    if len(a) < 4 or not opt("--source"): print(__doc__); return 2
    eng, jj, mdir, jd = a[:4]; src = opt("--source")
    if not SP._name_ok(src): print("bad --source", file=sys.stderr); return 2
    ov = os.environ.get(opt("--overrides-env"), "") if opt("--overrides-env") else opt("--overrides", "")
    S = SP.resolve(opt("--campaign", "_default"), None, ov)
    if not (S.get("moments") or {}).get("enabled"):
        print(f"moments.enabled is false for campaign {S.get('campaign')!r}", file=sys.stderr); return 2
    summ = run(eng, jj, mdir, jd, src, S, opt("--work", os.path.join(jd, "footage")), log=opt("--log"))
    print(json.dumps(summ)); return 0 if summ["verdict"] == "OK" else 1


def _spec_src(a):
    from .. import spec as SP
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    src = opt("--source")
    if not src or not SP._name_ok(src): raise SystemExit("bad --source")
    ov = os.environ.get(opt("--overrides-env"), "") if opt("--overrides-env") else opt("--overrides", "")
    return SP.resolve(opt("--campaign", "_default"), None, ov), src, opt


def main_shard(a):
    """winpack-shard <engine> <job.json> <moments_dir> <k> <out_dir> --source ID --campaign C [--overrides-env V] [--work D]"""
    if len(a) < 5: print(main_shard.__doc__); return 2
    S, src, opt = _spec_src(a); eng, jj, mdir, k, od = a[:5]
    r = run_shard(eng, jj, mdir, int(k), od, src, S, opt("--work", os.path.join(od, "work")))
    print(json.dumps(r)); return 0


def main_join(a):
    """winpack-join <engine> <job.json> <moments_dir> <job_dir> <rows_dir> --source ID --campaign C [--overrides-env V]"""
    if len(a) < 5: print(main_join.__doc__); return 2
    S, src, opt = _spec_src(a); eng, jj, mdir, jd, rd = a[:5]
    summ = join(eng, jj, mdir, jd, rd, src, S)
    print(json.dumps(summ)); return 0 if summ["verdict"] == "OK" else 1
