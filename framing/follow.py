"""Shared helpers for crop layouts (full_frame, podcast_split, gaming_facecam, sports_follow): one place for the
'follow a point with a held, speed-limited window' rule, the 9:16 crop size and the layout's spec section.
Pure Python (no numpy). Coordinates: source pixels; times: shot clock."""
from .interface import Keyframe, OUT_W, OUT_H


def even(x): return int(x) // 2 * 2


def layout_cfg(ctx, name):
    """framing.layouts.<name> section of the spec framing cfg passed by the router (empty dict when absent)."""
    return (((ctx or {}).get("cfg") or {}).get("layouts") or {}).get(name) or {}


def crop_size(W, H, out_w=OUT_W, out_h=OUT_H):
    """Largest source crop with the output aspect (full height when the frame is wide enough). -> (w, h)."""
    w = even(H * out_w / out_h)
    if w <= W: return max(2, w), even(H)
    return even(W), max(2, even(W * out_h / out_w))


def clamp(v, lo, hi): return max(lo, min(hi, v))


def follow_path(points, W, win_w, pan_px_s=350.0, hold_px=40.0, start=None):
    """points: [(t, cx or None)] time-ordered centre x of what to follow. -> Keyframe list (x = left edge of the window,
    y = 0), eased by the renderer between keys. The window holds while the point stays within hold_px of the window
    centre, and moves at most pan_px_s; a sample without a point keeps the window."""
    lim = max(0, W - win_w); keys = []; held = None; tp = None
    for t, cx in points:
        if cx is None:
            if held is not None and keys and keys[-1].t != t: keys.append(Keyframe(t, int(held), 0))
            tp = t if tp is None else tp; continue
        want = clamp(cx - win_w / 2.0, 0, lim)
        if held is None:
            held = want; keys.append(Keyframe(start if start is not None else t, int(round(held)), 0)); tp = t; continue
        if abs(want - held) > hold_px:
            step = pan_px_s * max(0.0, t - (tp if tp is not None else t))
            held = held + clamp(want - held, -step, step)
        keys.append(Keyframe(t, int(round(held)), 0)); tp = t
    return simplify(keys)


def simplify(keys, tol=2):
    """Drop keys that do not move (a key equal to its neighbours within tol px)."""
    out = []
    for i, k in enumerate(keys):
        if 0 < i < len(keys) - 1 and abs(k.x - out[-1].x) <= tol and abs(keys[i + 1].x - k.x) <= tol and abs(k.y - out[-1].y) <= tol: continue
        out.append(k)
    return out


def main_face(sample, prev_cx=None, min_rel=0.5):
    """The face to follow: among faces at least min_rel x the largest area, the one nearest the previous centre
    (continuity), else the largest. -> Box or None."""
    if not sample.faces: return None
    big = max(f.area() for f in sample.faces)
    cand = [f for f in sample.faces if f.area() >= min_rel * big]
    if prev_cx is None: return max(cand, key=lambda f: f.area())
    return min(cand, key=lambda f: abs(f.cx - prev_cx))


def activity_cx(sample, exclude=None):
    """Mean x of the sample's activity points (cursor / motion), points inside `exclude` (a Box) ignored. -> float or None."""
    pts = [(x, y) for x, y in (sample.activity or []) if not (exclude is not None and exclude.contains(x, y))]
    return sum(x for x, _ in pts) / len(pts) if pts else None


def motion_cx(sample, exclude=None):
    """Column of strongest motion between sample.pix and sample.pix_next (numpy optional). -> float or None."""
    if sample.pix is None or sample.pix_next is None: return None
    try:
        import numpy as np
        d = np.abs(sample.pix.astype(np.int16) - sample.pix_next.astype(np.int16)).astype(np.float32)
        if exclude is not None: d[int(exclude.y1):int(exclude.y2), int(exclude.x1):int(exclude.x2)] = 0
        col = d.mean(0)
        if col.max() < 2.0: return None
        k = max(1, len(col) // 40); col = np.convolve(col, np.ones(k) / k, "same")
        w = col - col.mean(); w[w < 0] = 0
        return float((w * np.arange(len(col))).sum() / w.sum()) if w.sum() > 0 else None
    except Exception:
        return None
