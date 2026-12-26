"""Repo renderer (spec render.engine=repo; owner option B 2026-12-24): executes one clip's EDL (bulk/edl.py, docs/EDL.md)
with ffmpeg. The encrypted engine keeps analysis (ASR, media map, framing data, planner, its own verify); the final video
is made here, in visible repo code.

  render(edl, out, threads=None) -> report {renderer, threads, secs, loudness: {pass1_s, measured, two_pass}, text, fades, cmd_s}
  python -m bulk.render <clip.edl.json> <out.mp4> [--threads N] [--report r.json]

1080 x 1920, audio kept (a clip without audio spans is refused), loudness to the EDL target (two-pass loudnorm + limiter),
ffmpeg threads = all cores unless the EDL / caller says otherwise. Anything the EDL asks for that this renderer cannot
draw raises Unsupported (the caller falls back to the engine and says so; nothing is silently dropped).
Before the encode: border_pass() cuts a flat source band inside the columns a whole-frame layout shows (spec
render.crop_border, bulk/render/border.py); edge_pass() decodes the source once at 4 fps and re-frames the window on the
real picture (render.window_frame, bulk/winframe.py), then trims / moves past text lines a crop's top / bottom edge cuts
(render.edge_text, bulk/edgetext.py); picture_pass() probes the layout once when the EDL asks for text auto-avoid or
render.static_motion (bulk/render/avoid.py) and writes the decisions into the EDL (text.resolved, effects static_motion
with a calibrated step). After the encode the drawn clip is measured as the engine freeze rule does (whole frame, every
frame); still runs left -> bigger steps / new spans and another render, up to render.static_motion.max_rounds; what is
still left is reported (render.static_uncleared) for render_bridge.still_trim (a cut at word gaps)."""
import json, os, subprocess, time

from .. import edl as E
from . import avoid as AV, graph as GR, layouts as LY, text as TX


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


def add_motion_ops(edl, spans, pr, smo):
    """Still spans -> EDL effects static_motion, the drift step calibrated per span on the probe grid so ONE step moves the
    whole frame's grid mean past the freeze threshold (avoid.calibrate_step; all regions of a span step together).
    -> [{t0, t1, step_px, expected_diff, calibrated}]."""
    G = (pr or {}).get("grid"); fps = float((pr or {}).get("fps") or edl["canvas"]["fps"]); H = edl["canvas"]["h"]
    thr = float(smo.get("diff_max", 0.25)); mx = int(smo.get("max_step_px", 8)); out = []
    groups = {}
    for sp in spans: groups.setdefault((sp["t0"], sp["t1"]), []).append(sp)
    for (t0, t1), sps in sorted(groups.items()):
        if G is not None and smo.get("calibrate", True):
            step, exp = AV.calibrate_step(G, fps, t0, t1, [sp["region"] for sp in sps], H, thr, mx)
        else: step, exp = 1, None
        st = int(step or mx)
        for sp in sps:
            edl.setdefault("effects", []).append({"op": "static_motion", "t0": sp["t0"], "t1": sp["t1"], "region": sp["region"], "panel": sp["panel"],
                                                  "zoom": float(smo.get("zoom", 1.03)), "speed_px_s": float(smo.get("speed_px_s", 16)), "step_px": st,
                                                  "why": f"{sp.get('why') or sp['panel'] + ' still'} {sp['t1'] - sp['t0']:.2f} s (mean diff {sp['mean_diff']} < {thr})"})
        out.append({"t0": t0, "t1": t1, "step_px": st, "expected_diff": exp, "calibrated": bool(step), "regions": len(sps)})
    return out


def bump_motion(edl, left, grid, smo):
    """Whole-frame still runs left after a render -> bigger drift steps for the spans holding them (x2, up to max_step_px)
    and new spans (every panel) for runs outside any span. -> True when something changed (render again)."""
    mx = int(smo.get("max_step_px", 8)); changed = False; sm = [o for o in edl.get("effects") or [] if o.get("op") == "static_motion"]
    new_runs = []
    for r in left:
        hit = [o for o in sm if o["t0"] - 0.1 <= r["t0"] and r["t1"] <= o["t1"] + 0.1]
        if not hit: new_runs.append(r); continue
        for o in hit:
            st = int(o.get("step_px", 1))
            if st < mx: o["step_px"] = min(mx, st * 2); o["bumped"] = int(o.get("bumped", 0)) + 1; changed = True
    if new_runs:
        D = float(edl["duration"]); W = edl["canvas"]["w"]
        spans = [{"panel": n, "t0": round(max(0.0, r["t0"] - 0.05), 3), "t1": round(min(D, r["t1"] + 0.05), 3), "region": [0, int(y0), int(W), int(y1 - y0)],
                  "mean_diff": 0.0, "why": "whole frame still in the drawn clip"} for r in new_runs for n, y0, y1 in AV.panels(edl)]
        add_motion_ops(edl, spans, grid, smo); changed = True
    return changed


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
        rep["static_motion"] = {"spans": spans, "calibration": add_motion_ops(edl, spans, pr, smo)}
    if want_text:
        W, H = edl["canvas"]["w"], edl["canvas"]["h"]
        res = AV.place_all(_requests(edl), pr, tx.get("blockers") or [], tx.get("avoid") or {}, W, H, tx.get("margins") or {}, tx.get("screens"))
        apply_text_positions(edl, res); rep["text"] = res
    return rep


