#!/usr/bin/env python3
"""Real renderer + framing router: runs the engine's ucl/produce.py (plans, captions, audio, graphics, QA) with the
framing/ router deciding every 'split' clip's layout (footage-type classifier -> facecam_screen method / marked fallback).

What the router replaces inside the engine (patched at import, engine code untouched):
  ucl.framing.detect      -> stills at the beat times -> ScreenParser regions (separate venv, optional) + YuNet faces ->
                             samples grouped into shots by cam position -> framing.registry.route() per shot
                             (non-facecam types: engine detection = fallback; low confidence: handoff file + REVIEW)
  ucl.framing.window      -> the router's window: native scale, or zoom-to-content (spec framing.zoom fit_content: source
                             window narrower than 1080, scaled up to the panel); the cam panel takes every row above it (no gap)
  ucl.framing.follow_keys -> the router's eased window path (source clock -> output clock through the beats)
  layouts.split           -> cam crop (per-shot position, fixed size) on top, window crop scaled to 1080 x (1920 - seam)
                             below (window_filter(), lanczos), no seam bar (no black gap)
Campaign spec (--spec, resolved by python -m bulk.spec; docs/CAMPAIGN_SPEC.md) drives framing, captions, title, graphics
through bulk/spec_apply.py, and the clip ending (cuts.ending: next-speech guard, loop end frame, audio / video fade added to
the engine's ffmpeg graph by wrapping editplan.build_ffmpeg; report in framing.json spec_applied[].ending); keys the engine cannot honour are listed in framing.json spec_unhonoured. Without --spec the
old preset (--preset presets/x/facecam_screen.json: pan_px_s, hold_px, max_cam_frac, captions.style, graphics_off) works.

usage: python -m bulk.render_bridge <engine_dir> <produce.py args...> [--spec spec.json | --preset presets/x/facecam_screen.json]
         [--words <job_dir>/cache/<fid>_words.json] [--framing-out <dir>]
env:   UCL_SP_PY (ScreenParser venv python), UCL_SP_PT (weights), UCL_SP_SCRIPT (ci/oss/screenparse.py),
       UCL_FONTS_STATUS (bulk/fonts.py status json: which caption fonts are installed)
"""
import json, os, subprocess, sys, tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = {"framing": [], "sections": None, "words": [], "applied": [], "unhonoured": [], "render_engine": "engine"}


def _pop(a, k, d=None):
    if k in a:
        i = a.index(k); v = a[i + 1]; del a[i:i + 2]; return v
    return d


def expr(keys, i):
    """Piecewise-linear ffmpeg expression of t through keyframes [(t, x, y)] (i=1 x, i=2 y); constant -> number."""
    vals = [(float(k[0]), int(k[i])) for k in keys]
    if len({v for _, v in vals}) <= 1: return str(vals[0][1]) if vals else "0"
    e = str(vals[-1][1])
    for (t0, v0), (t1, v1) in reversed(list(zip(vals, vals[1:]))):
        seg = str(v0) if v0 == v1 else f"{v0}+({v1 - v0})*(t-{t0:.3f})/{max(1e-3, t1 - t0):.3f}"
        e = f"if(lt(t\\,{t1:.3f})\\,{seg}\\,{e})"
    return f"'if(lt(t\\,{vals[0][0]:.3f})\\,{vals[0][1]}\\,{e})'"


