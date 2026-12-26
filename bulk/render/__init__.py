"""Repo renderer (spec render.engine=repo; owner option B 2026-12-24): executes one clip's EDL (bulk/edl.py, docs/EDL.md)
with ffmpeg. The encrypted engine keeps analysis (ASR, media map, framing data, planner, its own verify); the final video
is made here, in visible repo code.

  render(edl, out, threads=None) -> report {renderer, threads, secs, loudness: {pass1_s, measured, two_pass}, text, fades, cmd_s}
  python -m bulk.render <clip.edl.json> <out.mp4> [--threads N] [--report r.json]

1080 x 1920, audio kept (a clip without audio spans is refused), loudness to the EDL target (two-pass loudnorm + limiter),
ffmpeg threads = all cores unless the EDL / caller says otherwise. Anything the EDL asks for that this renderer cannot
draw raises Unsupported (the caller falls back to the engine and says so; nothing is silently dropped).
Before the encode, edge_pass() trims / pads text lines a panel's crop edge cuts (spec render.edge_text, bulk/edgetext.py),
then picture_pass() probes the layout once when the EDL asks for text auto-avoid or render.static_motion
(bulk/render/avoid.py) and writes the decisions into the EDL (text.resolved, effects static_motion); after it, the
drawn clip is re-measured on the freeze rule's grid inside every static_motion span (render.static_motion_after)."""
import json, os, subprocess, time

from .. import edl as E
from . import avoid as AV, graph as GR, text as TX


class Unsupported(Exception):
    pass


def threads_for(edl, threads=None):
    if threads: return int(threads)
    t = int((edl.get("render") or {}).get("threads") or 0)
    return t if t > 0 else (os.cpu_count() or 1)


def _run(cmd, timeout):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stderr


def _grid_of(path, edl, timeout):
    """Rendered clip -> {"grid": (n, H/8, W/8) grey, "fps"} (the freeze rule's grid), or None without numpy."""
    if not AV.have_numpy(): return None
    import numpy as np
    W, H = edl["canvas"]["w"], edl["canvas"]["h"]; gw, gh = max(2, W // 8), max(2, H // 8)
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:v:0", "-vf", f"scale={gw}:{gh},format=gray", "-f", "rawvideo", "-"],
                       capture_output=True, timeout=timeout)
    n = len(r.stdout) // (gw * gh)
    if n < 3: return None
    return {"grid": np.frombuffer(r.stdout[:n * gw * gh], np.uint8).reshape(n, gh, gw).astype(np.float32), "fps": float(edl["canvas"]["fps"])}


def apply_text_positions(edl, res):
    """Auto-avoid results -> the EDL's own graphics / captions (never the plan): title_box / text_item yc, captions y,
    title box; `text.resolved` keeps the report."""
    from .. import caption_styles as CS
    M = TX.TextMetrics(edl.get("fonts_dir")); W = edl["canvas"]["w"]
    for r in res:
        if r["kind"] == "captions":
            cp = (edl.get("captions") or {}).get("plan")
            if cp is not None: cp["y"] = r["cy"]
            edl["captions"]["y"] = r["cy"]; continue
        gid = "title_box" if r["kind"] == "title" else "text_item"
        for g in edl.get("graphics") or []:
            if g.get("id") == gid and (gid == "title_box" or g.get("item") == r.get("ref")):
                g["yc"] = r["cy"]; g.pop("y", None)
                if r.get("scale"):                            # auto-avoid shrank the card to fit a clear band
                    CS._G_OVERRIDE.append(M)
                    try: base = CS.title_geometry(dict(g, yc=0), M, W)["size"]
                    finally: CS._G_OVERRIDE.pop()
                    g["ucl"] = dict(g.get("ucl") or {}, size=max(16, int(base * r["scale"])))
                if gid == "title_box" and edl.get("title") is not None:
                    CS._G_OVERRIDE.append(M)
                    try: edl["title"]["box"] = CS.title_geometry(g, M, W)["box"]
                    except Exception: pass
                    finally: CS._G_OVERRIDE.pop()
                    edl["title"]["yc"] = r["cy"]
    edl["text"]["resolved"] = res


def _requests(edl):
    return [dict(e, shrink=e["kind"] in ("title", "item")) for e in (edl.get("text") or {}).get("elements") or []]


