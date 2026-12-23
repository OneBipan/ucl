"""sports_follow (sports / highlight footage): one full-height 9:16 crop that follows the action: activity points
(ball / player tracks from the caller), else the column of strongest motion between pix and pix_next, else the faces'
centre, else the frame centre. Wider hold and its own pan speed (framing.layouts.sports_follow). Geometry only."""
from ..interface import FramingResult, OUT_H
from .. import follow as FW

NAME = "sports_follow"


def frame(shot, footage_type="unknown", **ctx):
    c = FW.layout_cfg(ctx, NAME); W, H = shot.W, shot.H
    ww, wh = FW.crop_size(W, H)
    pan = float(c.get("pan_px_s", 500)); hold = float(c.get("hold_frac", 0.12)) * ww
    pts, src = [], {"activity": 0, "motion": 0, "faces": 0, "none": 0}
    for s in shot.samples:
        cx, how = FW.activity_cx(s), "activity"
        if cx is None: cx, how = FW.motion_cx(s), "motion"
        if cx is None and s.faces: cx, how = sum(f.cx for f in s.faces) / len(s.faces), "faces"
        if cx is None: how = "none"
        src[how] += 1; pts.append((s.t, cx))
    if not any(cx is not None for _, cx in pts): pts = [(shot.start, W / 2.0)]
    path = FW.follow_path(pts, W, ww, pan, hold, start=shot.start)
    n = max(1, len(shot.samples)); seen = n - src["none"]
    return FramingResult(NAME, footage_type, "sports:follow_action", round(0.5 + 0.35 * seen / n, 2),
                         window={"w": ww, "h": wh, "panel_h": OUT_H, "scale": round(OUT_H / wh, 4), "render": "geometry"},
                         path=path, reasons=[f"{NAME}: crop {ww}x{wh}, action from {src}, {len(path)} key(s)"])