def fit_tail(src, out, w, h, pw, ph, fit):
    """Fit-inside (framing/focus.py crop_for fit, owner rule: a video is never cropped): the crop [src] (w x h) shown whole
    at scale fit['s'] centred in pw x ph, over a blurred, darkened fill of the same crop scaled to cover the panel (no
    letterbox bars, no flat pad rows). -> filter lines ending in [out]."""
    s_ = float(fit["s"]); fw, fh = max(2, int(round(w * s_)) // 2 * 2), max(2, int(round(h * s_)) // 2 * 2)
    fw, fh = min(fw, pw), min(fh, ph)
    if fit.get("fill") == "page":         # a page / chart shown whole (framing.zoom.min_fit): the page colour around it, no band
        return [f"[{src}]scale={fw}:{fh}:flags=lanczos,pad={pw}:{ph}:({pw}-{fw})/2:({ph}-{fh})/2:color={_fill_hex(fit.get('color') or [255, 255, 255])},setsar=1[{out}]"]
    return [f"[{src}]split[{out}fa][{out}fb]",
            f"[{out}fa]scale={pw}:{ph}:force_original_aspect_ratio=increase:flags=bilinear,crop={pw}:{ph},boxblur=24:2,eq=brightness=-0.06:saturation=0.9[{out}bg]",
            f"[{out}fb]scale={fw}:{fh}:flags=lanczos[{out}fg]",
            f"[{out}bg][{out}fg]overlay=({pw}-{fw})/2:({ph}-{fh})/2,setsar=1[{out}]"]


def _fill_hex(c):
    """side_fill colour [b, g, r] (cv2 frame order, focus.content_extent) -> ffmpeg 0xRRGGBB."""
    b, g, r = [max(0, min(255, int(v))) for v in (list(c) + [255, 255, 255])[:3]]
    return f"0x{r:02X}{g:02X}{b:02X}"


def _src_crop(w, h, xs, ys, fill):
    """crop filter text for a window w x h at (xs, ys). fill (framing/focus.py side_fill, centred content column): only
    w - l - r source px from x + l are cropped and padded back to w with the page colour (equal margins, no neighbours)."""
    if not fill: return f"crop={w}:{h}:{xs}:{ys}"
    l, r = int(fill.get("l", 0)) // 2 * 2, int(fill.get("r", 0)) // 2 * 2; sw = int(w) - l - r
    if sw < 2: return f"crop={w}:{h}:{xs}:{ys}"
    xs = str(xs)
    xs2 = (xs[:-1] + f"+{l}'") if (xs.startswith("'") and xs.endswith("'")) else str(int(float(xs)) + l)
    return f"crop={sw}:{h}:{xs2}:{ys},pad={w}:{h}:{l}:0:color={_fill_hex(fill.get('color') or [255, 255, 255])}"


def window_filter(inp, out, win, ph, keys=None, pw=1080):
    """[inp] -> crop of the router window (w x h source px at the path position) -> scale to pw x ph (lanczos) -> [out].
    Native: w = pw (scale 1). Zoom fit_content: w < pw, so the crop is enlarged by pw / w (constant, never animated).
    win['fit'] (fit inside): the crop is shown whole over a blurred fill (fit_tail)."""
    xs = expr(keys, 1) if keys else str(win["x"]); ys = expr(keys, 2) if keys else str(win["y"])
    if win.get("fit"):
        return [f"[{inp}]crop={win['w']}:{win['h']}:{xs}:{ys}[{out}cr]", *fit_tail(f"{out}cr", out, win["w"], win["h"], pw, ph, win["fit"])]
    return [f"[{inp}]{_src_crop(win['w'], win['h'], xs, ys, win.get('side_fill'))},scale={pw}:{ph}:flags=lanczos,setsar=1[{out}]"]


def segments_filter(inp, out, segs, pw, ph):
    """Per-segment window (spec framing.zoom fit_content, framing/focus.py): [inp] -> each segment's own crop size (w x h
    source px, same panel aspect) at its eased path -> scale to pw x ph -> [out]. One segment = one crop (window_filter).
    Several: split + trim per segment (timestamps kept, so the crop x/y expressions read the clip clock t) + setpts +
    concat; the zoom changes only at a segment's start (hard cut). segs: [{"t0", "t1", "w", "h", "keys": [(t, x, y)]}] on
    the output clock, contiguous, first t0 = 0. Tested with ffmpeg 6/7 on a synthetic 1920x1080 source (bulk/tests)."""
    if len(segs) == 1:
        sg = segs[0]; k = sg.get("keys") or []
        return window_filter(inp, out, {"w": sg["w"], "h": sg["h"], "x": k[0][1] if k else 0, "y": k[0][2] if k else 0, "fit": sg.get("fit"),
                                        "side_fill": sg.get("side_fill")},
                             ph, k if len(k) > 1 else None, pw)
    n = len(segs); lines = [f"[{inp}]split={n}" + "".join(f"[{out}i{k}]" for k in range(n))]
    for k, sg in enumerate(segs):
        keys = sg.get("keys") or [(sg["t0"], 0, 0)]
        xs = expr(keys, 1) if len({kk[1] for kk in keys}) > 1 else str(int(keys[0][1]) // 2 * 2)
        ys = expr(keys, 2) if len({kk[2] for kk in keys}) > 1 else str(int(keys[0][2]) // 2 * 2)
        trim = f"trim=start={sg['t0']:.3f}" if k else "trim=start=0"
        if k < n - 1: trim += f":end={segs[k + 1]['t0']:.3f}"
        if sg.get("fit"):
            lines.append(f"[{out}i{k}]{trim},crop={int(sg['w']) // 2 * 2}:{int(sg['h']) // 2 * 2}:{xs}:{ys},setpts=PTS-STARTPTS[{out}c{k}]")
            lines += fit_tail(f"{out}c{k}", f"{out}s{k}", int(sg["w"]) // 2 * 2, int(sg["h"]) // 2 * 2, pw, ph, sg["fit"])
            continue
        lines.append(f"[{out}i{k}]{trim},{_src_crop(int(sg['w']) // 2 * 2, int(sg['h']) // 2 * 2, xs, ys, sg.get('side_fill'))},"
                     f"scale={pw}:{ph}:flags=lanczos,setsar=1,setpts=PTS-STARTPTS[{out}s{k}]")
    lines.append("".join(f"[{out}s{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=0[{out}]")
    return lines


def cam_crop(shots, cam_h, sw, sh, pw=1080):
    """Cam panel crop: one size for the clip, a position per shot, INSIDE every shot's cam rect (pixel-exact edges from
    framing/focus.py refine_cam) with the even rounding done inward, so no page / border row or column above, below or
    beside the cam reaches the panel (run 51326272201: 7-10 white rows at the top of c3, c4, c5). shots: [(t0, t1, Box)].
    -> (cw, ch, [(t0, t1, x, y)])."""
    from framing.focus import ceil_even, floor_even
    rects = [(a, e, ceil_even(max(0, c.x1)), ceil_even(max(0, c.y1)), floor_even(min(sw, c.x2)), floor_even(min(sh, c.y2))) for a, e, c in shots]
    aw = min(x2 - x1 for _, _, x1, _, x2, _ in rects); ah = min(y2 - y1 for _, _, _, y1, _, y2 in rects)
    ar = pw / float(cam_h)
    cw = floor_even(min(aw, ah * ar)); ch = floor_even(cw / ar)
    if ch > ah: ch = floor_even(ah); cw = floor_even(ch * ar)
    pos = []
    for a, e, x1, y1, x2, y2 in rects:
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        x = max(x1, min(x2 - cw, floor_even(cx - cw / 2))); y = max(y1, min(y2 - ch, floor_even(cy - ch / 2)))
        pos.append((a, e, int(x), int(y)))
    return int(cw), int(ch), pos


MOTION_DT = 0.4          # s between a sample's frame and its motion frame (framing/focus.py motion share)


def segments_out(segs, beats, sw, sh, min_s=2.0, rate=4):
    """Source-clock window segments (framing/focus.py via facecam_screen) -> output-clock segments for segments_filter:
    each beat's span is split at segment starts and mapped to the output (b['at']); consecutive pieces of the same segment
    join; a piece shorter than min_s (a beat trimmed by the edit) joins its previous neighbour's segment (first piece:
    the next one's), so the crop never flickers. Positions sampled at `rate` per second from the segment's own eased path,
    clamped inside the frame. -> [{"t0", "t1", "w", "h", "s", "keys", "seg", "kind", "focus", ...}], first t0 = 0."""
    from framing.interface import Keyframe
    from framing.run import window_at
    if not segs: return []
    def seg_idx(t):
        for k, sg in enumerate(segs):
            if sg["t0"] - 1e-6 <= t < sg["t1"]: return k
        return len(segs) - 1 if t >= segs[-1]["t0"] else 0
    pieces = []
    for b in beats:
        cuts = sorted({b["s"], b["e"], *[sg["t0"] for sg in segs if b["s"] < sg["t0"] < b["e"]]})
        for a, e in zip(cuts, cuts[1:]):
            if e - a < 1e-3: continue
            k = seg_idx((a + e) / 2); o0 = b["at"] + a - b["s"]; o1 = b["at"] + e - b["s"]
            if pieces and pieces[-1]["seg"] == k and abs(pieces[-1]["t1"] - o0) < 0.06: pieces[-1]["t1"] = o1; pieces[-1]["map"].append((o0, o1, b, a))
            else: pieces.append({"t0": o0, "t1": o1, "seg": k, "map": [(o0, o1, b, a)]})
    if not pieces: return []
    while len(pieces) > 1:
        i = next((i for i, pc in enumerate(pieces) if pc["t1"] - pc["t0"] < min_s), None)
        if i is None: break
        j = i - 1 if i > 0 else i + 1; lo, hi = min(i, j), max(i, j)
        pieces[lo:hi + 1] = [{"t0": pieces[lo]["t0"], "t1": pieces[hi]["t1"], "seg": pieces[j]["seg"], "map": pieces[lo]["map"] + pieces[hi]["map"]}]
        out = []
        for pc in pieces:
            if out and out[-1]["seg"] == pc["seg"]: out[-1] = dict(out[-1], t1=pc["t1"], map=out[-1]["map"] + pc["map"])
            else: out.append(pc)
        pieces = out
    pieces[0]["t0"] = 0.0
    res = []
    for i, pc in enumerate(pieces):
        sg = segs[pc["seg"]]; P_ = [Keyframe(p[0], p[1], p[2]) for p in sg["path"]]; w, h = int(sg["w"]) // 2 * 2, int(sg["h"]) // 2 * 2
        keys = []
        for (o0, o1, b, a) in pc["map"]:
            n = max(1, int((o1 - o0) * rate))
            for q in range(n + 1):
                to = o0 + (o1 - o0) * q / n; ts = b["s"] + (to - b["at"])
                x, y = window_at(P_, ts)
                fl = sg.get("side_fill") or {}
                x = int(max(-int(fl.get("l", 0)), min(sw - w + int(fl.get("r", 0)), x))) // 2 * 2; y = int(max(0, min(sh - h, y))) // 2 * 2
                if not keys or to > keys[-1][0] + 1e-3: keys.append((round(to, 3), x, y))
        if keys: keys[0] = (round(pc["t0"], 3), keys[0][1], keys[0][2])
        try: keys = FR_simplify(keys)
        except Exception: pass
        fit = sg.get("fit")
        res.append({"t0": round(pc["t0"], 3), "t1": round(pieces[i + 1]["t0"], 3) if i + 1 < len(pieces) else round(pc["t1"], 3),
                    "w": w, "h": h, "s": float(fit["s"]) if fit else round(1080.0 / w, 4), "fit": fit, "keys": keys, "seg": pc["seg"], "kind": sg.get("kind"),
                    "focus": sg.get("focus"), "content": sg.get("content"), "sidebar_x": sg.get("sidebar_x"),
                    "sidebar_in_window": sg.get("sidebar_in_window"), "target_whole": sg.get("target_whole"), "video_cut": sg.get("video_cut"),
                    "side_fill": None if fit else sg.get("side_fill"), "centre": sg.get("centre")})
    return res


def FR_simplify(keys, tol=2):
    """Drop keys that lie on the line between their neighbours (within tol px)."""
    if len(keys) <= 2: return keys
    out = [keys[0]]
    for a, b, c in zip(keys, keys[1:], keys[2:]):
        f = (b[0] - a[0]) / max(1e-6, c[0] - a[0])
        if abs(a[1] + f * (c[1] - a[1]) - b[1]) > tol or abs(a[2] + f * (c[2] - a[2]) - b[2]) > tol: out.append(b)
    out.append(keys[-1]); return out


BORDER_MAX_PX, BORDER_STD = 24, 4.0


def frame_border(grays, max_px=BORDER_MAX_PX, std_max=BORDER_STD, share=0.8):
    """Source border at each frame edge from the sampled stills (grey arrays): the leading lines that are uniform (std <
    std_max) in >= share of the stills, at most max_px, followed by a line with picture in it. -> {top, bottom, left,
    right} (px, only sides > 0) or {}. A wide flat area (sky, a dark scene) runs past max_px and is no border."""
    import numpy as np
    if not grays: return {}
    out = {}
    for side in ("top", "bottom", "left", "right"):
        ns = []
        for g in grays:
            a = g.astype(np.float32)
            lines = {"top": a, "bottom": a[::-1], "left": a.T, "right": a.T[::-1]}[side]
            n = 0
            while n <= max_px and n < lines.shape[0] and float(lines[n].std()) < std_max: n += 1
            ns.append(n)
        ns.sort(); n = ns[int(len(ns) * (1 - share))] if len(ns) > 1 else ns[0]
        if 0 < n <= max_px and sum(1 for x in ns if x >= n) >= share * len(ns): out[side] = int(n)
    return out


def regions_for(stills):
    """-> {still_path: [Box]} from ScreenParser, or {} when it is not installed (router then works from faces only)."""
    from framing.interface import Box
    py, pt = os.environ.get("UCL_SP_PY"), os.environ.get("UCL_SP_PT")
    sc = os.environ.get("UCL_SP_SCRIPT", os.path.join(REPO, "ci", "oss", "screenparse.py"))
    if not (py and pt and os.path.exists(py) and os.path.exists(pt)): return {}
    od = tempfile.mkdtemp(prefix="sp_")
    r = subprocess.run([py, sc, pt, od, *stills], capture_output=True, text=True)
    out = {}
    for p in stills:
        bp = os.path.join(od, os.path.splitext(os.path.basename(p))[0] + ".boxes.json")
        if os.path.exists(bp):
            out[p] = [Box(*d["px"], label=d["label"], conf=d["conf"]) for d in json.load(open(bp))["detections"]]
    if not out: STATE.setdefault("errors", []).append(f"screenparser rc {r.returncode}: {r.stderr[-300:]}")
    return out


def _words_local(path):
    S = STATE["sections"]
    if not S: return []
    w = next((x for x in S["windows"] if os.path.abspath(x["path"]) == os.path.abspath(path)), None)
    if not w: return []
    return [dict(x, s=x["s"] - w["a"], e=x["e"] - w["a"]) for x in STATE["words"] if w["a"] <= x["s"] <= w["b"]]


def shots_by_cam(samples, W, H):
    """Consecutive samples whose cam box stays put (<= 5 % of width) form one shot; the cam is re-detected per shot."""
    from framing.classify import cam_box
    groups, prev = [], None
    for s in samples:
        c = cam_box(s, W, H)
        if groups and (c is None or prev is None or (abs(c.cx - prev.cx) <= 0.05 * W and abs(c.cy - prev.cy) <= 0.05 * H)):
            groups[-1].append(s)
        else: groups.append([s])
        prev = c or prev
    return groups


def install(eng, preset, spec=None):
    # engine modules import each other both as packages (ucl.x) and flat (evidence_sheet, verify: ucl/ is on the path when
    # ucl/produce.py runs as a script), so both roots go on the path (run 50505659678: ModuleNotFoundError evidence_sheet)
    sys.path.insert(0, eng); sys.path.insert(1, REPO); sys.path.append(os.path.join(eng, "ucl"))   # appended: ucl/framing.py must not shadow framing/
    import numpy as np, cv2
    import ucl.framing as FR, layouts, faces as FD
    from framing.interface import Box, Sample, Shot
    from framing.registry import route
    from framing.methods import facecam_screen as FS
    from framing.run import window_at
    fp = (preset or {}).get("framing") or {}
    cfg = (spec or {}).get("framing")                   # spec framing section -> facecam_screen (zoom, header, follow, cam)
    if cfg and STATE.get("render_engine") != "repo" and float(((cfg.get("zoom") or {}).get("min_fit", 1.0))) < 1.0:
        import copy                                     # framing.zoom.min_fit is a repo-renderer switch: the engine path keeps zoom.min
        cfg = copy.deepcopy(cfg); cfg["zoom"]["min_fit"] = 1.0
    FS.PAN_PX_S = fp.get("pan_px_s", FS.PAN_PX_S); FS.HOLD_PX = fp.get("hold_px", FS.HOLD_PX); FS.MAX_CAM_FRAC = fp.get("max_cam_frac", FS.MAX_CAM_FRAC)
    orig_detect, orig_window, orig_follow, orig_split = FR.detect, FR.window, FR.follow_keys, layouts.split

    def detect(path, times, hint=None):
        sw, sh = FR.size(path); td = tempfile.mkdtemp(prefix="st_")
        ts = sorted(set(round(t, 2) for t in times))
        if len(ts) < 8 and ts:            # at least 8 samples across the clip span (cams move; shots change)
            a, b = ts[0], ts[-1]; ts = sorted(set(ts + [round(a + (b - a) * i / 7, 2) for i in range(8)]))
        stills = []
        for t in ts:
            im = FR.still(path, t)
            if im is not None:
                p = os.path.join(td, f"s_{t:08.2f}.jpg"); cv2.imwrite(p, im, [cv2.IMWRITE_JPEG_QUALITY, 92]); stills.append((t, p, im))
        focus_px = bool(cfg and ((cfg.get("zoom") or {}).get("mode") == "fit_content"))
        nxt = {}
        if focus_px:                      # a second frame 0.4 s later per sample: motion = playing video vs still / scroll
            for t, _, im in stills:
                im2 = FR.still(path, t + MOTION_DT)
                if im2 is not None and im2.shape == im.shape: nxt[t] = cv2.cvtColor(im2, cv2.COLOR_BGR2GRAY)
        if not stills: return orig_detect(path, times, hint)
        regs = regions_for([p for _, p, _ in stills])
        samples, face_rec = [], []
        for t, p, im in stills:
            fs = [Box(x, y, x + w, y + h, "face", sc) for x, y, w, h, sc in FD.detect(im, min_size=20)]
            sm = Sample(t, regs.get(p, []), fs)
            sm.pix = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)          # cam edges from pixels (framing/focus.py refine_cam)
            if focus_px: sm.pix_rgb = im                            # page colour for the centred column's side fill (BGR)
            if focus_px: sm.pix_next = nxt.get(t)
            samples.append(sm)
            face_rec += [{"t": t, "box": [int(f.x1), int(f.y1), int(f.x2), int(f.y2)]} for f in fs]
        words = _words_local(path); shots = []
        kw = {"cfg": cfg} if cfg else {}
        for k, g in enumerate(shots_by_cam(samples, sw, sh)):
            a, b = g[0].t, g[-1].t
            shot = Shot(f"{os.path.basename(path)}_s{k + 1}", a, b, sw, sh, g, [w for w in words if a - 3 <= w["s"] <= b + 3])
            shots.append((shot, route(shot, **kw)))
        # one cam panel height per clip; zoom-to-focus shots carry their own per-segment crops (segments_filter), so only the
        # cam panel height is shared: shots with another height are re-framed with the clip's largest need
        fc = [r for _, r in shots if r.method == "facecam_screen" and r.cam is not None and r.window]
        foc = [r for r in fc if r.window.get("zoom") == "focus"]
        if foc:
            ch_ = max(max(r.cam_h for r in fc), max(r.window.get("cam_h_need", 0) for r in foc))
            shots = [(sh_, route(sh_, force_cam_h=ch_, **kw) if (r.method == "facecam_screen" and r.cam is not None and r.cam_h != ch_) else r)
                     for sh_, r in shots]
            fc = []
        # legacy (mode none / old fit_content): one output geometry per clip (ffmpeg crop size is fixed): shots whose zoomed
        # windows differ are re-framed with the widest window (smallest zoom) so every shot's content still fits
        if len({(r.window["w"], r.window["h"], r.cam_h) for r in fc}) > 1 and any(r.window.get("scale", 1) > 1.0001 for r in fc):
            big = max(fc, key=lambda r: r.window["w"]); fw = (big.window["w"], big.window["h"], big.cam_h)
            shots = [(sh_, route(sh_, force_window=fw, **kw) if (r.method == "facecam_screen" and r.cam is not None) else r) for sh_, r in shots]
        rec = {"path": os.path.basename(path), "screenparser": bool(regs), "shots": [dict(r.to_json(), shot=s.shot_id, start=s.start, end=s.end)
                                                                                      for s, r in shots]}
        # page boxes per sampled still (source pixels) for output QA: Image/Video = the page's picture / post area (ScreenParser
        # at iou 0.10 gives one box for a whole X post, embedded video included; run 51090889963: no separate Video box), only
        # boxes narrower than 60 % of the frame (a page column, never the whole screen); Window = a separate app window
        # (a call, another program), whose faces always count.
        rec["media"] = [{"t": t, "label": b.label, "box": [round(b.x1), round(b.y1), round(b.x2), round(b.y2)]}
                        for t, p, _ in stills for b in regs.get(p, [])
                        if (b.label in ("Image", "Video") and b.w < 0.6 * sw) or b.label == "Window"]
        if STATE.get("render_engine") == "repo":        # faces in pictures (avatars, photos) tagged with QA face_in_window's rule
            try:                                        # (repo renderer only: the engine path's placement stays as it was)
                from bulk import placement as PL_
                PL_.tag_picture_faces(face_rec[:200], {t: cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) for t, _, im in stills}, rec["media"])
            except Exception as ex: STATE.setdefault("errors", []).append(f"tag_picture_faces: {type(ex).__name__}: {ex}"[:200])
        rec["faces"] = face_rec[:200]                   # faces per still (source px): text placement keeps clear of the live ones
        if STATE.get("render_engine") == "repo":        # uniform rows / columns at the frame edge (a source border): the repo
            try:                                        # renderer's whole-frame layouts cut them off (run 51808525751 c1 top band)
                b_ = frame_border([cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) for _, _, im in stills])
                if b_: rec["src_border"] = b_
            except Exception as ex: STATE.setdefault("errors", []).append(f"frame_border: {type(ex).__name__}: {ex}"[:200])
        STATE["framing"].append(rec)
        good = [(s, r) for s, r in shots if r.method == "facecam_screen" and r.cam is not None and r.window]
        if not good:
            d = orig_detect(path, times, hint); d["why"] = "router: no facecam_screen shot -> engine fallback; " + d.get("why", ""); rec["used"] = "engine_fallback"
            if STATE.get("render_engine") == "repo":      # render.engine=repo draws the router geometry itself (bulk/render)
                rec.update(src_w=sw, src_h=sh)
            return d
        # one output geometry per clip: the shot with the largest cam panel need decides cam_h; window = router window
        s0, r0 = good[0]
        ww, wh = r0.window["w"], r0.window["h"]; panel_h = r0.window.get("panel_h", wh); scale = 1080.0 / ww
        cam_h = (1920 - panel_h) // 2 * 2; panel_h = 1920 - cam_h
        segs = []
        for s_, r_ in good:                               # zoom-to-focus: every shot's segments, source clock, in order
            for sg in (r_.window or {}).get("segments") or []: segs.append(dict(sg, shot=s_.shot_id))
        if scale <= 1.0001 and not segs: wh = panel_h     # native: window rows = panel rows
        cw, ch, cam_pos = cam_crop([(s.start, s.end, r.cam) for s, r in good], cam_h, sw, sh)
        path_src = []
        for s, r in good: path_src += [(k.t, k.x, k.y) for k in r.path]
        conf = min(r.confidence for _, r in good)
        layouts.SEAM = cam_h
        rec.update(used="router", cam_h=cam_h, window=[ww, wh], panel_h=panel_h, scale=round(scale, 4), cam_crop=[cw, ch], cam_pos=cam_pos, confidence=conf,
                   handoff=[r.handoff for _, r in shots if r.handoff], targets=[t for _, r in good for t in r.targets])
        if segs: rec.update(segments=segs, zoom="focus", scales=sorted({sg["scale"] for sg in segs}))
        cam = {"x": cam_pos[0][2], "y": cam_pos[0][3], "w": cw, "h": ch, "router": True, "seam": cam_h, "cam_pos": cam_pos,
               "path_src": sorted(path_src), "win": [ww, wh], "conf": conf}
        return {"kind": "cam_activity", "cam": cam, "activity": [0, 0, sw, sh],
                "why": f"router facecam_screen conf {conf} ({len(good)} shot(s), screenparser={'on' if regs else 'off'})"}

    def window(nc, sw, sh, pw, ph, bounds=None, avoid=None):
        rec = STATE["framing"][-1] if STATE["framing"] else {}
        if rec.get("used") != "router": return orig_window(nc, sw, sh, pw, ph, bounds, avoid)
        ww, wh = rec["window"]; k = (rec["shots"][0].get("path") or [{"x": 0, "y": 0}])[0]
        sc = float(rec.get("scale") or 1.0)
        if rec.get("segments"):   # zoom-to-focus: per-segment crops; follow_keys maps them to the output clock (segs_out)
            s0 = rec["segments"][0]; p0 = s0["path"][0]
            return {"x": int(p0[1]) // 2 * 2, "y": int(p0[2]) // 2 * 2, "w": int(s0["w"]) // 2 * 2, "h": int(s0["h"]) // 2 * 2,
                    "s": float(s0["scale"]), "fit": s0.get("fit"), "side_fill": s0.get("side_fill"), "dw": pw, "dh": ph, "pad": False, "free": [0, 0, sw, sh], "router": True, "zoom": "focus",
                    "segs": rec["segments"]}
        if sc > 1.0001:       # zoom fit_content: the source window is scaled up to fill the panel (no pad)
            return {"x": int(k["x"]) // 2 * 2, "y": int(k["y"]) // 2 * 2, "w": ww // 2 * 2, "h": wh // 2 * 2, "s": round(sc, 4), "dw": pw, "dh": ph,
                    "pad": False, "free": [0, 0, sw, sh], "router": True, "zoom": "fit_content"}
        dw, dh = min(pw, ww) // 2 * 2, min(ph, wh) // 2 * 2
        return {"x": int(k["x"]) // 2 * 2, "y": int(k["y"]) // 2 * 2, "w": ww // 2 * 2, "h": wh // 2 * 2, "s": 1.0, "dw": dw, "dh": dh,
                "pad": dw < pw - 1 or dh < ph - 1, "free": [0, 0, sw, sh], "router": True}

    def follow_keys(path, beats, win, sw, sh, cam=None, bounds=None):
        if not (cam and cam.get("router")): return orig_follow(path, beats, win, sw, sh, cam, bounds)
        if win.get("segs"):
            so = segments_out(win["segs"], beats, sw, sh, min_s=float(((cfg or {}).get("focus") or {}).get("min_seg_s", 2.0)))
            win["segs_out"] = so; s0 = so[0]
            win.update(x=s0["keys"][0][1], y=s0["keys"][0][2], w=s0["w"], h=s0["h"], s=s0["s"], fit=s0.get("fit"), side_fill=s0.get("side_fill"))
            ck = []
            for b in beats:
                pos = next(((x, y) for a, e, x, y in cam["cam_pos"] if a - 0.5 <= (b["s"] + b["e"]) / 2 <= e + 0.5), cam["cam_pos"][0][2:])
                ck.append((round(b["at"], 3), pos[0], pos[1]))
            cam["cam_keys"] = ck
            keys = [k for sg in so for k in sg["keys"]]
            if len({(k[1], k[2]) for k in keys}) == 1: keys = keys[:1] + [(keys[0][0] + 0.001, keys[0][1], keys[0][2])]
            return keys
        from framing.interface import Keyframe
        P = [Keyframe(t, x, y) for t, x, y in cam["path_src"]]
        keys, ck = [], []
        for b in beats:
            n = max(2, int((b["e"] - b["s"]) * 4))
            for i in range(n + 1):
                t = b["s"] + (b["e"] - b["s"]) * i / n; x, y = window_at(P, t) if P else (win["x"], win["y"])
                x = int(max(0, min(sw - win["w"], x))) // 2 * 2; y = int(max(0, min(sh - win["h"], y))) // 2 * 2
                keys.append((round(b["at"] + t - b["s"], 3), x, y))
            pos = next(((x, y) for a, e, x, y in cam["cam_pos"] if a - 0.5 <= (b["s"] + b["e"]) / 2 <= e + 0.5), cam["cam_pos"][0][2:])
            ck.append((round(b["at"], 3), pos[0], pos[1]))
        cam["cam_keys"] = ck
        out = FR.simplify(keys, tol=2)
        if len({(k[1], k[2]) for k in out}) == 1: out = out[:1] + [(out[0][0] + 0.001, out[0][1], out[0][2])]   # constant: keep keys
        return out

    def split(cam, fps, panel=None):
        if not (cam and cam.get("router") and panel): return orig_split(cam, fps, panel)
        seam = int(cam["seam"]); cw, ch = cam["w"], cam["h"]
        ck = cam.get("cam_keys") or [(0, cam["x"], cam["y"])]
        if len({(x, y) for _, x, y in ck}) > 1:      # cam moved between shots: step to each shot's position
            ex = lambda i: "'" + "".join(f"if(lt(t\\,{t1:.3f})\\,{a[i]}\\," for a, (t1, _, _) in zip(ck, ck[1:])) + str(ck[-1][i]) + ")" * (len(ck) - 1) + "'"
            cx, cy = ex(1), ex(2)
        else: cx, cy = ck[0][1], ck[0][2]
        f = [f"[vc]fps={fps},split[c1][c2]",
             f"[c1]crop={cw}:{ch}:{cx}:{cy},scale=1080:{seam}:flags=lanczos,unsharp=5:5:0.7:5:5:0,eq=contrast=1.05:saturation=1.1[cam]",
             *(segments_filter("c2", "game", panel["win"]["segs_out"], 1080, 1920 - seam) if panel["win"].get("segs_out")
               else window_filter("c2", "game", panel["win"], 1920 - seam, panel.get("keys")) if not panel["win"].get("pad")
               else FR.chain("c2", "game", panel["win"], 1080, 1920 - seam, panel.get("keys"))),
             "[cam][game]vstack[st]"]
        return f, {"caption_y": seam, "bar_y": seam - 6, "action": (0, seam, 1080, 1920 - seam)}

    orig_still = getattr(FR, "still_check", None)

    def still_check(P, out_jpg):
        """Engine pre-render still check, run once per window segment with that segment's crop size and scale (the engine
        reads one win w/h/s), rows merged: each row's 'window enlarged xS (zoom)' carries its own segment's S."""
        V = (P.get("video") or [{}])[0]; L = V.get("layout") or {}; pn = L.get("panel") or {}; so = (pn.get("win") or {}).get("segs_out")
        if not so or len(so) < 2 or orig_still is None: return orig_still(P, out_jpg)
        beats = (P.get("director") or {}).get("beats") or []; rows = []; sheets = []
        for k, sg in enumerate(so):
            bs = [b for b in beats if sg["t0"] <= b["at"] + (b["e"] - b["s"]) / 2 < sg["t1"]]
            if not bs: continue
            P2 = dict(P); V2 = dict(V); L2 = dict(L)
            L2["panel"] = dict(pn, win=dict(pn["win"], x=sg["keys"][0][1], y=sg["keys"][0][2], w=sg["w"], h=sg["h"], s=sg["s"]), keys=sg["keys"] if len(sg["keys"]) > 1 else None)
            V2["layout"] = L2; P2["video"] = [V2] + list((P.get("video") or [])[1:]); P2["director"] = dict(P.get("director") or {}, beats=bs)
            r = orig_still(P2, out_jpg[:-4] + f".seg{k}.jpg")
            for row in (r.get("evidence") or {}).get("beats") or []: rows.append(dict(row, seg=k, seg_scale=sg["s"]))
            sheets.append(os.path.basename(out_jpg[:-4] + f".seg{k}.jpg"))
        fails = [r for r in rows if r.get("why")]
        return {"id": "frame_check", "required": False, "ran": True, "status": "REVIEW" if fails else "PASS",
                "evidence": {"beats": rows, "sheet": sheets, "segments": len(so), "reason": "frame_check" if fails else None}}

    FR.detect, FR.window, FR.follow_keys, layouts.split = detect, window, follow_keys, split
    if orig_still is not None: FR.still_check = still_check


def legacy_view(S):
    """Resolved spec -> the old preset shape install() and the no-spec path read (framing params)."""
    F = S.get("framing") or {}
    return {"framing": {"pan_px_s": (F.get("follow") or {}).get("pan_px_s", 600), "hold_px": (F.get("follow") or {}).get("hold_px", 24),
                        "max_cam_frac": (F.get("cam") or {}).get("max_frac", 0.42)},
            "captions": {"style": (S.get("captions") or {}).get("style", "seam_highlight")}}


def fonts_installed():
    p = os.environ.get("UCL_FONTS_STATUS")
    if not (p and os.path.exists(p)): return None
    try: return {x for f in json.load(open(p)).get("fonts", []) if f.get("status") == "ok" for x in (f.get("id"), f["family"]) if x}
    except Exception: return None


def _local_words(out, plan=None):
    """the clip's own words on the plan's clock: the section window's words (job words shifted, as framing uses them), else
    <out dir>/sub_c<N>/cache/<fid>_words.json (the file output QA reads)"""
    import re
    src = (((plan or {}).get("sources") or {}).get("main") or {}).get("path", "")
    w = _words_local(src) if src else []
    if w: return sorted(w, key=lambda x: x["s"])
    m = re.match(r"(.+)_c(\d+)\.mp4$", os.path.basename(out))
    if not m: return []
    p = os.path.join(os.path.dirname(out), f"sub_c{m.group(2)}", "cache", f"{m.group(1)}_words.json")
    if not os.path.exists(p): return []
    W = json.load(open(p, encoding="utf-8")); W = W.get("words", []) if isinstance(W, dict) else W
    return sorted(W, key=lambda x: x["s"])


def _frame_at(plan, size=(32, 18)):
    """t_out -> grey bytes of the source frame shown at t_out (first video layer's clips), None when unmapped"""
    src = ((plan.get("sources") or {}).get("main") or {}).get("path", "")
    clips = ((plan.get("video") or [{}])[0].get("clips") or [])
    def at(t):
        for c in clips:
            n = float(c["out"]) - float(c["in"])
            if c["at"] - 1e-3 <= t <= c["at"] + n + 1e-3:
                st = float(c["in"]) + t - c["at"]
                r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0, st):.3f}", "-i", src, "-frames:v", "1", "-vf",
                                    f"scale={size[0]}:{size[1]},format=gray", "-f", "rawvideo", "-"], capture_output=True)
                return r.stdout if len(r.stdout) == size[0] * size[1] else None
        return None
    return at


