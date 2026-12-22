"""Text placement on the 1080x1920 output (stdlib, pure functions). Used by bulk/spec_apply.py for the title box and the
speech captions when the spec asks for "auto" / "auto_free_space".

Rules, in order: never over a face; keep off the content target (the post video / picture the window follows) and its
author header; stay inside the platform safe zones (TikTok / Reels / Shorts UI); prefer the panel seam when that band is
free, else the free horizontal band closest to the seam (largest band when there is no seam). When a zoomed window leaves
no such band (content fills the panel), relax in this order and say so in the result: over the content but never the
header or a face, placed low (lower third, just above the bottom safe zone); then faces only. With no geometry, the caller
keeps the old seam rule.

Geometry comes from framing.json (bulk/render_bridge.py): cam crop per shot, live faces per sampled still, router targets
(+ header box) in source px, the window path, and the window size; mapped to output px with the window scale
(s = 1080 / window width: 1.0 native, up to framing.zoom.max with fit_content)."""

FACE_PAD = 24          # px around a face box kept clear
CONTENT_PAD = 8


def safe_margins(platform, W=1080, H=1920):
    """Union (max per side) of the safe zones of the target platforms -> {top, bottom, left, right} in output px."""
    p = platform or {}; zones = p.get("safe_zones") or {}; out = {"top": 0, "bottom": 0, "left": 0, "right": 0}
    for t in p.get("targets") or []:
        z = zones.get(t) or {}
        for k in out: out[k] = max(out[k], int(z.get(k, 0)))
    return out


def _x_overlap(a0, a1, b0, b1): return min(a1, b1) - max(a0, b0) > 0


def free_bands(blockers, margins, x0, x1, W=1080, H=1920):
    """Free vertical intervals [(y0, y1)] for a text box spanning x0..x1, inside the safe zone, clear of every blocker
    that overlaps it horizontally."""
    lo, hi = margins.get("top", 0), H - margins.get("bottom", 0)
    cuts = sorted((max(lo, b[1]), min(hi, b[3])) for b in blockers if _x_overlap(x0, x1, b[0], b[2]) and b[3] > lo and b[1] < hi)
    bands, y = [], lo
    for a, b in cuts:
        if a > y: bands.append((y, a))
        y = max(y, b)
    if y < hi: bands.append((y, hi))
    return bands


def choose(blockers, margins, box_h, box_w=1000, seam=None, W=1080, H=1920, prefer="seam"):
    """-> {"y": centre y, "band": [y0, y1], "mode": seam | free_band | low_band | no_room, "why"}. prefer "low": the lowest
    free position (lower third) instead of the one nearest the seam."""
    x0 = max(margins.get("left", 0), (W - box_w) / 2); x1 = min(W - margins.get("right", 0), (W + box_w) / 2)
    bands = [b for b in free_bands(blockers, margins, x0, x1, W, H) if b[1] - b[0] >= box_h]
    if not bands:
        y = seam if seam else H / 2
        return {"y": int(y), "band": [int(y - box_h / 2), int(y + box_h / 2)], "mode": "no_room",
                "why": f"no free band of {box_h} px clear of faces/content inside the safe zone; kept the seam rule"}
    if prefer == "low":
        a, b = max(bands, key=lambda bd: bd[1]); y = b - box_h / 2
        return {"y": int(y), "band": [int(y - box_h / 2), int(y + box_h / 2)], "mode": "low_band", "why": f"lowest free band {int(a)}-{int(b)}"}
    if seam:
        for a, b in bands:
            if a <= seam - box_h / 2 and seam + box_h / 2 <= b:
                return {"y": int(seam), "band": [int(seam - box_h / 2), int(seam + box_h / 2)], "mode": "seam", "why": "seam band is free"}
        dist = lambda bd: 0 if bd[0] <= seam <= bd[1] else min(abs(seam - bd[0]), abs(seam - bd[1]))
        a, b = min(bands, key=lambda bd: (dist(bd), -(bd[1] - bd[0])))
        y = min(max(seam, a + box_h / 2), b - box_h / 2)
        return {"y": int(y), "band": [int(y - box_h / 2), int(y + box_h / 2)], "mode": "free_band",
                "why": f"seam band blocked; nearest free band {int(a)}-{int(b)}"}
    a, b = max(bands, key=lambda bd: bd[1] - bd[0]); y = (a + b) / 2
    return {"y": int(y), "band": [int(y - box_h / 2), int(y + box_h / 2)], "mode": "free_band", "why": f"largest free band {int(a)}-{int(b)}"}