def picture_pass(edl, th, timeout):
    """Probe the layout once (only when needed) -> text auto-avoid and static_motion spans written into the EDL.
    -> report {probe_s, text: [...], static_motion: {...}} (reasons when skipped)."""
    rep = {}; tx = edl.get("text") or {}; smo = (edl.get("render") or {}).get("static_motion") or {}
    want_text = any(e.get("auto_avoid") for e in tx.get("elements") or [])
    want_motion = bool(smo.get("enabled"))
    if not (want_text or want_motion): return rep
    if not AV.have_numpy():
        rep["skipped"] = "numpy missing: no probe (auto-avoid / static_motion not applied)"; return rep
    try: pr = AV.probe(edl, th, timeout, frames=int((tx.get("avoid") or {}).get("probe_frames", 8)), grid=want_motion)
    except Exception as ex:
        rep["skipped"] = f"probe failed: {type(ex).__name__}: {str(ex)[:300]}"; return rep
    rep["probe_s"] = pr.get("secs")
    if want_motion:
        spans = AV.static_spans(edl, pr, smo)
        for sp in spans:
            edl.setdefault("effects", []).append({"op": "static_motion", "t0": sp["t0"], "t1": sp["t1"], "region": sp["region"], "panel": sp["panel"],
                                                  "zoom": float(smo.get("zoom", 1.03)), "speed_px_s": float(smo.get("speed_px_s", 16)),
                                                  "why": f"{sp['panel']} still {sp['t1'] - sp['t0']:.2f} s (mean diff {sp['mean_diff']} < {smo.get('diff_max', 0.25)})"})
        rep["static_motion"] = {"spans": spans}
    if want_text:
        W, H = edl["canvas"]["w"], edl["canvas"]["h"]
        res = AV.place_all(_requests(edl), pr, tx.get("blockers") or [], tx.get("avoid") or {}, W, H, tx.get("margins") or {}, tx.get("screens"))
        apply_text_positions(edl, res); rep["text"] = res
    return rep


def edge_pass(edl, timeout):
    """spec render.edge_text (bulk/edgetext.py): a text line cut by a panel's crop edge leaves the picture before anything
    else is decided (the cam crop trimmed past it, a window line padded with its background). -> report (reason when skipped)."""
    if not AV.have_numpy(): return {"skipped": "numpy missing: cut text lines at panel edges not checked"}
    from .. import edgetext as ET
    try: return ET.apply(edl, (edl.get("render") or {}).get("edge_text") or {}, timeout)
    except Exception as ex: return {"skipped": f"edge_text failed: {type(ex).__name__}: {str(ex)[:300]}"}


def render(edl, out, threads=None, timeout=None, emoji_png=None):
    errs = E.validate(edl)
    if errs: raise ValueError("EDL invalid: " + "; ".join(errs[:6]))
    un = E.unsupported(edl)
    if un: raise Unsupported("; ".join(un))
    t0 = time.time(); th = threads_for(edl, threads); D = float(edl["duration"])
    timeout = timeout or max(900, int(20 * D))
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    rep = {"renderer": "repo (bulk/render)", "edl_version": edl["version"], "threads": th}
    RD = edl.setdefault("render", {})
    if (RD.get("edge_text") or {}).get("enabled") and not RD.get("edge_done"):
        rep["edge_text"] = edge_pass(edl, timeout); RD["edge_done"] = True; RD["edge_report"] = rep["edge_text"]
    elif RD.get("edge_done"): rep["edge_text"] = RD.get("edge_report")
    if not RD.get("picture_done"): rep["picture"] = picture_pass(edl, th, timeout); RD["picture_done"] = True; RD["picture"] = rep["picture"]
    else: rep["picture"] = RD.get("picture")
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
    sm = [o for o in edl.get("effects") or [] if o.get("op") == "static_motion"]
    if sm:                                                    # evidence: the drawn picture really moves inside each span
        smo = (edl.get("render") or {}).get("static_motion") or {}
        after = AV.static_after(edl, _grid_of(out, edl, timeout), sm, smo)
        left = [a for a in after or [] if a["longest_still_s"] >= float(smo.get("min_static_s", 1.0))]
        if left and not RD.get("motion_retry"):               # once: double the drift speed for the spans still standing
            for o in sm:
                if any(a["t0"] == o["t0"] for a in left): o["speed_px_s"] = round(float(o["speed_px_s"]) * 2, 2); o["retry"] = True
            RD["motion_retry"] = True; RD["static_motion_after_first"] = after; os.remove(out)
            r2 = render(edl, out, threads, timeout, emoji_png); r2.update(motion_retry=True, static_motion_after_first=after); return r2
        rep["static_motion_after"] = after; edl.setdefault("render", {})["static_motion_after"] = after
    rep["secs"] = round(time.time() - t0, 2); rep["out"] = out
    return rep