def ending_prepare(plan, out, S):
    """Render side of spec cuts.ending (bulk/endings.py) for one plan, before it is compiled: next-speech guard (shrink
    the end to >= guard_s before the next word, in case the engine's edge padding moved it), style loop (shrink to the
    end frame closest to the first frame, else clean), fade lengths (audio fade never longer than the tail). -> report
    (times only) that the build_ffmpeg wrapper completes with the filters it added; framing.json spec_applied[].ending."""
    from bulk import endings as EN
    cfg = dict(STATE["ending_cfg"]); P = EN.params(S)
    words = _local_words(out, plan)
    snap = None
    if STATE.get("render_engine") == "repo" and EN.snap_params(S).get("enabled"):   # cuts.ending.snap: repo renderer only
        try: snap = EN.snap_plan(plan, words, S, ((plan.get("sources") or {}).get("main") or {}).get("path"))
        except Exception as ex: snap = {"enabled": True, "error": f"{type(ex).__name__}: {ex}"[:300]}
    D = float(plan.get("duration") or 0)
    lw, nx = EN.last_word_out(plan, words)
    rep = dict(cfg, applied=False, words=len(words), D_planned=round(D, 3), last_word_out=lw, next_word_out=nx, notes=[])
    if snap is not None: rep["snap"] = snap
    if nx is not None and D > nx - P["guard_s"] and (lw is None or nx - P["guard_s"] > lw + 0.02):
        rep["bleed_trim_s"] = EN.shrink_plan_end(plan, round(nx - P["guard_s"], 3)); D = float(plan["duration"])
        rep["notes"].append("end moved before the next word (guard_s)")
    if cfg.get("style") == "loop":
        lp = EN.loop_pick(D, lw, nx, P, _frame_at(plan)); rep["loop"] = {k: lp.get(k) for k in ("ok", "end", "sim")}
        rep["notes"].append(lp["why"])
        if lp.get("ok") and lp["end"] < D - 1e-3: rep["loop_trim_s"] = EN.shrink_plan_end(plan, lp["end"]); D = float(plan["duration"])
        if not lp.get("ok"): rep["style_used"] = "clean"; rep["audio_fade_s"] = round(float(P["audio_fade_s"]), 3)
    if lw is not None and rep["audio_fade_s"] > 0:
        cap = round(max(0.06, D - lw), 3)
        if rep["audio_fade_s"] > cap: rep["notes"].append(f"audio fade shortened to the tail ({cap} s)"); rep["audio_fade_s"] = cap
    rep["D"] = round(D, 3); rep["tail_out"] = round(D - lw, 3) if lw is not None else None
    return rep


