"""Card path end to end: card + finder moments (+ local or fetched source sections) -> per clip
  <out>/<slug>_<k>/clip.mp4, clip.edl.json, verdict.json (bulk/qa_card), post_caption.txt/.json, report.json
  (+ clip_nosound.mp4 when audio.export_mute_copy), and <out>/summary.json ranked by rank_score (hard fails last).

usage: python -m bulk.card render <card> --moments moments.json [--source ID=PATH[@VOD_OFFSET_S]]... --out DIR
                                  [--max N] [--only K] [--threads N] [--fetch]
  moments.json = finder output (docs/CARD_SCHEMA.md): [{source_id, start_s, end_s, peak_s, score, why, hook?, url?}]
                 or {"moments": [...]}. For a music_edit card the moments are the footage pool and each edit uses them
                 all (--max = number of edits).
  --source ID=PATH@OFF  the local file for source ID holds the VOD from OFF seconds (a fetched section); default OFF 0.
  --fetch               moments with a url and no local source are fetched (bulk/fetch.py, only the needed section).
  --pool N              music_edit: use the N best moments as the footage pool (default 10).
Nothing is retried: a clip that errors is written to summary.json with its error and the run goes on."""
import json, os, shutil, sys, tempfile, time, traceback

from . import card as C, card_edl as CE, media as MD, qa_card as QA, post_caption as PC

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def configure_fonts():
    from . import caption_styles as CS
    with open(os.path.join(REPO, "presets", "_default", "fonts.json")) as f: fonts = json.load(f)["fonts"]
    CS.configure(fonts_ok=[x["id"] for x in fonts if os.path.exists(os.path.join(REPO, "fonts", x["file"]))])


def load_moments(path):
    with open(path) as f: j = json.load(f)
    ms = j.get("moments", j) if isinstance(j, dict) else j
    return sorted(ms, key=lambda m: -float(m.get("score") or 0))


def parse_sources(vals):
    out = {}
    for v in vals:
        sid, rest = v.split("=", 1); off = 0.0
        if "@" in rest: rest, o = rest.rsplit("@", 1); off = float(o)
        out[sid] = {"path": os.path.abspath(rest), "offset": off}
    return out


def snap(a, b, words, lo, hi, reach=1.5, gap=0.25):
    """span edges onto word gaps (a sentence-ish start / end) within `reach` s, keeping the length window."""
    if not words: return a, b
    starts = [w["s"] for i, w in enumerate(words) if i == 0 or w["s"] - words[i - 1]["e"] >= gap]
    ends = [w["e"] for i, w in enumerate(words) if i == len(words) - 1 or words[i + 1]["s"] - w["e"] >= gap]
    na = min((s for s in starts if abs(s - a) <= reach), key=lambda s: abs(s - a), default=a)
    nb = min((e for e in ends if abs(e - b) <= reach), key=lambda e: abs(e - b), default=b)
    na = max(0.0, na - 0.12); nb = nb + 0.25
    if lo <= nb - na <= hi: return round(na, 3), round(nb, 3)
    return a, b


def moment_job(card, m, sources, k, fetch=False, workdir=None):
    """finder moment -> job (one span), inside the card's length window, edges on word gaps when speech is known."""
    sid = m.get("source_id"); src = sources.get(sid)
    if src:                                                    # a local section that does not hold this moment is no source for it
        o = float(src.get("offset") or 0); d = MD.probe(src["path"])["dur"]
        if float(m["end_s"]) <= o or float(m["start_s"]) >= o + d: src = None
    if not src and fetch and m.get("url"):
        lo, hi = C.length_window(card); pad = 4.0
        a0 = max(0.0, float(m["start_s"]) - pad); n = float(m["end_s"]) - float(m["start_s"]) + 2 * pad
        p = os.path.join(workdir or tempfile.mkdtemp(), "_sources", f"{str(sid).replace(':', '_')}_{int(a0)}.mp4")
        from . import fetch as FE
        if not os.path.exists(p): FE.section(m["url"], a0, n, p)
        src = {"path": p, "offset": a0}                       # per moment: never cached under the source id (moments of one VOD differ)
    if not src: raise ValueError(f"no source file for {sid!r} (use --source {sid}=PATH or --fetch with a moment url)")
    off = float(src.get("offset") or 0); dur = MD.probe(src["path"])["dur"]
    a, b = float(m["start_s"]) - off, float(m["end_s"]) - off; pk = float(m.get("peak_s", (m["start_s"] + m["end_s"]) / 2)) - off
    lo, hi = C.length_window(card); L = card.get("length") or {}
    if L.get("fixed_s"): want = float(L["fixed_s"]); a = max(0.0, min(dur - want, pk - min(float(L.get("lead_in_s") or 0), want * 0.6))); b = a + want
    if b - a > hi:
        a = max(a, pk - float(L.get("lead_in_s") or 14)); b = min(b, a + hi)
        if b - a > hi: b = a + hi
    if b - a < lo:
        need = lo - (b - a); a = max(0.0, a - need * 0.4); b = min(dur, b + (lo - (b - a)))
        if b - a < lo: a = max(0.0, b - lo)
    a, b = max(0.0, a), min(dur, b)
    words = None
    cp = (card.get("text") or {}).get("captions") or {}
    if cp.get("on") and (card.get("audio") or {}).get("mode", "original") in ("original", "music_bed") and not L.get("fixed_s"):
        try:
            ww = MD.transcribe(src["path"], max(0.0, a - 2), min(dur, b + 2), cp.get("model") or "base")
            base = max(0.0, a - 2); words = [dict(w, s=w["s"] + base, e=w["e"] + base) for w in ww]
            a, b = snap(a, b, words, lo, hi)
        except Exception as ex: m.setdefault("_notes", []).append(f"edge snap skipped: {type(ex).__name__}")
    job_words = [{"w": w["w"], "s": round(w["s"] - a, 3), "e": round(min(w["e"], b) - a, 3)} for w in (words or []) if w["s"] >= a - 0.05 and w["s"] < b - 0.05]
    return {"clip": f"{card['slug']}_{k}.mp4", "spans": [{"src": src["path"], "in": round(a, 3), "out": round(b, 3)}], "hook": m.get("hook"),
            "index": k, "words": job_words if words is not None else None, "moment": {x: m.get(x) for x in ("source_id", "start_s", "end_s", "peak_s", "score", "why")}}


