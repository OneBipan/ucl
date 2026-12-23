"""passthrough (vertical-native sources, phone talking heads): the whole frame scaled to 1080 wide. Taller than
1920 after scaling: centre crop (fit=crop) ; shorter: padded top and bottom (fit=blur_pad blurred copy of the frame,
black_pad black). A landscape source routed here is letterboxed with the same rule (lower confidence).
Geometry only (bulk/layouts.py render=geometry)."""
from ..interface import FramingResult, Keyframe, OUT_W, OUT_H
from .. import follow as FW

NAME = "passthrough"


def frame(shot, footage_type="vertical", **ctx):
    c = FW.layout_cfg(ctx, NAME); W, H = shot.W, shot.H; fit = c.get("fit", "blur_pad")
    scale = OUT_W / W; out_h = H * scale
    if out_h > OUT_H + 1:
        wh = FW.even(OUT_H / scale); y = FW.even((H - wh) / 2)
        win = {"w": W, "h": wh, "panel_h": OUT_H, "scale": round(scale, 4), "fit": "crop", "render": "geometry"}
        path = [Keyframe(shot.start, 0, y)]; why = f"{NAME}: {W}x{H} -> 1080 wide, centre crop {wh} rows"
    else:
        pad = FW.even((OUT_H - out_h) / 2)
        win = {"w": W, "h": H, "panel_h": FW.even(out_h), "scale": round(scale, 4), "fit": fit if fit != "crop" else "blur_pad", "pad_px": pad,
               "render": "geometry"}
        path = [Keyframe(shot.start, 0, 0)]; why = f"{NAME}: {W}x{H} -> 1080x{FW.even(out_h)}, {win['fit']} {pad} px top and bottom"
    conf = 0.9 if H > 1.2 * W else 0.6
    return FramingResult(NAME, footage_type, f"passthrough:{win['fit']}", conf, window=win, path=path, reasons=[why])