def install_endings(S):
    """spec cuts.ending: wrap the engine's editplan.build_ffmpeg so the final audio chain gets afade (and the video
    chain fade, style fade / video_fade_s > 0) for the plan being rendered (STATE['ending_cur'])."""
    from bulk import endings as EN
    STATE["ending_cfg"] = EN.render_cfg(S)
    if not STATE["ending_cfg"].get("enabled"): return
    import editplan as EPm
    if getattr(EPm.build_ffmpeg, "_ucl_endings", False): return
    _b0 = EPm.build_ffmpeg
    def build_ffmpeg(plan, out, *k, **kw):
        cmd = _b0(plan, out, *k, **kw); er = STATE.get("ending_cur")
        if er is not None and er.get("enabled"):
            D = EPm.plan_duration(plan)
            try:
                cmd, r = EN.add_fades(cmd, D, float(er.get("audio_fade_s") or 0), float(er.get("video_fade_s") or 0))
                er.update(applied=bool(r.get("afade")) or not er.get("audio_fade_s"), filters=r, D_rendered=round(D, 3))
            except Exception as ex: er.update(applied=False, error=f"{type(ex).__name__}: {ex}"[:300])
        return cmd
    build_ffmpeg._ucl_endings = True
    EPm.build_ffmpeg = build_ffmpeg