def render_job(card, job, out_dir, threads=None):
    """job -> files in out_dir; -> report dict (never raises: errors go in the report)."""
    from .render import render
    from . import edl as E
    os.makedirs(out_dir, exist_ok=True); rep = {"clip": job["clip"], "dir": out_dir}; t0 = time.time()
    try:
        edl, notes = CE.build(card, job, words=job.get("words"))
        edl["provenance"]["finder_score"] = (job.get("moment") or {}).get("score")
        errs = E.validate(edl)
        if errs: raise ValueError("EDL invalid: " + "; ".join(errs[:5]))
        tmpd = tempfile.mkdtemp(prefix="ucl_card_"); tmp = os.path.join(tmpd, "clip.mp4")
        rr = render(edl, tmp, threads=threads)
        final = os.path.join(out_dir, "clip.mp4"); shutil.move(tmp, final)
        for ext in (".text.ass",):
            if os.path.exists(tmp + ext): shutil.move(tmp + ext, final + ext)
        E.write(edl, os.path.join(out_dir, "clip.edl.json"))
        rep.update(render_s=round(time.time() - t0, 1), notes=notes, layout=edl["layout"]["id"], audio=edl["audio"]["mode"], duration=edl["duration"],
                   text=rr.get("text"), loudness=rr.get("loudness", {}).get("two_pass"))
        if (card.get("audio") or {}).get("export_mute_copy"):
            e2 = json.loads(json.dumps(edl)); e2["audio"]["mode"] = "mute"; e2["audio"]["spans"] = []; e2["audio"]["song"] = None
            e2["audio"]["target"]["two_pass"] = False; e2["clip"] = "clip_nosound.mp4"
            tmp2 = os.path.join(tmpd, "clip_nosound.mp4"); render(e2, tmp2, threads=threads); shutil.move(tmp2, os.path.join(out_dir, "clip_nosound.mp4"))
            rep["mute_copy"] = "clip_nosound.mp4 (add the official sound in the app)"
        v = QA.check(final, card, edl); v["render_notes"] = notes
        with open(os.path.join(out_dir, "verdict.json"), "w") as f: json.dump(v, f, indent=1, default=str)
        pc = PC.write(card, job.get("hook") or (edl.get("title") or {}).get("text"), os.path.join(out_dir, "post_caption.txt"))
        rep.update(hard_fail=v["hard_fail"], rank_score=v["rank_score"], qa_notes=v["notes"], caption_problems=pc["problems"])
        shutil.rmtree(tmpd, ignore_errors=True)
    except Exception as ex:
        rep.update(error=f"{type(ex).__name__}: {str(ex)[:600]}", trace=traceback.format_exc()[-1500:], hard_fail=[{"id": "render_error", "why": str(ex)[:300]}], rank_score=0.0)
    rep["total_s"] = round(time.time() - t0, 1)
    with open(os.path.join(out_dir, "report.json"), "w") as f: json.dump(rep, f, indent=1, default=str)
    return rep


def _a(a, k, d=None):
    return a[a.index(k) + 1] if k in a and a.index(k) + 1 < len(a) else d


