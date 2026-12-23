"""full_frame (IRL, landscape talking head): one 9:16 crop of the landscape frame, full height, that follows the main
live face (continuity: the face nearest the last one among the big faces), held while the face stays near the centre,
pans at most framing.layouts.full_frame.pan_px_s. No face: activity points, else the last position (centre at start).
Geometry only (bulk/layouts.py render=geometry): framing.json carries it; render_bridge does not draw it yet."""
from ..interface import Box, FramingResult, OUT_H
from .. import follow as FW

NAME = "full_frame"


def frame(shot, footage_type="irl", **ctx):
    c = FW.layout_cfg(ctx, NAME); W, H = shot.W, shot.H
    ww, wh = FW.crop_size(W, H)
    pan = float(c.get("pan_px_s", 350)); hold = float(c.get("hold_frac", 0.08)) * ww
    pts, targets, prev, nface = [], [], None, 0
    for s in shot.samples:
        f = FW.main_face(s, prev)
        if f is not None:
            prev = f.cx; nface += 1; pts.append((s.t, f.cx))
            targets.append({"t": s.t, "box": [round(f.x1), round(f.y1), round(f.x2), round(f.y2)], "why": "main live face"})
        else:
            ax = FW.activity_cx(s); pts.append((s.t, ax))
            if ax is not None: targets.append({"t": s.t, "box": [round(ax), 0, round(ax), H], "why": "activity (no face)"})
    if not any(cx is not None for _, cx in pts): pts = [(shot.start, W / 2.0)]
    path = FW.follow_path(pts, W, ww, pan, hold, start=shot.start)
    n = max(1, len(shot.samples)); share = nface / n
    conf = round(min(0.9, 0.5 + 0.4 * share), 2)
    why = [f"{NAME}: crop {ww}x{wh} of {W}x{H} (scale {OUT_H / wh:.3f}), face in {nface}/{n} samples, {len(path)} key(s), "
           f"pan <= {pan:.0f} px/s, hold {hold:.0f} px"]
    return FramingResult(NAME, footage_type, "full_frame:face_follow", conf,
                         window={"w": ww, "h": wh, "panel_h": OUT_H, "scale": round(OUT_H / wh, 4), "render": "geometry"},
                         path=path, targets=targets, reasons=why)