def write_edl(plan, out, S, eng, renderer):
    """<clip>.edl.json next to the clip (bulk/edl.py): built from the plan as it will be rendered + its framing record."""
    from bulk import edl as E
    from bulk import caption_styles as CS
    e = E.build(plan, os.path.basename(out), _rec_for(plan), S, STATE.get("ending_cur"), renderer, fonts_dir=os.path.join(eng, "fonts"))
    E.write(e, out[:-4] + ".edl.json")
    return e


def install_repo_renderer(eng, S, CS):
    """spec render.engine=repo (owner option B, 2026-12-24): the engine still plans, frames, analyses and verifies; its final
    compile step (editplan.compile_plan) is replaced by the EDL (bulk/edl.py) executed in bulk/render. A clip whose EDL holds
    something the repo renderer cannot draw keeps the engine compile, and the reason is listed (spec_unhonoured)."""
    import importlib
    mods = []
    for name in ("editplan", "ucl.editplan"):
        try: mods.append(importlib.import_module(name))
        except Exception: pass
    for EPm in {id(m): m for m in mods}.values():
        if getattr(EPm.compile_plan, "_ucl_repo", False) or not hasattr(EPm, "compile_plan"): continue
        _c0 = EPm.compile_plan
        def compile_plan(plan, out, *k, _c0=_c0, **kw):
            from bulk import edl as E
            from bulk.render import render as RR, Unsupported
            STATE["repo_calls"] = STATE.get("repo_calls", 0) + 1
            clip = os.path.basename(out); row = {"clip": clip}
            try:
                e = write_edl(plan, out, S, eng, "repo")
                errs = E.validate(e); un = E.unsupported(e); row["unhonoured"] = e.get("unhonoured") or []
                if errs or un: raise Unsupported("; ".join((errs + un)[:6]))
                rep = RR(e, out, emoji_png=CS._engine_emoji_png())
                tr = still_trim(plan, out, e, S)
                if tr and tr.get("applied"):                 # a still run drift could not clear: cut at word gaps, EDL rebuilt, one more render
                    e = write_edl(plan, out, S, eng, "repo"); e.setdefault("render", {})["still_trim"] = tr
                    errs = E.validate(e); un = E.unsupported(e)
                    if errs or un: raise Unsupported("after still trim: " + "; ".join((errs + un)[:6]))
                    rep = RR(e, out, emoji_png=CS._engine_emoji_png()); rep["still_trim"] = tr
                elif tr: e.setdefault("render", {})["still_trim"] = tr; rep["still_trim"] = tr
                E.write(e, out[:-4] + ".edl.json")          # the EDL as drawn (text positions, static_motion spans the renderer added)
                row.update(renderer="repo", secs=rep["secs"], threads=rep["threads"], loudness=rep.get("loudness"), layout=e["layout"]["id"],
                           canvas=[e["canvas"]["w"], e["canvas"]["h"]], picture=rep.get("picture"), static_motion_after=rep.get("static_motion_after"),
                           edge_text=rep.get("edge_text"), window_frame=rep.get("window_frame"), crop_border=rep.get("crop_border"),
                           static_motion_whole=rep.get("static_motion_whole"), static_uncleared=rep.get("static_uncleared"), still_trim=rep.get("still_trim"))
                placement_from_render(clip, e)
                er = STATE.get("ending_cur")
                if er is not None and er.get("enabled"):
                    er.update(applied=bool(rep.get("fades", {}).get("afade")) or not er.get("audio_fade_s"), filters=rep.get("fades"),
                              D_rendered=round(float(e["duration"]), 3), renderer="repo")
                rec = _rec_for(plan)
                if rec is not None and e["layout"]["id"] == "segments":
                    rec["used"] = "repo_layout"; rec["repo_layouts"] = sorted({sg["layout"] for sg in e["layout"]["segments"]})
                STATE.setdefault("repo_renders", []).append(row)
                return {"renderer": "repo (bulk/render)", "secs": rep["secs"], "out": out, "threads": rep["threads"], "edl": os.path.basename(out[:-4]) + ".edl.json"}
            except Exception as ex:
                row.update(renderer="engine", why=f"{type(ex).__name__}: {ex}"[:300]); STATE.setdefault("repo_renders", []).append(row)
                try:
                    if os.path.exists(out[:-4] + ".edl.json"):
                        with open(out[:-4] + ".edl.json") as f: d = json.load(f)
                        d["renderer"] = "engine"; d["repo_fallback"] = row["why"]
                        with open(out[:-4] + ".edl.json", "w") as f: json.dump(d, f, indent=1, default=str)
                except Exception: pass
                return _c0(plan, out, *k, **kw)
        compile_plan._ucl_repo = True
        EPm.compile_plan = compile_plan