def main(a):
    if not a or a[0].startswith("--"): print(__doc__); return 2
    configure_fonts()
    raw = C.load(a[0]); errs, warns = C.validate(raw)
    if errs: print(json.dumps({"card": a[0], "errors": errs}, indent=1)); return 1
    card = C.resolve(raw); out = os.path.abspath(_a(a, "--out", "card_out")); os.makedirs(out, exist_ok=True)
    sources = parse_sources([a[i + 1] for i, x in enumerate(a) if x == "--source"])
    ms = load_moments(_a(a, "--moments")) if _a(a, "--moments") else []
    mx = int(_a(a, "--max", "3")); only = _a(a, "--only"); th = _a(a, "--threads")
    jobs = []
    if card.get("type") == "music_edit":
        from . import music_edit as ME
        pool = []; pmax = int(_a(a, "--pool", "10"))
        for m in ms[:pmax]:
            s = sources.get(m.get("source_id"))
            if s:
                d = MD.probe(s["path"])["dur"]; st, en = float(m["start_s"]) - s["offset"], float(m["end_s"]) - s["offset"]
                if en <= 0 or st >= d: s = None                    # this local section does not hold the moment
            if not s and "--fetch" in a and m.get("url"):
                from . import fetch as FE
                p = os.path.join(out, "_sources", f"{str(m['source_id']).replace(':', '_')}_{int(float(m['start_s']))}.mp4")
                if not os.path.exists(p): FE.section(m["url"], float(m["start_s"]), float(m["end_s"]) - float(m["start_s"]), p)
                s = {"path": p, "offset": float(m["start_s"])}
            if s: pool.append({"src": s["path"], "start": max(0.0, float(m["start_s"]) - s["offset"]), "end": float(m["end_s"]) - s["offset"], "score": m.get("score")})
        if not pool: print(json.dumps({"card": card["slug"], "error": "music_edit: no footage pool (moments without local sources; use --source or --fetch)"})); return 1
        hooks = [m.get("hook") for m in ms if m.get("hook")] or (card["text"]["hook"].get("examples") or [card["text"]["hook"].get("text")])
        avoid = {}                                            # edits of one run never reuse a shot (--only K replays edits 0..K-1)
        for k in range(int(only) + 1 if only is not None else mx):
            j = ME.build_job(card, pool, hooks[k % len(hooks)] if hooks else None, index=k, clip=f"{card['slug']}_{k}.mp4", avoid=avoid)
            if only is None or k == int(only): jobs.append(j)
    else:
        for k, m in enumerate(ms[:mx] if only is None else [ms[int(only)]]):
            kk = k if only is None else int(only)
            try: jobs.append(moment_job(card, m, sources, kk, fetch="--fetch" in a, workdir=out))
            except Exception as ex: jobs.append({"clip": f"{card['slug']}_{kk}.mp4", "error": str(ex)})
    reps = []
    for j in jobs:
        d = os.path.join(out, j["clip"][:-4])
        if j.get("error"): reps.append({"clip": j["clip"], "error": j["error"], "hard_fail": [{"id": "job_error", "why": j["error"]}], "rank_score": 0.0}); continue
        with open(os.path.join(d if os.path.isdir(d) else (os.makedirs(d, exist_ok=True) or d), "job.json"), "w") as f: json.dump(j, f, indent=1, default=str)
        r = render_job(card, j, d, th); reps.append(r)
        print(json.dumps({k: r.get(k) for k in ("clip", "render_s", "layout", "audio", "duration", "hard_fail", "rank_score", "error")}, default=str), flush=True)
    reps.sort(key=lambda r: (bool(r.get("hard_fail")), -float(r.get("rank_score") or 0)))
    with open(os.path.join(out, "summary.json"), "w") as f:
        json.dump({"card": card["slug"], "warnings": warns, "gaps": card.get("_gaps"), "clips": reps}, f, indent=1, default=str)
    return 0


def queue_plan_main(a):
    """cards (+ moments/<slug>.json files) -> GitHub matrix {"include": [{card, moments, only|edit, slug}]}, max 256 items;
    the workflow's max-parallel caps concurrent runners at 20."""
    md = _a(a, "--moments-dir", os.path.join(REPO, "moments")); mx = int(_a(a, "--max-clips", "6")); items = []
    for p in [x for x in a if not x.startswith("--") and x not in (md, str(mx))]:
        try:
            raw = C.load(p); e, _ = C.validate(raw)
            if e: items.append({"card": p, "slug": raw.get("slug", "?"), "skip": "; ".join(e[:3])}); continue
            card = C.resolve(raw); mp = os.path.join(md, f"{card['slug']}.json")
            if not os.path.exists(mp): items.append({"card": p, "slug": card["slug"], "skip": f"no moments file {os.path.relpath(mp, REPO)}"}); continue
            n = mx if card.get("type") == "music_edit" else min(mx, len(load_moments(mp)))
            for k in range(n): items.append({"card": os.path.relpath(p, REPO), "slug": card["slug"], "moments": os.path.relpath(mp, REPO), "only": k,
                                              "kind": "edit" if card.get("type") == "music_edit" else "moment"})
        except Exception as ex: items.append({"card": p, "skip": f"{type(ex).__name__}: {ex}"})
    run = [i for i in items if not i.get("skip")][:256]; skipped = [i for i in items if i.get("skip")]
    print(json.dumps({"include": run, "skipped": skipped, "count": len(run)}))
    return 0
