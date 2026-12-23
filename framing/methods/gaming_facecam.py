"""gaming_facecam (gaming streams): the facecam picture (a live face inside a small picture box, anywhere) cut out into
a panel of cam_frac x 1920 on top (or bottom), gameplay below: a crop at the panel aspect, full source height when it
fits, centred on the action (activity points, else motion between pix / pix_next, else the frame centre) with the cam
box excluded, slow held pans. No cam found: gameplay only (full 9:16 crop following the action).
Geometry only (bulk/layouts.py render=geometry)."""
from ..interface import Box, FramingResult, OUT_W, OUT_H
from ..classify import cam_box
from .. import follow as FW

NAME = "gaming_facecam"


def _median_box(bs):
    m = lambda v: sorted(v)[len(v) // 2]
    return Box(m([b.x1 for b in bs]), m([b.y1 for b in bs]), m([b.x2 for b in bs]), m([b.y2 for b in bs]), "cam")


def frame(shot, footage_type="gameplay", **ctx):
    c = FW.layout_cfg(ctx, NAME); W, H = shot.W, shot.H
    cams = [b for b in (cam_box(s, W, H) for s in shot.samples) if b is not None]
    cam = _median_box(cams) if len(cams) >= max(1, len(shot.samples) // 2) else None
    cam_h = FW.even(float(c.get("cam_frac", 0.3)) * OUT_H) if cam is not None else 0
    panel_h = OUT_H - cam_h
    ww, wh = FW.crop_size(W, H, OUT_W, panel_h)
    pts = []
    for s in shot.samples:
        cx = FW.activity_cx(s, cam)
        if cx is None: cx = FW.motion_cx(s, cam)
        pts.append((s.t, cx))
    if not any(cx is not None for _, cx in pts): pts = [(shot.start, W / 2.0)]
    path = FW.follow_path(pts, W, ww, 250.0, 0.12 * ww, start=shot.start)
    if cam is not None:                                     # cam crop at the cam panel aspect around the cam box centre
        ca = OUT_W / cam_h; cw = min(cam.w, cam.h * ca); ch = cw / ca
        cam = Box(round(cam.cx - cw / 2), round(cam.cy - ch / 2), round(cam.cx + cw / 2), round(cam.cy + ch / 2), "cam")
    n = max(1, len(shot.samples))
    conf = round(0.55 + (0.25 * len(cams) / n if cam is not None else 0.1), 2)
    return FramingResult(NAME, footage_type, "gaming:cam_" + str(c.get("cam_position", "top")) if cam is not None else "gaming:gameplay_only", conf,
                         cam=cam, cam_h=cam_h,
                         window={"w": ww, "h": wh, "panel_h": panel_h, "scale": round(panel_h / wh, 4), "cam_position": c.get("cam_position", "top"),
                                 "render": "geometry"},
                         path=path, reasons=[f"{NAME}: cam in {len(cams)}/{n} samples, cam panel {cam_h} px, gameplay crop {ww}x{wh}, "
                                             f"{len(path)} key(s)"])