def still_trim(plan, out, edl, S):
    """spec render.static_motion.trim_uncleared (repo renderer): whole-frame still runs the drawn clip still holds after
    every drift round -> cut from the PLAN at word gaps (bulk/stilltrim.py; the engine's verify manifest is built from the
    plan after compile, so it measures the cut clip). Latest run first so earlier times stay valid. Numbers only.
    -> {applied, cuts [{a, b, removed_s, ...}], not_cut [{t0, t1, s, why}]} or None (nothing left / switched off)."""
    from bulk import stilltrim as ST
    R = edl.get("render") or {}; smo = R.get("static_motion") or {}
    left = [r for r in R.get("static_uncleared") or [] if r.get("s", 0) >= float(smo.get("min_static_s", 1.0))]
    if not left: return None
    if not smo.get("trim_uncleared", True): return {"applied": False, "not_cut": left, "why": "render.static_motion.trim_uncleared off"}
    words = _local_words(out, plan); wo = ST.words_out(plan, words)
    if not wo: return {"applied": False, "not_cut": left, "why": "no word timings: no clean pause can be proven"}
    D = float(plan.get("duration") or 0); cuts, nc = [], []
    for r in sorted(left, key=lambda x: -x["t0"]):
        c = ST.pick_cut(wo, r, D, float(smo.get("max_trim_s", 4.0)))
        if c is None: nc.append(dict(r, why="no pause pair around it within max_trim_s")); continue
        if any(not (c["b"] <= k["a"] or c["a"] >= k["b"]) for k in cuts): nc.append(dict(r, why="overlaps another cut")); continue
        cuts.append(dict(c, run=[r["t0"], r["t1"]]))
    for c in sorted(cuts, key=lambda x: -x["a"]): c["removed"] = ST.cut_plan(plan, c["a"], c["b"])
    return {"applied": bool(cuts), "cuts": cuts, "not_cut": nc, "duration_after": plan.get("duration")}