def edge_pass(edl, timeout):
    """Source-picture passes on the crops the EDL will draw, one 4 fps decode shared (bulk/edgetext.stream_frames):
    (1) spec render.window_frame (bulk/winframe.py): window segments centred / widened / neighbours padded on the real
    picture, measured the way QA content_centered reads the panel, big text cut at the window's left / right edge taken
    wholly in; (2) spec render.edge_text (bulk/edgetext.py): a text line cut at a crop's top / bottom edge leaves the
    picture (cam crop trimmed past it, window moved). -> report (reasons when skipped)."""
    if not AV.have_numpy(): return {"skipped": "numpy missing: cut text lines / window framing at panel edges not checked"}
    from .. import edgetext as ET, winframe as WF
    RD = edl.get("render") or {}; ecfg = RD.get("edge_text") or {}; wcfg = RD.get("window_frame") or {}
    if (edl.get("layout") or {}).get("id") != "facecam_screen":
        return {"skipped": f"layout {(edl.get('layout') or {}).get('id')}: only facecam_screen panels are checked"}
    rep = {}
    try: F = ET.stream_frames(edl, float(ecfg.get("fps", 4)), timeout)
    except Exception as ex: return {"skipped": f"source decode failed: {type(ex).__name__}: {str(ex)[:300]}"}
    if wcfg.get("enabled"):
        try:
            sh, sw = F[0][1].shape if F else (int(edl["source"]["h"]), int(edl["source"]["w"]))
            rep["window_frame"] = WF.apply(edl, wcfg, F, sw, sh, float(wcfg.get("max_scale", 2.5)))
        except Exception as ex: rep["window_frame"] = {"skipped": f"window_frame failed: {type(ex).__name__}: {str(ex)[:300]}"}
    if ecfg.get("enabled"):
        try: rep.update(ET.apply(edl, ecfg, timeout, frames=F))
        except Exception as ex: rep["edge_text_error"] = f"edge_text failed: {type(ex).__name__}: {str(ex)[:300]}"
    return rep


def border_pass(edl, timeout):
    """spec render.crop_border (bulk/render/border.py): flat source band inside the columns a whole-frame layout shows -> cut."""
    if not AV.have_numpy(): return {"skipped": "numpy missing: border in the crop columns not measured"}
    from .. import edgetext as ET
    from . import border as BO
    try: return BO.apply(edl, lambda ts: ET.source_frames(edl, ts, timeout))
    except Exception as ex: return {"skipped": f"crop_border failed: {type(ex).__name__}: {str(ex)[:300]}"}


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
    if (RD.get("crop_border") or {}).get("enabled") and not RD.get("border_done") and (edl.get("layout") or {}).get("id") in LY.WHOLE:
        rep["crop_border"] = border_pass(edl, timeout); RD["border_done"] = True; RD["border_report"] = rep["crop_border"]
    elif RD.get("border_done"): rep["crop_border"] = RD.get("border_report")
    if ((RD.get("edge_text") or {}).get("enabled") or (RD.get("window_frame") or {}).get("enabled")) and not RD.get("edge_done"):
        er = edge_pass(edl, timeout); RD["edge_done"] = True
        wf = er.pop("window_frame", None)
        if wf is not None: RD["window_frame_report"] = wf
        if (RD.get("edge_text") or {}).get("enabled") or "skipped" in er: RD["edge_report"] = er
    if RD.get("window_frame_report") is not None: rep["window_frame"] = RD["window_frame_report"]
    if RD.get("edge_report") is not None and (RD.get("edge_text") or {}).get("enabled"): rep["edge_text"] = RD["edge_report"]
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
    smo = (edl.get("render") or {}).get("static_motion") or {}
    sm = [o for o in edl.get("effects") or [] if o.get("op") == "static_motion"]
    if smo.get("enabled") and AV.have_numpy():                # evidence: the drawn clip, measured as the freeze rule does
        grid = _grid_of(out, edl, timeout)
        after = AV.static_after(edl, grid, sm, smo) if sm else []
        whole = AV.whole_after(edl, grid, sm, smo)
        rnd = int(RD.get("motion_round", 0)) + 1; RD["motion_round"] = rnd
        hist = RD.setdefault("motion_rounds", []); hist.append({"round": rnd, "whole": whole, "per_panel": after,
                                                                 "steps": sorted({(o["t0"], o["t1"], int(o.get("step_px", 1))) for o in sm})})
        left = [r for r in (whole or {}).get("runs") or [] if r["s"] >= float(smo.get("min_static_s", 1.0))]
        if left and rnd < int(smo.get("max_rounds", 3)) and bump_motion(edl, left, grid, smo):
            os.remove(out); return render(edl, out, threads, timeout, emoji_png)
        rep["static_motion_after"] = after; RD["static_motion_after"] = after; RD["static_motion_whole"] = whole
        RD["static_uncleared"] = [dict(r) for r in left]
        rep["static_motion_whole"] = whole; rep["static_uncleared"] = RD["static_uncleared"]; rep["motion_rounds"] = rnd
    rep["secs"] = round(time.time() - t0, 2); rep["out"] = out
    return rep
