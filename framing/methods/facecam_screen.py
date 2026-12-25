"""facecam_screen: a streamer camera picture over a screen (browser, chart, game UI, ...), anywhere in the frame.
Owner rules (2026-12-19):
 1. the cam is detected per shot (live face inside a picture box), never assumed in a corner; a cam that moves inside a
    shot lowers confidence (the shot should be split upstream);
 2. the cam panel is fixed on top; only the lower screen window moves, by smooth pans (no zoom: constant window size);
 3. what the person watches or talks about stays whole: an embedded video in view is a must-keep target; transcript cue
    words pick between video and text targets;
 4. lower window at NATIVE scale (no enlargement), 1080 px wide, starting at the target's left edge, as little sidebar as
    the target allows.
Input: Shot (samples with ScreenParser regions + live faces, words). Output: FramingResult (layout cam_top_window).
Zoom-to-focus (spec framing.zoom.mode = fit_content; owner 2026-12-22 zoom-to-content, 2026-12-23 crop to what he is
focused on): framing/focus.py picks per sample the FOCUS target (a playing video > a picture / media block narrower than
60 % > the post column > a panel; page-wide boxes and anything reaching over the sidebar are never a target; a page box is
cut to its main column). The crop = target + its author line above + margin, at the panel aspect (1080 x (1920 - cam_h)),
zoom = 1080 / crop w in [zoom.min, zoom.max], a video never cut. Consecutive samples with the same target form a SEGMENT
(one constant crop size = median box); a target change is a hard cut at a sentence end / word gap; small moves pan;
segments < framing.focus.min_seg_s merge. The cam panel height is one per clip (cam aspect, <= cam.max_frac).
mode "none" keeps the native-scale rule above. ctx: cfg = spec "framing" section; force_cam_h = the clip's cam panel
height (bridge, shots with different cams); force_window = (w, h, cam_h) only for mode none (legacy)."""
from ..interface import Box, FramingResult, Keyframe, OUT_W, OUT_H
from ..classify import cam_box, cam_boxes
from .. import focus as FO

WATCH_CUES = {"video", "watch", "watching", "look", "looking", "clip", "see", "this", "that", "footage", "play", "playing",
              "replay", "chart", "graph", "picture", "photo", "image", "post", "tweet", "read", "says"}
VIDEO_CUES = {"video", "watch", "watching", "clip", "footage", "play", "playing", "replay"}
PAN_PX_S = 600          # max pan speed of the lower window
MIN_MOVE = 0.6          # s, shortest eased move
MAX_CAM_FRAC = 0.42
CENTRE_KINDS = ("Video", "Media", "Image", "Column", "TextColumn")   # page content centred on its column (framing.center_content)
FIT_TOL = 0.05          # a target up to 5 % wider than the window keeps its centre; only page margin (<= 54 px) is trimmed
HOLD_PX = 24            # dead zone: a target within this of the held window does not move it     # cam panel at most this share of the output height


