"""facecam_screen: a streamer camera picture over a screen (browser, chart, game UI, ...), anywhere in the frame.
Owner rules (2026-12-19):
 1. the cam is detected per shot (live face inside a picture box), never assumed in a corner; a cam that moves inside a
    shot lowers confidence (the shot should be split upstream);
 2. the cam panel is fixed on top; only the lower screen window moves, by smooth pans (no zoom: constant window size);
 3. what the person watches or talks about stays whole: an embedded video in view is a must-keep target; transcript cue
    words pick between video and text targets;
 4. lower window at NATIVE scale (no enlargement), 1080 px wide, starting at the target's left edge, as little sidebar as
    the target allows.
Input: Shot (samples with ScreenParser regions + live faces, words). Output: FramingResult (layout cam_top_window)."""
from ..interface import Box, FramingResult, Keyframe, OUT_W, OUT_H
from ..classify import cam_box, cam_boxes

WATCH_CUES = {"video", "watch", "watching", "look", "looking", "clip", "see", "this", "that", "footage", "play", "playing",
              "replay", "chart", "graph", "picture", "photo", "image", "post", "tweet", "read", "says"}
VIDEO_CUES = {"video", "watch", "watching", "clip", "footage", "play", "playing", "replay"}
PAN_PX_S = 600          # max pan speed of the lower window
MIN_MOVE = 0.6          # s, shortest eased move
MAX_CAM_FRAC = 0.42
FIT_TOL = 0.05          # a target up to 5 % wider than the window keeps its centre; only page margin (<= 54 px) is trimmed
HOLD_PX = 24            # dead zone: a target within this of the held window does not move it     # cam panel at most this share of the output height


