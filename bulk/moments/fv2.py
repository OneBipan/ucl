"""finders-v2 inside the moments stage (core-v2, 2026-12-29; switch moments.finders_v2 / bulk.yml input finders=v2).

Default OFF: bulk.yml's moments job keeps `bulk.moments collect` + `bulk.moments run` (signal series -> score.py). When the
switch is on, the job runs `python -m bulk.moments fv2` instead, which
  1. runs the finders-v2 pipeline on the source (bulk/sources adapter -> bulk/finders: chat_heat, laughs / screams /
     cheers (CED-tiny), audio_transient, speech (faster-whisper), replay_heat, ... -> voice_gate -> combine with merge),
  2. converts its moments into the moments stage's own files (moments.json, fetch_plan.json, fetch_answer.json,
     fetch_sections.sh, candidates.json, agent_request.json, summary.json), so `shards`, `winpack-shard`, `winpack-join`,
     bulk/plan.py and the render matrix read them unchanged.

Conversion (pure, stdlib; `convert`):
  moment window = finder edges [start_s, end_s] padded by WIN_PAD_S each side, held in moments.min_window_s ..
  max_window_s around the peak; best score first while the merged fetch stays <= moments.max_fetch_share x duration
  (rest kept as dropped 'fetch budget'); at most moments.max_moments. Each moment keeps the finder's clip edges as
  `clip` [s, e], and fetchplan.candidates uses them (clamped to the window) instead of peak - lead / peak + tail.
  signals = the finder's numeric signals (0..1 scores), support = the finders that found it.
summary.json stays numbers only (counts, seconds, scores, finder names + status + CPU); the finder outputs (text, chat
words, url, title) go into <out>/finders/ which the workflow encrypts with the rest.

CLI: python -m bulk.moments fv2 <out_dir> --source ID (--url-file F | --from-finders DIR) [--campaign C]
                                [--overrides-env VAR] [--card card.json] [--job-id J] [--dur S] [--threads N] [--force]
  --from-finders DIR converts an existing `python -m bulk.finders run` output (no network, no models).
     python -m bulk.moments fv2 --which [--campaign C] [--overrides-env VAR] [--finders-env VAR]
  prints v1 or v2: the workflow input (in env VAR, '' | v1 | v2) wins, else the spec's moments.finders_v2 (default v1)."""
import json, os, re, sys, time

from .. import spec as SP
from .. import discover as D
from ..util import dump_json, load_json
from . import VERSION, fetchplan as FP
from .score import merge_windows

WIN_PAD_S = 5.0
FINDER_FAMILY = {"chat_heat": "chat", "audio_tags": "audio", "audio_transient": "audio", "speech": "speech", "replay_heat": "audience",
                 "visual_scenic": "visual", "whole_file": "audience", "action_windows": "visual", "viewer_clips": "audience"}
DEFAULT_FINDERS = ["chat_heat", "laughs", "screams", "cheers", "audio_transient", "speech", "replay_heat"]


def card_for(S, card=None):
    """The finders' card: a campaign card file when given, else one made from the resolved spec (finder list, clip
    length from cuts, speech scope). The spec's v2 keys win over the card's finder list only when the card has none."""
    m = S.get("moments") or {}; cuts = S.get("cuts") or {}
    c = dict(card or {})
    c.setdefault("finder", list(m.get("v2_finders") or DEFAULT_FINDERS))
    c.setdefault("length", {"min_s": float(cuts.get("min_len", 10)), "max_s": float(cuts.get("max_len", 70))})
    return c


def cfg_for(S, threads=2):
    m = S.get("moments") or {}; t = max(1, int(threads))
    return {"speech": {"scope": m.get("v2_speech_scope", "around"), "threads": t}, "audio_tags": {"threads": min(t, 2)},
            "voice_gate": {"threads": 1}}


def _num_signals(sig):
    out = {}
    for k, v in (sig or {}).items():
        if isinstance(v, bool) or not isinstance(v, (int, float)): continue
        if k.startswith("score_") or 0.0 <= float(v) <= 1.0: out[k] = round(float(v), 3)
    return out


