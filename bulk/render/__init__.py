"""Repo renderer (spec render.engine=repo; owner option B 2026-12-24): executes one clip's EDL (bulk/edl.py, docs/EDL.md)
with ffmpeg. The encrypted engine keeps analysis (ASR, media map, framing data, planner, its own verify); the final video
is made here, in visible repo code.

  render(edl, out, threads=None) -> report {renderer, threads, secs, loudness: {pass1_s, measured, two_pass}, text, fades, cmd_s}
  python -m bulk.render <clip.edl.json> <out.mp4> [--threads N] [--report r.json]

1080 x 1920, audio kept (a clip without audio spans is refused), loudness to the EDL target (two-pass loudnorm + limiter),
ffmpeg threads = all cores unless the EDL / caller says otherwise. Anything the EDL asks for that this renderer cannot
draw raises Unsupported (the caller falls back to the engine and says so; nothing is silently dropped)."""
import json, os, subprocess, time

from .. import edl as E
from . import graph as GR, text as TX


class Unsupported(Exception):
    pass


def threads_for(edl, threads=None):
    if threads: return int(threads)
    t = int((edl.get("render") or {}).get("threads") or 0)
    return t if t > 0 else (os.cpu_count() or 1)


def _run(cmd, timeout):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stderr


def render(edl, out, threads=None, timeout=None, emoji_png=None):
    errs = E.validate(edl)
    if errs: raise ValueError("EDL invalid: " + "; ".join(errs[:6]))
    un = E.unsupported(edl)
    if un: raise Unsupported("; ".join(un))
    t0 = time.time(); th = threads_for(edl, threads); D = float(edl["duration"])
    timeout = timeout or max(900, int(20 * D))
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    rep = {"renderer": "repo (bulk/render)", "edl_version": edl["version"], "threads": th}
    ass, ems, trep = TX.build_ass(edl, out + ".text.ass", emoji_png=emoji_png); rep["text"] = trep
    ems = list(ems) + [dict(e) for e in (edl.get("overlays") or [])]
    T = (edl["audio"].get("target") or {}); measured = None
    if T.get("two_pass", True):
        t = time.time(); rc, err = _run(GR.measure_cmd(edl), timeout)
        m = GR.parse_loudnorm(err) if rc == 0 else None
        if m and all(str(m.get(k, "")).replace(".", "", 1).lstrip("-").isdigit() for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")):
            measured = m
        rep["loudness"] = {"two_pass": measured is not None, "pass1_s": round(time.time() - t, 2),
                           "measured": {k: (measured or {}).get(k) for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")},
                           "note": None if measured else f"pass 1 gave no usable measurement (rc {rc}); single-pass loudnorm used"}
    else: rep["loudness"] = {"two_pass": False}
    rep["loudness"]["target"] = {k: T.get(k) for k in ("lufs", "tp", "limit")}
    cmd, fades = GR.render_cmd(edl, out + ".part.mp4", th, ass, ems, measured); rep["fades"] = fades
    t = time.time(); rc, err = _run(cmd, timeout)
    if rc or not os.path.exists(out + ".part.mp4") or os.path.getsize(out + ".part.mp4") < 2000:
        with open(out + ".cmd.json", "w") as f: json.dump(cmd, f)
        raise RuntimeError(f"ffmpeg rc={rc}: {err[-800:]}")
    os.replace(out + ".part.mp4", out); rep["cmd_s"] = round(time.time() - t, 2)
    rep["secs"] = round(time.time() - t0, 2); rep["out"] = out
    return rep
