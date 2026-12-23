"""podcast_split (podcasts / interviews, 2+ seated speakers).
mode split:          the two main speakers stacked, each in a 1080x960 panel (source crop at that aspect around the face,
                     about 3.2 face heights tall), left speaker on top.
mode active_speaker: one full-height 9:16 crop on the speaker who is active (most activity points inside their seat
                     column: mouth / gesture motion from the caller); a switch needs switch_min_s since the last one.
                     No activity data -> split, with the reason.
One speaker found -> full_frame. Geometry only (bulk/layouts.py render=geometry)."""
from ..interface import Box, FramingResult, Keyframe, OUT_W, OUT_H
from .. import follow as FW
from . import full_frame as FF

NAME = "podcast_split"
PANEL_H = OUT_H // 2


def speakers(shot, min_h=0.08):
    """Seat positions: faces taller than min_h x H, split into left / right by the largest gap of their centres.
    -> list of dicts {cx, cy, h} (left to right), 0-2 entries."""
    fs = [f for s in shot.samples for f in s.faces if f.h >= min_h * shot.H]
    if not fs: return []
    xs = sorted(f.cx for f in fs)
    gaps = [(xs[i + 1] - xs[i], i) for i in range(len(xs) - 1)]
    g, i = max(gaps, default=(0, -1))
    med = lambda v: sorted(v)[len(v) // 2]
    if g < 0.15 * shot.W:          # one seat
        return [{"cx": med([f.cx for f in fs]), "cy": med([f.cy for f in fs]), "h": med([f.h for f in fs])}]
    cut = (xs[i] + xs[i + 1]) / 2
    out = []
    for side in (lambda f: f.cx < cut, lambda f: f.cx >= cut):
        g_ = [f for f in fs if side(f)]
        out.append({"cx": med([f.cx for f in g_]), "cy": med([f.cy for f in g_]), "h": med([f.h for f in g_]), "n": len(g_)})
    return out


def seat_box(sp, W, H, aspect):
    h = min(H, FW.even(sp["h"] * 3.2)); w = FW.even(h * aspect)
    if w > W: w = FW.even(W); h = FW.even(w / aspect)
    x = FW.clamp(sp["cx"] - w / 2, 0, W - w); y = FW.clamp(sp["cy"] - 0.42 * h, 0, H - h)
    return Box(round(x), round(y), round(x) + w, round(y) + h, "seat")


def frame(shot, footage_type="podcast_multi", **ctx):
    c = FW.layout_cfg(ctx, NAME); W, H = shot.W, shot.H
    sp = speakers(shot)
    if len(sp) < 2:
        r = FF.frame(shot, footage_type, **ctx)
        r.reasons.insert(0, f"{NAME}: {len(sp)} seat(s) found -> full_frame"); r.confidence = round(min(r.confidence, 0.6), 2)
        return r
    mode = c.get("mode", "split")
    act = [[sum(1 for x, y in (s.activity or []) if (x < (sp[0]["cx"] + sp[1]["cx"]) / 2) == (k == 0)) for k in range(2)] for s in shot.samples]
    if mode == "active_speaker" and any(sum(a) for a in act):
        ww, wh = FW.crop_size(W, H); keys, cur, last_sw = [], None, None; seg = []
        for s, a in zip(shot.samples, act):
            if a[0] == a[1]: want = cur if cur is not None else 0          # tie / silence: keep the current speaker
            else: want = 0 if a[0] > a[1] else 1
            if cur is None or (want != cur and (last_sw is None or s.t - last_sw >= float(c.get("switch_min_s", 2.0)))):
                if cur is not None: last_sw = s.t
                cur = want
                x = int(FW.clamp(sp[cur]["cx"] - ww / 2, 0, W - ww)); keys.append(Keyframe(s.t, x, 0)); seg.append({"t": s.t, "speaker": cur})
        return FramingResult(NAME, footage_type, "podcast:active_speaker", 0.7,
                             window={"w": ww, "h": wh, "panel_h": OUT_H, "scale": round(OUT_H / wh, 4), "speakers": sp, "switches": seg,
                                     "cut": "hard", "render": "geometry"},
                             path=keys, reasons=[f"{NAME}: active speaker, {len(seg) - 1} switch(es), min {c.get('switch_min_s', 2.0)} s apart"])
    why = [f"{NAME}: two seats at x {round(sp[0]['cx'])} / {round(sp[1]['cx'])}, stacked 1080x{PANEL_H} panels"]
    if mode == "active_speaker": why.append("active_speaker asked but no activity data -> split")
    aspect = OUT_W / PANEL_H
    boxes = [seat_box(x, W, H, aspect) for x in sp]
    panels = [{"box": [b.x1, b.y1, b.x2, b.y2], "out": [0, k * PANEL_H, OUT_W, (k + 1) * PANEL_H], "scale": round(OUT_W / b.w, 4)}
              for k, b in enumerate(boxes)]
    return FramingResult(NAME, footage_type, "podcast:split", 0.75, window={"panels": panels, "speakers": sp, "render": "geometry"},
                         targets=[{"t": shot.start, "box": p["box"], "why": f"seat {k + 1}"} for k, p in enumerate(panels)], reasons=why)