def _median_box(boxes):
    m = lambda v: sorted(v)[len(v) // 2]
    return Box(m([b.x1 for b in boxes]), m([b.y1 for b in boxes]), m([b.x2 for b in boxes]), m([b.y2 for b in boxes]), "cam")


def _overlap(a, b):
    return max(0, min(a.x2, b.x2) - max(a.x1, b.x1)) * max(0, min(a.y2, b.y2) - max(a.y1, b.y1))


def _cues(words, t, span=3.0):
    return {w["w"].lower().strip(".,!?\"'") for w in words if t - span <= w["s"] <= t + span}


def pick_target(sample, cam, words, W, H):
    """-> (target Box or None, must_keep Box list, why). Regions overlapping the cam are not content."""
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
    pics = [r for r in cont if r.label in ("Image", "Video") and r.w >= 300 and r.h >= 0.25 * H]
    cues = _cues(words, sample.t)
    if vids and (cues & VIDEO_CUES or len(vids) == 1):
        v = max(vids, key=lambda r: r.area()); return v, vids, f"embedded video (cue: {sorted(cues & VIDEO_CUES) or 'only video in view'})"
    if pics:
        p = min(pics, key=lambda r: r.w)       # narrowest wide picture = the post column / the embedded picture
        return p, vids, "post column / picture (narrowest wide Image/Video box)"
    texts = [r for r in cont if r.label in ("Text", "Heading")]     # nav entries come back as List Item/Link: not content
    if texts:
        # densest text column: group by left edge (within 80 px), keep the group with most text area
        groups = []
        for r in sorted(texts, key=lambda r: r.x1):
            if groups and r.x1 - groups[-1][0].x1 <= 80: groups[-1].append(r)
            else: groups.append([r])
        groups = [g for g in groups if max(r.x2 for r in g) - min(r.x1 for r in g) >= 250 and len(g) >= 3]
        if not groups: return None, vids, "text boxes too sparse/narrow for a column"
        g = max(groups, key=lambda g: sum(r.area() for r in g))
        return Box(min(r.x1 for r in g), min(r.y1 for r in g), max(r.x2 for r in g), max(r.y2 for r in g), "TextColumn"), vids, "densest text column"
    # chart / full-page shot: no column, no picture box -> the largest non-cam panel of any kind (chart, game, page)
    panels = [r for r in cont if r.w >= 300 and r.h >= 0.3 * H and r.label not in ("List Item", "Link")]
    if panels:
        p = max(panels, key=lambda r: r.area()); return Box(p.x1, p.y1, p.x2, p.y2, "Panel"), vids, "largest panel (chart / full page)"
    return None, vids, "no content region"


def frame(shot, footage_type="facecam_screen", **ctx):
    W, H = shot.W, shot.H; why = []; conf = 1.0
    found = [c for c in (cam_box(s, W, H) for s in shot.samples) if c]
    multi = sum(len(cam_boxes(s, W, H)) >= 2 for s in shot.samples)
    if multi:                               # a guest call / second camera: which one is the creator is a judgement call
        conf -= 0.5; why.append(f"two or more cameras in view in {multi}/{len(shot.samples)} samples: which is the creator? (agent)")
    if found:
        cam = _median_box(found)
        drift = max(max(abs(c.x1 - cam.x1), abs(c.y1 - cam.y1)) for c in found)
        why.append(f"cam {int(cam.x1)},{int(cam.y1)}-{int(cam.x2)},{int(cam.y2)} found in {len(found)}/{len(shot.samples)} samples")
        if drift > 0.05 * W: conf -= 0.3; why.append(f"cam moves {drift:.0f} px inside the shot: split the shot")
        if len(found) < len(shot.samples) / 2: conf -= 0.2
    else:
        faces = [f for s in shot.samples for f in s.faces]
        if not faces:
            return FramingResult("facecam_screen", footage_type, "cam_top_window", 0.2, reasons=["no live face: no cam"])
        f = _median_box(faces); fh = f.h * 3.2; fw = fh * 16 / 9
        cam = Box(max(0, f.cx - fw / 2), max(0, f.cy - fh / 2), min(W, f.cx + fw / 2), min(H, f.cy + fh / 2), "cam_face_crop")
        conf -= 0.45; why.append("no picture box around the face: face-sized 16:9 cam crop")
    cam_full = cam                          # detected picture box: the window must keep clear of all of it
    cam_h = min(round(OUT_W * cam.h / max(cam.w, 1)), round(MAX_CAM_FRAC * OUT_H))
    ww, wh = min(OUT_W, W), min(H, OUT_H - cam_h)
    # no gap: the cam panel takes every row the native-scale window cannot fill
    cam_h = OUT_H - wh
    ar = OUT_W / cam_h                      # cam crop aspect that fills OUT_W x cam_h
    if cam.w / max(cam.h, 1) > ar:          # cam box too wide: trim sides around its centre
        nw = cam.h * ar; cx = cam.cx
        cam = Box(max(0, cx - nw / 2), cam.y1, min(W, cx + nw / 2), cam.y2, cam.label)
    else:                                   # too tall: trim top/bottom around its centre
        nh = cam.w / ar; cy = cam.cy
        cam = Box(cam.x1, max(0, cy - nh / 2), cam.x2, min(H, cy + nh / 2), cam.label)
    why.append(f"cam panel {OUT_W}x{cam_h} fills the rows above the {ww}x{wh} window (no gap)")
    keys, targets, prev = [], [], None
    for s in shot.samples:
        tgt, must, twhy = pick_target(s, cam_full, shot.words, W, H)
        if tgt is None:
            x = prev.x if prev else max(0, min(W - ww, int(cam_full.x2) if cam_full.x2 + ww <= W else int((W - ww) / 2)))
            y = prev.y if prev else 0; conf -= 0.15 / max(1, len(shot.samples)) * 3; why.append(f"t={s.t:.1f}: {twhy}")
        else:
            keep = [tgt] + [v for v in must if v is not tgt]
            x1, x2 = min(b.x1 for b in keep), max(b.x2 for b in keep)
            if x2 - x1 > ww:                       # cannot keep all whole at native scale: keep the target itself
                keep = [tgt]; x1, x2 = tgt.x1, tgt.x2
                if must and any(v is not tgt for v in must): why.append(f"t={s.t:.1f}: not every video fits; kept target")
            over = x2 - x1 - ww
            soft = tgt.label in ("Panel", "Screen")     # a chart / page side: any centred 1080 px of it is fine
            wide = over > (FIT_TOL * ww if not soft else 10 ** 9)
            if wide: conf -= 0.5; why.append(f"t={s.t:.1f}: target {x2 - x1:.0f} px wider than the window (no zoom allowed)")
            if over > 0 and not wide:              # within tolerance (or a soft panel): keep the centre, trim margins evenly
                x = int(max(0, min(W - ww, x1 + over / 2)))
                if over > 2: why.append(f"t={s.t:.1f}: target {over:.0f} px over the window, centred (margin trimmed)")
                x1, x2 = x, x + ww
            else:
                x = int(max(0, min(W - ww, x1)))   # owner rule: start at the target's left edge
                if not wide and x + ww < x2: x = int(max(0, min(W - ww, x2 - ww)))
            y1, y2 = min(b.y1 for b in keep), max(b.y2 for b in keep)
            pad_y = 0 if tgt.label == "Video" else 0.02 * H       # a video's own black bar above it is not shown
            y = int(max(0, min(H - wh, y1 - pad_y))) if y2 - y1 <= wh else int(max(0, min(H - wh, y1)))
            if y2 - y1 > wh: conf -= 0.1; why.append(f"t={s.t:.1f}: target taller than the window, top kept")
            # dead zone: hold when the previous window still keeps everything whole
            if prev and prev.x <= x1 + HOLD_PX and prev.x + ww >= min(x2, x1 + ww) - HOLD_PX and prev.y <= y1 + HOLD_PX and prev.y + wh >= min(y2, y1 + wh) - HOLD_PX:
                x, y = prev.x, prev.y
            targets.append({"t": s.t, "box": [int(tgt.x1), int(tgt.y1), int(tgt.x2), int(tgt.y2)], "label": tgt.label, "why": twhy})
        # the creator's camera is already the top panel: the lower window never shows it again (overrides the target rule)
        if cam_full.x1 < x + ww and cam_full.x2 > x and cam_full.y1 < y + wh and cam_full.y2 > y:
            if cam_full.cx < W / 2 and cam_full.x2 + ww <= W: x = int(cam_full.x2)
            elif cam_full.cx >= W / 2 and cam_full.x1 - ww >= 0: x = int(cam_full.x1 - ww)
            else: conf -= 0.1; why.append(f"t={s.t:.1f}: window cannot avoid the cam picture")
        k = Keyframe(round(s.t, 2), x, y)
        if prev is None:
            keys.append(k)
        elif (k.x, k.y) != (prev.x, prev.y):
            dur = max(MIN_MOVE, max(abs(k.x - prev.x), abs(k.y - prev.y)) / PAN_PX_S)
            ts = max(keys[-1].t, k.t - dur)        # ease from ts to t: arrive when the beat starts
            if ts > keys[-1].t: keys.append(Keyframe(round(ts, 2), prev.x, prev.y))
            if k.t - ts < dur * 0.99: why.append(f"t={k.t:.1f}: pan faster than {PAN_PX_S} px/s (beats too close)"); conf -= 0.05
            keys.append(k)
        prev = k
    if cam and _overlap(Box(keys[0].x, keys[0].y, keys[0].x + ww, keys[0].y + wh), cam_full) > 0.1 * cam_full.area():
        why.append("window shows part of the cam picture again"); conf -= 0.05
    return FramingResult("facecam_screen", footage_type, "cam_top_window", round(max(0.0, min(1.0, conf)), 2), cam=cam,
                         cam_h=cam_h, window={"w": ww, "h": wh}, path=keys, targets=targets, reasons=why)