def _window(m, dur, mcfg):
    s, e, p = float(m["start_s"]), float(m["end_s"]), float(m["peak_s"])
    a, b = max(0.0, s - WIN_PAD_S), min(dur, e + WIN_PAD_S)
    lo, hi = float(mcfg.get("min_window_s", 25)), float(mcfg.get("max_window_s", 150))
    if b - a < lo:
        extra = lo - (b - a); a = max(0.0, a - extra / 2); b = min(dur, a + lo); a = max(0.0, b - lo)
    if b - a > hi:                          # keep the clip's start (setup) and the peak; cut the tail first
        if p - a > 0.85 * hi: a = max(0.0, p - 0.6 * hi)
        b = min(dur, a + hi)
    return round(a, 2), round(b, 2)


def convert(fm, dur, S, fdropped=None, report=None):
    """finder moments (bulk/finders combine rows) -> score.py's result dict (moments, dropped, windows, fetch_s, budget_s)."""
    mcfg = S.get("moments") or {}
    budget = round(float(mcfg.get("max_fetch_share", 0.3)) * dur, 1)
    rep = report or {}
    used = sorted(k for k, v in (rep.get("finders") or {}).items() if "error" not in v and "skipped" not in v)
    res = {"signals_used": used, "weights": {}, "moments": [], "windows": [], "fetch_s": 0.0, "budget_s": budget, "dur": round(dur, 2)}
    cand = []
    for m in fm or []:
        if m.get("start_s") is None or m.get("end_s") is None: continue
        fins = list(m.get("finders") or [])
        sig = _num_signals(m.get("signals"))
        win = _window(m, dur, mcfg)
        s, e = max(win[0], float(m["start_s"])), min(win[1], float(m["end_s"]))
        cand.append({"peak": round(float(m.get("peak_s", (s + e) / 2)), 2), "fused": round(float(m.get("score", 0)), 3), "score": round(float(m.get("score", 0)), 3),
                     "signals": sig, "support": sorted(fins), "families": sorted({FINDER_FAMILY.get(f, "other") for f in fins}),
                     "window": list(win), "clip": [round(s, 2), round(e, 2)],
                     "fv2": {k: m.get(k) for k in ("kind", "why", "edges", "flags", "speech_pass", "merged_from", "rank", "text") if m.get(k) is not None}})
    cand.sort(key=lambda c: (-c["score"], c["peak"]))
    mx = int(mcfg.get("max_moments", 20))
    kept, dropped = cand[:mx], [dict(c, dropped="max_moments") for c in cand[mx:]]
    take = []
    for c in kept:
        trial = take + [c]
        tot = sum(b - a for a, b, _ in merge_windows([tuple(x["window"]) for x in trial], float(mcfg.get("merge_gap_s", 8))))
        if tot <= budget + 1e-6: take = trial
        else: dropped.append(dict(c, dropped="fetch budget"))
    for x in fdropped or []:                 # the finders' own drops (bar, card bans, merged) stay visible, reason kept
        r = str(x.get("dropped") or "")
        dropped.append({"peak": x.get("peak_s"), "score": x.get("score"), "window": [x.get("start_s"), x.get("end_s")],
                        "dropped": "finders: " + drop_class(r), "why": r[:300]})
    take.sort(key=lambda c: c["peak"])
    for i, c in enumerate(take, 1): c["id"] = f"M{i:03d}"
    order = sorted(take, key=lambda x: (-x["score"], x["peak"]))
    for c in take: c["rank"] = order.index(c) + 1
    mw = merge_windows([tuple(c["window"]) for c in take], float(mcfg.get("merge_gap_s", 8)))
    res["windows"] = [{"a": a, "b": b, "secs": round(b - a, 2), "moments": [take[i]["id"] for i in idx]} for a, b, idx in mw]
    for wi, w in enumerate(res["windows"]):
        for mid in w["moments"]: next(c for c in take if c["id"] == mid)["fetch_window"] = wi
    res["fetch_s"] = round(sum(w["secs"] for w in res["windows"]), 2)
    res["moments"] = take; res["dropped"] = sorted(dropped, key=lambda c: -(c.get("score") or 0))
    res["fused_max"] = round(max([c["score"] for c in cand] or [0.0]), 3)
    return res