def placement_from_render(clip, edl):
    """Text positions the repo renderer resolved (auto-avoid / other formats) -> this clip's spec_applied placement report,
    the one QA text_placement reads: band, mode, and what the text still covers (face_*, focus, page_text; another text
    -> 'extra'), so the check measures what was drawn."""
    res = ((edl.get("text") or {}).get("resolved")) or []
    rep = next((r for r in reversed(STATE["applied"]) if r.get("clip") == clip), None)
    if not rep or not res: return
    pl = rep.setdefault("placement", {})
    for r in res:
        k = {"title": "title", "captions": "captions"}.get(r["kind"])
        d = {"y": r["cy"], "band": r["band"], "mode": f"auto_avoid:{r['mode']}", "level": "auto_avoid" if r["mode"] != "fixed" else "renderer",
             "over": sorted({("extra" if o == "text" else o) for o in r.get("over") or []}), "why": r.get("why"), "moved_px": r.get("moved_px"),
             "requested": r.get("requested"), "busy": r.get("busy")}
        if k: pl[k] = d
        else: pl.setdefault("items_resolved", []).append(dict(d, item=r.get("ref")))


def _rec_for(plan):
    src = os.path.basename(((plan.get("sources") or {}).get("main") or {}).get("path", ""))
    return next((r for r in reversed(STATE["framing"]) if r.get("path") == src), None)