def _interp(path, t):
    """Window top-left at source time t from [(t, x, y)] (linear; the render eases, so a pan in progress is approximate)."""
    if not path: return None
    path = sorted(path)
    if t <= path[0][0]: return path[0][1], path[0][2]
    for (t0, x0, y0), (t1, x1, y1) in zip(path, path[1:]):
        if t0 <= t <= t1:
            f = (t - t0) / max(1e-6, t1 - t0); return x0 + f * (x1 - x0), y0 + f * (y1 - y0)
    return path[-1][1], path[-1][2]


def geometry(rec, seam, W=1080, H=1920):
    """framing.json record (one per source file, router used) -> {"blockers": [{"box", "kind"}], "known": bool, "notes"}.
    Boxes in output px. Faces in the cam crop map through the crop; faces / targets / headers in the window through the
    window path and scale. Unknown cam face -> the middle of the cam panel is assumed (kept clear)."""
    out = {"blockers": [], "known": False, "notes": []}
    if not rec or rec.get("used") != "router" or not seam: out["notes"].append("no router geometry"); return out
    ww, wh = (rec.get("window") or [0, 0])[:2]
    if not ww: out["notes"].append("no window size"); return out
    s = W / float(ww)
    path = [(k["t"], k["x"], k["y"]) for sh in rec.get("shots") or [] for k in (sh.get("path") or [])]
    cw, ch = (rec.get("cam_crop") or [0, 0])[:2]; cams = rec.get("cam_pos") or []
    add = lambda b, kind: out["blockers"].append({"box": [int(max(0, b[0])), int(max(0, b[1])), int(min(W, b[2])), int(min(H, b[3]))], "kind": kind})
    cam_faces = 0
    for f in rec.get("faces") or []:
        t = f["t"]; x1, y1, x2, y2 = f["box"]; cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        cp = next(((x, y) for a, e, x, y in cams if a - 1 <= t <= e + 1 and x <= cx <= x + cw and y <= cy <= y + ch), None)
        if cp and cw and ch:
            sx, sy = W / cw, seam / ch
            add([(x1 - cp[0]) * sx - FACE_PAD, (y1 - cp[1]) * sy - FACE_PAD, (x2 - cp[0]) * sx + FACE_PAD, (y2 - cp[1]) * sy + FACE_PAD], "face_cam")
            cam_faces += 1; continue
        wp = _interp(path, t)
        if wp and wp[0] <= cx <= wp[0] + ww and wp[1] <= cy <= wp[1] + wh:
            add([(x1 - wp[0]) * s - FACE_PAD, seam + (y1 - wp[1]) * s - FACE_PAD, (x2 - wp[0]) * s + FACE_PAD, seam + (y2 - wp[1]) * s + FACE_PAD], "face_window")
    if not cam_faces:
        add([W * 0.2, seam * 0.12, W * 0.8, seam * 0.88], "face_cam_assumed"); out["notes"].append("no face boxes recorded: middle of the cam panel kept clear")
    for tg in rec.get("targets") or []:
        wp = _interp(path, tg["t"])
        if not wp: continue
        for key, kind in (("box", "content"), ("header", "header")):
            b = tg.get(key)
            if not b: continue
            y1 = max(seam, seam + (b[1] - wp[1]) * s - CONTENT_PAD); y2 = min(H, seam + (b[3] - wp[1]) * s + CONTENT_PAD)
            if y2 > y1: add([(b[0] - wp[0]) * s - CONTENT_PAD, y1, (b[2] - wp[0]) * s + CONTENT_PAD, y2], kind)
    out["known"] = True
    return out


def place(geom, margins, seam, box_h, box_w=1000, extra=(), W=1080, H=1920):
    """Geometry + already placed text bands (extra: [[x1, y1, x2, y2]]) -> choose() result with "level", or None without
    geometry. Levels: strict (faces, content, header) -> over_content (faces, header; placed low) -> faces_only (placed low)."""
    if not geom.get("known"): return None
    ex = [list(e) for e in extra]; B = geom["blockers"]
    levels = (("strict", lambda k: True, "seam"), ("over_content", lambda k: k != "content", "low"),
              ("faces_only", lambda k: k.startswith("face"), "low"))
    r = None
    for name, keep, pref in levels:
        r = choose([b["box"] for b in B if keep(b["kind"])] + ex, margins, box_h, box_w, seam, W, H, prefer=pref)
        if r["mode"] != "no_room":
            r["level"] = name
            if name != "strict": r["why"] += f" (relaxed: {name}; no band clear of content in this layout)"
            return r
    r["level"] = "none"
    return r