def drop_class(reason):
    """A finder drop reason -> its class only (summary.json is public: no matched words, no times)."""
    r = (reason or "").strip().lower()
    if r.startswith("merged into"): return "merged"
    return re.split(r"[(:;,0-9]", r)[0].strip()[:40] or "other"


def finder_status(report):
    """{finder: 'ran' | 'skipped' | 'error'} + numbers (no text: error strings can carry a url)."""
    st = {}
    for k, v in ((report or {}).get("finders") or {}).items():
        st[k] = {"status": "error" if "error" in v else "skipped" if "skipped" in v else "ran", "candidates": v.get("candidates"),
                 "cpu_s": v.get("cpu_s"), "wall_s": v.get("wall_s")}
    vg = (report or {}).get("voice_gate")
    if vg is not None:
        st["voice_gate"] = {"status": "error" if "error" in vg else "skipped" if vg.get("skipped") else "ran", "cpu_s": vg.get("cpu_s"), "wall_s": vg.get("wall_s")}
    return st


def write(out, source, S, res, words, report, job_id="job", collect=None):
    from .__main__ import summary_of
    os.makedirs(out, exist_ok=True)
    plan = FP.fetch_plan(res, source, res["dur"])
    cands = FP.candidates(res, words, S, plan)
    for c in cands["candidates"]:
        m = next((x for x in res["moments"] if x["id"] == c["id"]), {})
        kind = (m.get("fv2") or {}).get("kind")
        if kind: c["category"] = kind
        if (m.get("fv2") or {}).get("why"): c["reason"] = "finders_v2: " + str(m["fv2"]["why"])[:200] + " | " + c["reason"]
        c["edges"] = "finders_v2 edges (sentence / cut snapped, card lead-in and reaction)"
    st = finder_status(report)
    moments = {"version": VERSION, "engine": "finders_v2", "campaign": S.get("campaign"), "type": S.get("type"), "spec_sha256": SP.sha(S), "source": source,
               "dur": res["dur"], "signals": {"used": res["signals_used"], "weights": {}, "why": {k: v["status"] for k, v in st.items()}, "off": []},
               "settings": {k: v for k, v in (S.get("moments") or {}).items() if k != "signals"}, "fused_max": res.get("fused_max"),
               "moments": res["moments"], "dropped": res["dropped"], "windows": res["windows"], "fetch_s": res["fetch_s"], "budget_s": res["budget_s"]}
    dump_json(moments, os.path.join(out, "moments.json"))
    dump_json(plan, os.path.join(out, "fetch_plan.json"))
    dump_json(FP.fetch_answer(plan), os.path.join(out, "fetch_answer.json"))
    with open(os.path.join(out, "fetch_sections.sh"), "w") as f: f.write(FP.fetch_commands(plan))
    dump_json(cands, os.path.join(out, "candidates.json"))
    rq = D.agent_request(cands, job_id, source)
    if rq: dump_json(rq, os.path.join(out, "agent_request.json"))
    summ = summary_of(moments, plan, cands, rq, collect)
    summ["engine"] = "finders_v2"; summ["finders"] = st
    summ["finders_wall_s"] = (report or {}).get("wall_s"); summ["words"] = len(words or [])
    dump_json(summ, os.path.join(out, "summary.json"))
    return summ