def main(argv):
    a = list(argv); eng = a.pop(0)
    preset = _pop(a, "--preset"); words = _pop(a, "--words"); fo = _pop(a, "--framing-out"); specp = _pop(a, "--spec")
    if specp and not os.path.exists(specp): raise SystemExit(f"--spec {specp}: file missing (resolve it with python -m bulk.spec)")
    S = json.load(open(specp, encoding="utf-8")) if specp else None
    P = legacy_view(S) if S else (json.load(open(preset)) if preset and os.path.exists(preset) else {})
    STATE["render_engine"] = ((S or {}).get("render") or {}).get("engine") or "engine"
    if "--sections" in a: STATE["sections"] = json.load(open(a[a.index("--sections") + 1]))
    if words and os.path.exists(words):
        W = json.load(open(words)); STATE["words"] = W.get("words", []) if isinstance(W, dict) else W
    os.chdir(eng); install(eng, P, S)
    from ucl import produce
    import gfx_ass                                    # universal caption styles + graphics (bulk/caption_styles.py);
    from bulk import caption_styles as CS             # a no-op for seam_highlight plans without title_box/quote_line/number_pop
    fonts_ok = fonts_installed()
    if S: CS.configure(S.get("_registry"), fonts_ok if fonts_ok is not None else set())
    CS.install(gfx_ass)
    try:                                              # register our graphics so the engine's plan validator accepts them
        from ucl import editplan as EP
    except Exception:
        import editplan as EP
    _reg0 = EP.registry
    def registry():
        r = _reg0()
        for gid in CS.GRAPHICS:
            r.setdefault(gid, {"id": gid, "kind": "graphic", "renderer": "ffmpeg_libass", "params": [], "required_params": [],
                               "tested": "partial", "licence": "own code (bulk/caption_styles.py)"})
        return r
    EP.registry = registry
    if S:                                             # campaign spec: one transform per plan (bulk/spec_apply.py)
        from bulk import spec_apply as SA
        install_endings(S)
        if STATE["render_engine"] == "repo": install_repo_renderer(eng, S, CS)
        _r0 = produce.render_one
        def render_one(plan, out, *k, **kw):
            new, rep = SA.apply(plan, S, _rec_for(plan), fonts_ok if fonts_ok is not None else set(), clip=os.path.basename(out))
            plan.clear(); plan.update(new)            # in place: produce keeps (and saves) the same plan object
            rep["clip"] = os.path.basename(out)
            if STATE.get("ending_cfg", {}).get("enabled"):
                try: rep["ending"] = ending_prepare(plan, out, S)
                except Exception as ex: rep["ending"] = {"enabled": True, "applied": False, "error": f"{type(ex).__name__}: {ex}"[:300]}
            STATE["applied"].append(rep); STATE["ending_cur"] = rep.get("ending")
            if STATE["render_engine"] != "repo":      # engine path: the EDL is written for reference only (QA hooks act on repo EDLs)
                try: write_edl(plan, out, S, eng, "engine")
                except Exception as ex: STATE.setdefault("errors", []).append(f"edl (reference) not written: {type(ex).__name__}: {ex}"[:300])
            try: return _r0(plan, out, *k, **kw)
            finally: STATE["ending_cur"] = None
        produce.render_one = render_one
    else:
        off = set(P.get("graphics_off") or [])      # preset: overlays never drawn (e.g. name_tag badge)
        cstyle = (P.get("captions") or {}).get("style") or "seam_highlight"
        if cstyle != "seam_highlight":
            if cstyle in CS.STYLES:
                _r0 = produce.render_one
                def render_one(plan, out, *k, **kw):
                    c = plan.get("captions")
                    if c and c.get("style") == "seam_highlight": c["ucl_style"] = cstyle
                    return _r0(plan, out, *k, **kw)
                produce.render_one = render_one
        # hook title (reference study: white box, whole clip, on the panel line) replaces the engine's 3.8 s headline
        ttl = (P.get("hook") or {}).get("whole_clip", True)
        if ttl:
            _rt = produce.render_one
            def render_one(plan, out, *k, **kw):
                seam = int(((((plan.get("video") or [{}])[0].get("layout") or {}).get("cam") or {}).get("seam")) or 0)
                gs = []
                for g in plan.get("graphics", []):
                    if g.get("id") == "headline" and seam:
                        txt = " ".join((g.get("params") or {}).get("lines") or []).strip()
                        if txt: gs.append({"id": "title_box", "text": txt, "t0": 0, "t1": plan.get("duration") or g.get("t1"), "y": seam + 210,
                                           "why": "hook title for the whole clip (reference style)"}); continue
                    gs.append(g)
                plan["graphics"] = gs
                return _rt(plan, out, *k, **kw)
            produce.render_one = render_one
        if off:
            _r1 = produce.render_one
            def render_one(plan, out, *k, **kw):
                plan["graphics"] = [g for g in plan.get("graphics", []) if g.get("id") not in off]
                return _r1(plan, out, *k, **kw)
            produce.render_one = render_one
    try: produce.main(a)
    finally:
        if fo:
            os.makedirs(fo, exist_ok=True)
            un = sorted({u for r in STATE["applied"] for u in r.get("unhonoured", [])} |
                        {f"captions font {f!r} missing on the runner: engine font used" for f in CS.MISSING_FONTS})
            if STATE["render_engine"] == "repo":
                if not STATE.get("repo_calls"): un.append("render.engine=repo: the engine compile step was never reached, so the engine rendered")
                un += [f"render.engine=repo: {r['clip']} rendered by the engine ({r['why']})" for r in STATE.get("repo_renders", []) if r.get("renderer") != "repo"]
                un += sorted({u for r in STATE.get("repo_renders", []) for u in r.get("unhonoured", [])})
            out = {"preset": preset, "framing": STATE["framing"], "errors": STATE.get("errors", [])}
            if S: out["render_engine"] = {"spec": STATE["render_engine"], "clips": STATE.get("repo_renders", [])}
            if S:
                out.update(spec={"file": specp, "sha256": (S.get("_meta") or {}).get("sha256"), "layers": (S.get("_meta") or {}).get("layers")},
                           spec_unhonoured=un, spec_applied=STATE["applied"], fonts_installed=sorted(fonts_ok) if fonts_ok is not None else None)
            json.dump(out, open(os.path.join(fo, "framing.json"), "w"), indent=1, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