def _median_box(boxes):
    m = lambda v: sorted(v)[len(v) // 2]
    return Box(m([b.x1 for b in boxes]), m([b.y1 for b in boxes]), m([b.x2 for b in boxes]), m([b.y2 for b in boxes]), "cam")


def _overlap(a, b):
    return max(0, min(a.x2, b.x2) - max(a.x1, b.x1)) * max(0, min(a.y2, b.y2) - max(a.y1, b.y1))


def _cues(words, t, span=3.0):
    return {w["w"].lower().strip(".,!?\"'") for w in words if t - span <= w["s"] <= t + span}


def header_box(sample, tgt, cam, max_px):
    """The post's author line just above the target: small Avatar / Text / Heading / Link boxes whose bottom sits within
    max_px above the target top and that overlap its column. -> union Box or None."""
    hs = [r for r in sample.regions if r.label in ("Avatar", "Text", "Heading", "Link") and r.h <= 140
          and tgt.y1 - max_px <= r.y2 <= tgt.y1 + 8 and r.x2 > tgt.x1 - 80 and r.x1 < tgt.x2 and not (cam and _overlap(r, cam) > 0)]
    if not hs: return None
    return Box(max(min(r.x1 for r in hs), tgt.x1 - 80), min(r.y1 for r in hs), min(max(r.x2 for r in hs), tgt.x2), tgt.y1, "Header")


PRIORITY = ("Video", "Image", "TextColumn", "Panel")


def pick_target(sample, cam, words, W, H, priority=PRIORITY):
    """-> (target Box or None, must_keep Box list, why). Regions overlapping the cam are not content. priority = order in
    which the content kinds are tried (spec framing.content_priority)."""
    # the cam picture itself (or a box inside it) is not content; a big page box that merely covers the cam still is
    cont = [r for r in sample.regions if not (cam and _overlap(r, cam) > 0.6 * r.area())]
    if cam:   # a page box that also covers the cam is trimmed to the side away from the cam (the window never shows the cam)
        trimmed = []
        for r in cont:
            if _overlap(r, cam) > 0:
                if cam.cx < r.cx and cam.x2 < r.x2 - 120: r = Box(cam.x2, r.y1, r.x2, r.y2, r.label, r.conf)
                elif cam.cx >= r.cx and cam.x1 > r.x1 + 120: r = Box(r.x1, r.y1, cam.x1, r.y2, r.label, r.conf)
            trimmed.append(r)
        cont = trimmed
    vids = [r for r in cont if r.label == "Video" and r.w >= 120]
    cues = _cues(words, sample.t)

    def video():
        if vids and (cues & VIDEO_CUES or len(vids) == 1):
            v = max(vids, key=lambda r: r.area()); return v, f"embedded video (cue: {sorted(cues & VIDEO_CUES) or 'only video in view'})"

    def image():
        pics = [r for r in cont if r.label in ("Image", "Video") and r.w >= 300 and r.h >= 0.25 * H]
        if pics:      # narrowest wide picture = the post column / the embedded picture
            return min(pics, key=lambda r: r.w), "post column / picture (narrowest wide Image/Video box)"

    def text_column():
        texts = [r for r in cont if r.label in ("Text", "Heading")]     # nav entries come back as List Item/Link: not content
        if not texts: return None
        # densest text column: group by left edge (within 80 px), keep the group with most text area
        groups = []
        for r in sorted(texts, key=lambda r: r.x1):
            if groups and r.x1 - groups[-1][0].x1 <= 80: groups[-1].append(r)
            else: groups.append([r])
        groups = [g for g in groups if max(r.x2 for r in g) - min(r.x1 for r in g) >= 250 and len(g) >= 3]
        if not groups: return "STOP", "text boxes too sparse/narrow for a column"     # old rule: no panel fallback here
        g = max(groups, key=lambda g: sum(r.area() for r in g))
        return Box(min(r.x1 for r in g), min(r.y1 for r in g), max(r.x2 for r in g), max(r.y2 for r in g), "TextColumn"), "densest text column"

    def panel():
        # chart / full-page shot: no column, no picture box -> the largest non-cam panel of any kind (chart, game, page)
        panels = [r for r in cont if r.w >= 300 and r.h >= 0.3 * H and r.label not in ("List Item", "Link")]
        if panels:
            p = max(panels, key=lambda r: r.area()); return Box(p.x1, p.y1, p.x2, p.y2, "Panel"), "largest panel (chart / full page)"

    fns = {"Video": video, "Image": image, "TextColumn": text_column, "Panel": panel}
    for k in list(priority) + [k for k in PRIORITY if k not in priority]:
        r = fns[k]()
        if r: return (None if r[0] == "STOP" else r[0]), vids, r[1]
    return None, vids, "no content region"


def _even(v): return int(v) // 2 * 2


def _keep_box(s, tgt, must, cam, ww_limit, cfg, H):
    """What the window must hold at this sample: target (+ videos that fit) (+ author header). -> (Box, header Box or None)."""
    keep = [tgt] + [v for v in must if v is not tgt]
    if max(b.x2 for b in keep) - min(b.x1 for b in keep) > ww_limit: keep = [tgt]
    x1, y1, x2, y2 = min(b.x1 for b in keep), min(b.y1 for b in keep), max(b.x2 for b in keep), max(b.y2 for b in keep)
    hdr = None
    if cfg.get("include_header", False) and tgt.label in ("Image", "Video", "TextColumn"):
        hdr = header_box(s, tgt, cam, cfg.get("header_max_px", 220))
        if hdr is None and cfg.get("header_pad_px", 0):
            hdr = Box(tgt.x1, max(0, tgt.y1 - cfg["header_pad_px"]), tgt.x2, tgt.y1, "HeaderAssumed")
        if hdr is not None: x1, y1 = min(x1, hdr.x1), min(y1, hdr.y1)
    return Box(x1, y1, x2, y2, tgt.label), hdr


def _cam_fit(cam, cam_h, W, H):
    """Cam crop at the aspect that fills OUT_W x cam_h, trimmed around the cam box centre."""
    ar = OUT_W / cam_h
    if cam.w / max(cam.h, 1) > ar:          # cam box too wide: trim sides around its centre
        nw = cam.h * ar; cx = cam.cx
        return Box(max(0, cx - nw / 2), cam.y1, min(W, cx + nw / 2), cam.y2, cam.label)
    nh = cam.w / ar; cy = cam.cy            # too tall: trim top/bottom around its centre
    return Box(cam.x1, max(0, cy - nh / 2), cam.x2, min(H, cy + nh / 2), cam.label)


def _focus_frame(shot, cam, cam_full, cfg, ctx, why, conf, max_cam_frac, prio):
    """Zoom-to-focus framing of one shot (framing/focus.py). -> FramingResult, or None when no sample has a target."""
    W, H = shot.W, shot.H
    zoom = cfg.get("zoom") or {}; fol = cfg.get("follow") or {}
    fc = dict(cfg.get("focus") or {})
    zmax, zmin = float(zoom.get("max", 2.0)), float(zoom.get("min", 1.0))
    pan_px_s = fol.get("pan_px_s", PAN_PX_S); hold_px = fol.get("hold_px", HOLD_PX)
    cam_h0 = _even(min(OUT_W * cam_full.h / max(cam_full.w, 1), max_cam_frac * OUT_H))
    cam_hmax = max(_even(max_cam_frac * OUT_H), OUT_H - _even(H))        # native 1:1 needs 1080 window rows -> cam 840
    items, skipped, prevf = [], [], None
    centre_on = bool(cfg.get("center_content", FO.CENTER_DEFAULTS["center_content"]))
    for s in shot.samples:
        lay, mot = {}, {}
        if getattr(s, "pix", None) is not None:
            try: lay, mot = FO.pixel_layout(s.regions, cam_full, s.pix, getattr(s, "pix_next", None), W, H, fc)
            except Exception as ex: why.append(f"t={s.t:.1f}: pixel layout failed ({type(ex).__name__}: {ex})")
        f = FO.select(s.regions, cam_full, W, H, fc, lay, mot, getattr(s, "activity", None) or None, prio, prevf)
        if f is None: skipped.append(s.t); continue
        prevf = f["box"]
        ptop = None
        if getattr(s, "pix", None) is not None and f["kind"] in ("Video", "Media", "Image"):
            try: ptop = FO.header_top(s.pix, f["column"] or f["box"], f["box"].y1, FO.P(fc, "header_search_px") * H / 1080.0)
            except Exception: ptop = None
        hdr, hhow = FO.header_for(f, s.regions, cam_full, H, fc, ptop)
        content = FO.union([f["box"], hdr], f["kind"]) if hdr is not None else f["box"]
        col = f.get("column")
        if f["kind"] in ("Video", "Media", "Image") and col is not None and col.w <= 1.6 * f["box"].w:
            content = Box(min(content.x1, col.x1), content.y1, max(content.x2, col.x2), content.y2, content.label)  # post text width
        ext = None
        if centre_on and getattr(s, "pix", None) is not None and f["kind"] in CENTRE_KINDS:
            try:
                fb = f["box"]
                if f["kind"] in ("Column", "TextColumn"):            # a column target: seed the scan at its middle
                    seed = Box(fb.cx - 0.15 * fb.w, fb.y1, fb.cx + 0.15 * fb.w, fb.y2, fb.label)
                    area = fb
                else:
                    seed = fb
                    area = col if col is not None else Box(fb.x1, max(0, fb.y1 - 300), fb.x2, min(H, fb.y2 + 300), "area")
                ext = FO.content_extent(s.pix, area, seed, cam_full, W, H, f.get("sidebar_x"), rgb=getattr(s, "pix_rgb", None))
                if ext is not None and f["kind"] in ("Column", "TextColumn"):     # the column target = its content
                    nx1, nx2 = max(fb.x1, ext["x1"]), min(fb.x2, ext["x2"])
                    if nx2 - nx1 >= 0.3 * fb.w:
                        f = dict(f, box=Box(nx1, fb.y1, nx2, fb.y2, fb.label)); content = Box(nx1, content.y1, nx2, content.y2, content.label)
            except Exception as ex:
                why.append(f"t={s.t:.1f}: content extent failed ({type(ex).__name__}: {ex})"); ext = None
        items.append({"t": s.t, "focus": f["box"], "content": content, "header": hdr, "header_how": hhow, "sel": f, "ext": ext})
    if not items: return None
    if skipped: why.append(f"no focus target at t={', '.join(f'{t:.1f}' for t in skipped)} (held the neighbouring segment)")
    segs = FO.build_segments(items, shot.start, shot.end, shot.words, fc)
    if fol.get("mode") == "none":                   # follow off: one segment, the first window held
        segs = [{"items": items, "t0": shot.start, "t1": shot.end, "cut": None}]
    margin = FO.P(fc, "margin_frac")
    cpct, cmin = float(cfg.get("margin_pct", FO.CENTER_DEFAULTS["margin_pct"])), float(cfg.get("min_margin_px", FO.CENTER_DEFAULTS["min_margin_px"]))
    for sg in segs:                                  # one centring basis per segment (constant side fill, no horizontal drift)
        sg["ext"] = FO.median_extent([it.get("ext") for it in sg["items"]]) if centre_on else None
    fitw = float(zoom.get("min_fit", 1.0))           # spec framing.zoom.min_fit (render_bridge passes 1.0 unless render.engine=repo)
    CK = lambda sg: {"centre": sg.get("ext"), "margin_pct": cpct, "min_margin_px": cmin, **({"fit_wide": fitw} if fitw < 1.0 else {})}
    # cam panel height: the cam's own aspect, grown (up to cam_hmax) when a segment's crop needs fewer window rows to stay
    # as wide as it wants (wide panel / page at native scale); one value per clip (bridge passes force_cam_h)
    need = cam_h0
    for sg in segs:
        its = sg["items"]; kinds = [it["sel"]["kind"] for it in its]; kind = max(set(kinds), key=kinds.count)
        c = FO.crop_for(FO.median_box([it["focus"] for it in its], kind), FO.median_box([it["content"] for it in its], kind),
                        cam_full, W, H, OUT_W / (OUT_H - cam_h0), zmax, zmin, margin,
                        wall_x=next((it["sel"]["sidebar_x"] for it in its if it["sel"]["sidebar_x"] is not None), None), **CK(sg))
        if c.get("want_w"): need = max(need, _even(OUT_H - OUT_W * c["region_h"] / c["want_w"]) + 2)
    cam_need = min(cam_hmax, need)
    cam_h = ctx.get("force_cam_h") or cam_need
    panel_h = OUT_H - cam_h; aspect = OUT_W / panel_h
    out_segs, keys, targets = [], [], []
    for k, sg in enumerate(segs):
        its = sg["items"]
        kinds = [it["sel"]["kind"] for it in its]; kind = max(set(kinds), key=kinds.count)
        mf = FO.median_box([it["focus"] for it in its], kind); mc = FO.median_box([it["content"] for it in its], kind)
        sbx = next((it["sel"]["sidebar_x"] for it in its if it["sel"]["sidebar_x"] is not None), None)
        c0 = FO.crop_for(mf, mc, cam_full, W, H, aspect, zmax, zmin, margin, wall_x=sbx, **CK(sg))
        # one crop size per segment that holds EVERY sample's target whole (not the median box: run 51326272201 c6 sized
        # the crop to a median 399 px box while samples showed the 545 px player): the widest per-sample crop wins;
        # any sample that needs fit-inside makes the segment fit-inside (crop = the union of those samples' crops' sizes)
        per = [FO.crop_for(it["focus"], it["content"], cam_full, W, H, aspect, zmax, zmin, margin, wall_x=sbx, **CK(sg)) for it in its]
        fit_need = [c for c in [c0] + per if c.get("fit")]
        if fit_need:
            size = (max(c["w"] for c in fit_need), max(c["h"] for c in fit_need)); fitf = True
        else:
            cb = max([c0] + per, key=lambda c: c["w"]); size = (cb["w"], cb["h"]); fitf = None
        path = []; prev = None; fits_all = True; fit_d = None; fill_d = None; cen_d = None
        for it in its:
            c = FO.crop_for(it["focus"], it["content"], cam_full, W, H, aspect, zmax, zmin, margin, size=size, wall_x=sbx, fit=fitf, **CK(sg))
            fit_d = c.get("fit") or fit_d
            if c.get("side_fill") is not None or c.get("centre"): fill_d = c.get("side_fill"); cen_d = c.get("centre")
            x, y = c["x"], c["y"]
            tall_ok = it["focus"].label in ("Column", "TextColumn", "Panel")      # a column: its width counts, its top is shown
            inside = lambda b, px, py: b.x1 >= px - 1 and b.x2 <= px + size[0] + 1 and (tall_ok or (b.y1 >= py - 1 and b.y2 <= py + size[1] + 1))
            if prev is not None and fol.get("mode") == "none": x, y = prev[1], prev[2]
            elif prev is not None and abs(x - prev[1]) <= hold_px and abs(y - prev[2]) <= hold_px and inside(it["focus"], prev[1], prev[2]):
                x, y = prev[1], prev[2]                    # dead zone: the held window still keeps the target whole
            fits = inside(it["focus"], x, y)
            fits_all = fits_all and fits
            if prev is None: path.append((round(sg["t0"], 3), x, y))
            elif (x, y) != (prev[1], prev[2]):
                dur = max(MIN_MOVE, max(abs(x - prev[1]), abs(y - prev[2])) / pan_px_s)
                ts = max(path[-1][0], it["t"] - dur)
                if ts > path[-1][0]: path.append((round(ts, 3), prev[1], prev[2]))
                if it["t"] - ts < dur * 0.99: why.append(f"t={it['t']:.1f}: pan faster than {pan_px_s} px/s (samples too close)")
                path.append((round(it["t"], 3), x, y))
            prev = path[-1]
            tg = {"t": it["t"], "box": [int(v) for v in (it["focus"].x1, it["focus"].y1, it["focus"].x2, it["focus"].y2)], "label": it["sel"]["kind"],
                  "kind": "focus", "why": it["sel"]["why"], "crop": [int(x), int(y), int(size[0]), int(size[1])], "seg": len(out_segs) + 0,
                  "fits": bool(fits)}
            if c.get("fit"): tg["fit"] = c["fit"]
            if it["header"] is not None:
                h = it["header"]; tg["header"] = [int(h.x1), int(h.y1), int(h.x2), int(h.y2)]; tg["header_kind"] = h.label
            targets.append(tg)
        side_in = bool(sbx is not None and mf.x2 <= sbx and any(p[1] + size[0] > sbx + 8 for p in path))
        video = kind == "Video"
        rec = {"t0": round(sg["t0"], 3), "t1": round(sg["t1"], 3), "w": size[0], "h": size[1],
               "scale": fit_d["s"] if fit_d else round(OUT_W / size[0], 4), "fit": fit_d,
               "kind": kind, "focus": [int(mf.x1), int(mf.y1), int(mf.x2), int(mf.y2)], "content": [int(mc.x1), int(mc.y1), int(mc.x2), int(mc.y2)],
               "header_kind": next((it["header"].label for it in its if it["header"] is not None), None), "samples": [it["t"] for it in its],
               "cut": sg.get("cut"), "merged": sg.get("merged", 0), "sidebar_x": sbx, "sidebar_in_window": side_in,
               "target_whole": bool(fits_all), "video_cut": bool(video and not fits_all), "path": [list(p) for p in path],
               "why": its[0]["sel"]["why"], "side_fill": None if fit_d else fill_d, "centre": None if fit_d else cen_d}
        if rec["scale"] > zmax + 1e-3: why.append(f"segment {k}: scale {rec['scale']} over max {zmax}")
        if video and not fits_all: conf -= 0.2; why.append(f"segment {k}: playing video cut at an edge (aspect / free area)")
        if side_in: why.append(f"segment {k}: sidebar inside the window though the target ends before it")
        if cen_d and not fit_d:
            why.append(f"segment {k}: centred on the content column {cen_d['content']} (margins {cen_d['margin_l']}/{cen_d['margin_r']} px src,"
                       f" source {cen_d['src']}, walls {cen_d['walls']}" + (f", page-colour fill l{fill_d['l']} r{fill_d['r']}" if fill_d else "") + ")")
        elif centre_on and not fit_d and kind in CENTRE_KINDS: why.append(f"segment {k}: not centred (no page column found in pixels)")
        if fit_d: why.append(f"segment {k}: {kind} cannot fit at the panel aspect: shown whole (fit inside x{fit_d['s']}, blurred fill)")
        why.append(f"segment {k} {rec['t0']:.1f}-{rec['t1']:.1f} s: {kind} {rec['focus']} -> crop {size[0]}x{size[1]} scale {rec['scale']}"
                   + (f" (cut: {rec['cut']})" if rec["cut"] else "") + (f" [{rec['merged']} short merged]" if rec["merged"] else ""))
        out_segs.append(rec)
        for p in path:
            if keys and p[0] <= keys[-1].t: continue
            if keys and k > 0 and p is path[0]: keys.append(Keyframe(round(max(keys[-1].t, p[0] - 0.001), 3), keys[-1].x, keys[-1].y))
            keys.append(Keyframe(p[0], p[1], p[2]))
    camfit = _cam_fit(cam, cam_h, W, H)
    why.append(f"cam panel {OUT_W}x{cam_h}; window panel {OUT_W}x{panel_h}; {len(out_segs)} segment(s), scales "
               + ", ".join(str(sg["scale"]) for sg in out_segs))
    s0 = out_segs[0]
    return FramingResult("facecam_screen", shot.hints.get("footage_type", "facecam_screen"), "cam_top_window", round(max(0.0, min(1.0, conf)), 2),
                         cam=camfit, cam_h=cam_h, window={"w": s0["w"], "h": s0["h"], "panel_h": panel_h, "scale": s0["scale"], "zoom": "focus", "cam_h_need": cam_need,
                                                         "segments": out_segs}, path=keys, targets=targets, reasons=why)


def frame(shot, footage_type="facecam_screen", **ctx):
    W, H = shot.W, shot.H; why = []; conf = 1.0
    cfg = ctx.get("cfg") or {}
    zoom = cfg.get("zoom") or {}; zmode = zoom.get("mode", "none")
    fol = cfg.get("follow") or {}
    pan_px_s = fol.get("pan_px_s", PAN_PX_S); hold_px = fol.get("hold_px", HOLD_PX)
    max_cam_frac = (cfg.get("cam") or {}).get("max_frac", MAX_CAM_FRAC)
    prio = tuple(cfg.get("content_priority") or PRIORITY)
    found = [c for c in (cam_box(s, W, H) for s in shot.samples) if c]
    multi = sum(len(cam_boxes(s, W, H)) >= 2 for s in shot.samples)
    if multi:                               # a guest call / second camera: which one is the creator is a judgement call
        conf -= 0.5; why.append(f"two or more cameras in view in {multi}/{len(shot.samples)} samples: which is the creator? (agent)")
    if found:
        cam = _median_box(found)
        drift = max(max(abs(c.x1 - cam.x1), abs(c.y1 - cam.y1)) for c in found)
        why.append(f"cam {int(cam.x1)},{int(cam.y1)}-{int(cam.x2)},{int(cam.y2)} found in {len(found)}/{len(shot.samples)} samples")
        if drift > 0.05 * W: conf -= 0.3; why.append(f"cam moves {drift:.0f} px inside the shot: split the shot")
        pix = [s.pix for s in shot.samples if getattr(s, "pix", None) is not None]
        if pix:                             # pixel-exact edges: no page rows / border lines inside the cam panel, no cam in the window
            try:
                rc = FO.refine_cam(pix[:8], cam)
                if (rc.x1, rc.y1, rc.x2, rc.y2) != (cam.x1, cam.y1, cam.x2, cam.y2):
                    why.append(f"cam edges from pixels {int(rc.x1)},{int(rc.y1)}-{int(rc.x2)},{int(rc.y2)} (box {int(cam.x1)},{int(cam.y1)}-{int(cam.x2)},{int(cam.y2)})")
                cam = rc
            except Exception as ex: why.append(f"cam edge refine failed ({type(ex).__name__}: {ex})")
        if len(found) < len(shot.samples) / 2: conf -= 0.2
    else:
        faces = [f for s in shot.samples for f in s.faces]
        if not faces:
            return FramingResult("facecam_screen", footage_type, "cam_top_window", 0.2, reasons=["no live face: no cam"])
        f = _median_box(faces); fh = f.h * 3.2; fw = fh * 16 / 9
        cam = Box(max(0, f.cx - fw / 2), max(0, f.cy - fh / 2), min(W, f.cx + fw / 2), min(H, f.cy + fh / 2), "cam_face_crop")
        conf -= 0.45; why.append("no picture box around the face: face-sized 16:9 cam crop")
    cam_full = cam                          # detected picture box: the window must keep clear of all of it
    cam_h = min(round(OUT_W * cam.h / max(cam.w, 1)), round(max_cam_frac * OUT_H))
    picks = [pick_target(s, cam_full, shot.words, W, H, prio) for s in shot.samples]
    scale = 1.0
    if ctx.get("force_window"):             # one geometry per clip (bridge): every shot uses the same window size
        ww, wh, cam_h = ctx["force_window"]; panel_h = OUT_H - cam_h; scale = OUT_W / ww
        why.append(f"window {ww}x{wh} shared with the clip's other shots (scale {scale:.3f})")
    elif zmode == "fit_content":
        r = _focus_frame(shot, cam, cam_full, cfg, ctx, why, conf, max_cam_frac, prio)
        if r is not None: return r
        zmode = "none"; why.append("zoom fit_content: no focus target in this shot -> native scale")
    if not ctx.get("force_window") and zmode != "fit_content":
        ww, wh = min(OUT_W, W), min(H, OUT_H - cam_h)
        # no gap: the cam panel takes every row the native-scale window cannot fill
        cam_h = OUT_H - wh; panel_h = wh; scale = 1.0
    cam = _cam_fit(cam, cam_h, W, H)
    why.append(f"cam panel {OUT_W}x{cam_h} fills the rows above the {ww}x{wh} window (no gap)")
    zoomed = scale > 1.0001; tall_noted = False
    keys, targets, prev = [], [], None
    for s, (tgt, must, twhy) in zip(shot.samples, picks):
        if tgt is None:
            x = prev.x if prev else max(0, min(W - ww, int(cam_full.x2) if cam_full.x2 + ww <= W else int((W - ww) / 2)))
            y = prev.y if prev else 0; conf -= 0.15 / max(1, len(shot.samples)) * 3; why.append(f"t={s.t:.1f}: {twhy}")
        else:
            kb, hdr = _keep_box(s, tgt, must, cam_full, ww, cfg, H)
            keep = [tgt] + [v for v in must if v is not tgt]
            x1, x2 = min(b.x1 for b in keep), max(b.x2 for b in keep)
            if x2 - x1 > ww:                       # cannot keep all whole at native scale: keep the target itself
                keep = [tgt]; x1, x2 = tgt.x1, tgt.x2
                if must and any(v is not tgt for v in must): why.append(f"t={s.t:.1f}: not every video fits; kept target")
            if hdr is not None: keep = keep + [hdr]
            if zoomed: x1, x2 = kb.x1, kb.x2
            over = x2 - x1 - ww
            soft = tgt.label in ("Panel", "Screen")     # a chart / page side: any centred 1080 px of it is fine
            wide = over > (FIT_TOL * ww if not soft else 10 ** 9)
            if wide: conf -= 0.5; why.append(f"t={s.t:.1f}: target {x2 - x1:.0f} px wider than the window (no zoom allowed)")
            if over > 0 and not wide:              # within tolerance (or a soft panel): keep the centre, trim margins evenly
                x = int(max(0, min(W - ww, x1 + over / 2)))
                if over > 2: why.append(f"t={s.t:.1f}: target {over:.0f} px over the window, centred (margin trimmed)")
                x1, x2 = x, x + ww
            elif zoomed:                           # zoom: content (+ header) centred, the margin split evenly
                x = int(max(0, min(W - ww, x1 - (ww - (x2 - x1)) / 2)))
            else:
                x = int(max(0, min(W - ww, x1)))   # owner rule: start at the target's left edge
                if not wide and x + ww < x2: x = int(max(0, min(W - ww, x2 - ww)))
            y1, y2 = min(b.y1 for b in keep), max(b.y2 for b in keep)
            pad_y = 0 if (tgt.label == "Video" or hdr is not None) else 0.02 * H   # a video's own black bar / header already in
            if zoomed and hdr is not None: pad_y = (zoom.get("margin_px", 16))
            y = int(max(0, min(H - wh, y1 - pad_y))) if (y2 - y1 <= wh or zoomed) else int(max(0, min(H - wh, y1)))
            if y2 - y1 > wh and not zoomed: conf -= 0.1; why.append(f"t={s.t:.1f}: target taller than the window, top kept")
            elif y2 - y1 > wh and not tall_noted:   # zoomed on a page column: taller than the window by design, top shown
                tall_noted = True; why.append(f"t={s.t:.1f}: zoomed column taller than the window: header + top of the post shown")
            # dead zone: hold when the previous window still keeps everything whole
            if prev and prev.x <= x1 + hold_px and prev.x + ww >= min(x2, x1 + ww) - hold_px and prev.y <= y1 + hold_px and prev.y + wh >= min(y2, y1 + wh) - hold_px:
                x, y = prev.x, prev.y
            tg = {"t": s.t, "box": [int(tgt.x1), int(tgt.y1), int(tgt.x2), int(tgt.y2)], "label": tgt.label, "why": twhy}
            if hdr is not None: tg["header"] = [int(hdr.x1), int(hdr.y1), int(hdr.x2), int(hdr.y2)]; tg["header_kind"] = hdr.label
            targets.append(tg)
        # the creator's camera is already the top panel: the lower window never shows it again (overrides the target rule)
        if cam_full.x1 < x + ww and cam_full.x2 > x and cam_full.y1 < y + wh and cam_full.y2 > y:
            if cam_full.cx < W / 2 and cam_full.x2 + ww <= W: x = int(cam_full.x2)
            elif cam_full.cx >= W / 2 and cam_full.x1 - ww >= 0: x = int(cam_full.x1 - ww)
            else: conf -= 0.1; why.append(f"t={s.t:.1f}: window cannot avoid the cam picture")
        k = Keyframe(round(s.t, 2), x, y)
        if prev is not None and fol.get("mode") == "none": k = Keyframe(k.t, prev.x, prev.y)   # follow off: hold the first window
        if prev is None:
            keys.append(k)
        elif (k.x, k.y) != (prev.x, prev.y):
            dur = max(MIN_MOVE, max(abs(k.x - prev.x), abs(k.y - prev.y)) / pan_px_s)
            ts = max(keys[-1].t, k.t - dur)        # ease from ts to t: arrive when the beat starts
            if ts > keys[-1].t: keys.append(Keyframe(round(ts, 2), prev.x, prev.y))
            if k.t - ts < dur * 0.99: why.append(f"t={k.t:.1f}: pan faster than {pan_px_s} px/s (beats too close)"); conf -= 0.05
            keys.append(k)
        prev = k
    if cam and _overlap(Box(keys[0].x, keys[0].y, keys[0].x + ww, keys[0].y + wh), cam_full) > 0.1 * cam_full.area():
        why.append("window shows part of the cam picture again"); conf -= 0.05
    return FramingResult("facecam_screen", footage_type, "cam_top_window", round(max(0.0, min(1.0, conf)), 2), cam=cam,
                         cam_h=cam_h, window={"w": ww, "h": wh, "panel_h": OUT_H - cam_h, "scale": round(OUT_W / ww, 4),
                                              "zoom": "fit_content" if zoomed else "none"}, path=keys, targets=targets, reasons=why)