def run_finders(url, fdir, card, cfg, cache):
    """bulk.finders run in-process (same code as `python -m bulk.finders run`), outputs in fdir."""
    from ..finders import Context, run_all
    from ..sources import open_source
    os.makedirs(fdir, exist_ok=True)
    t = time.time()
    src = open_source(url, cache)
    ctx = Context(src, cache, 0, None, card=card)
    moments, dropped, cands, series, rep = run_all(ctx, card.get("finder"), {k: v for k, v in cfg.items() if not k.startswith("_")}, cfg.get("_combine"))
    rep["wall_s"] = round(time.time() - t, 1)
    dump = lambda o, f: dump_json(o, os.path.join(fdir, f))
    dump(moments, "moments.json"); dump(dropped, "moments_dropped.json"); dump(cands, "candidates.json"); dump(rep, "report.json")
    if ctx.words: dump(ctx.words, "words.json")
    return moments, dropped, rep, ctx.words


def which(S, forced=""):
    """bulk.yml input finders ('' | v1 | v2) + resolved spec -> 'v1' (collect + score, the default) or 'v2'."""
    f = (forced or "").strip()
    if f in ("v1", "v2"): return f
    if f: raise ValueError("finders must be empty, v1 or v2")
    return "v2" if (S.get("moments") or {}).get("finders_v2") else "v1"


def main(a):
    if not a or (a[0].startswith("-") and a[0] != "--which"): print(__doc__); return 2
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a and a.index(k) + 1 < len(a) else d
    if a[0] == "--which":              # python -m bulk.moments fv2 --which [--campaign C] [--overrides-env V] [--finders-env V]
        ov = os.environ.get(opt("--overrides-env"), "") if opt("--overrides-env") else ""
        f = os.environ.get(opt("--finders-env"), "") if opt("--finders-env") else ""
        try: print(which(SP.resolve(opt("--campaign", "_default"), None, ov), f)); return 0
        except ValueError as ex: print(str(ex), file=sys.stderr); return 2
    out = a[0]; source = opt("--source")
    if not source or not SP._name_ok(source): print("fv2 needs --source <id> (letters, digits, _ -)", file=sys.stderr); return 2
    ov = os.environ.get(opt("--overrides-env"), "") if opt("--overrides-env") else opt("--overrides", "")
    S = SP.resolve(opt("--campaign", "_default"), None, ov)
    if not (S.get("moments") or {}).get("enabled") and "--force" not in a:
        print(f"moments.enabled is false for campaign {S.get('campaign')!r}; switch it on (moments.enabled=true) or --force", file=sys.stderr); return 2
    card = None
    if opt("--card"):
        from .. import card as C
        card = C.resolve(C.load(opt("--card")))
    fdir = os.path.join(out, "finders")
    if opt("--from-finders"):
        fdir = opt("--from-finders")
        fm = load_json(os.path.join(fdir, "moments.json"), []); fd = load_json(os.path.join(fdir, "moments_dropped.json"), [])
        rep = load_json(os.path.join(fdir, "report.json"), {}); words = load_json(os.path.join(fdir, "words.json"), None)
    else:
        uf = opt("--url-file")
        if not uf: print("fv2 needs --url-file F (url never on a command line) or --from-finders DIR", file=sys.stderr); return 2
        with open(uf) as f: url = f.read().strip()
        cache = opt("--work") or os.path.join(out, "_cache")
        fm, fd, rep, words = run_finders(url, fdir, card_for(S, card), cfg_for(S, int(opt("--threads", 2))), cache)
    dur = float(opt("--dur") or ((rep.get("source") or {}).get("duration")) or 0)
    if dur <= 0: print("source duration unknown (finder report has none): --dur", file=sys.stderr); return 2
    res = convert(fm, dur, S, fd, rep)
    summ = write(out, source, S, res, words, rep, opt("--job-id", "job"))
    print(f"finders_v2 moments: {summ['moments']} kept, {summ['dropped']} dropped, {len(summ['windows'])} windows, fetch {summ['fetch_s']} s of "
          f"{summ['dur_s']} s ({summ['share_of_source'] * 100:.1f} %), finders {','.join(f'{k}:{v['status']}' for k, v in summ['finders'].items()) or '-'}, "
          f"verdict {summ['verdict']}")
    return 0
