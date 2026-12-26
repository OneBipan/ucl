"""Text placement on the 1080x1920 output (stdlib, pure functions). Used by bulk/spec_apply.py for the title box and the
speech captions when the spec asks for "auto" / "auto_free_space".

Rules (owner 2026-12-23): NEVER over a face, NEVER over the focus target (the video / picture / post the window crops
to, framing/focus.py); stay inside the platform safe zones (TikTok / Reels / Shorts UI).
  captions: strict = clear of faces, focus, its author header and all page text of the window (the engine caption OCR
            reads page text under captions: run 3 c3/c6), nearest the seam -> seam band = clear of faces and the focus
            only (may cover the author line / cam body), nearest the seam -> forced seam band (reported, overlap listed).
  title:    cam panel first (above or below the face, off the window) -> window (clear of faces, focus, header, the
            captions), placed low -> least overlap (faces and focus weigh most; reported).
Every result lists "over": the blocker kinds its band still covers. With no geometry, the caller keeps the old seam rule.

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
    if prefer == "high":
        a, b = min(bands, key=lambda bd: bd[0]); y = a + box_h / 2
        return {"y": int(y), "band": [int(y - box_h / 2), int(y + box_h / 2)], "mode": "high_band", "why": f"highest free band {int(a)}-{int(b)}"}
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


def _crop_at(rec, t):
    """(x, y, w) of the window at source time t: the router target nearest in time (zoom-to-focus records carry the crop
    per sample), else the legacy path + one window size."""
    tgs = [tg for tg in rec.get("targets") or [] if tg.get("crop")]
    if tgs:
        tg = min(tgs, key=lambda g: abs(g["t"] - t)); return tg["crop"][0], tg["crop"][1], tg["crop"][2], tg["crop"][3]
    path = [(k["t"], k["x"], k["y"]) for sh in rec.get("shots") or [] for k in (sh.get("path") or [])]
    wp = _interp(path, t); ww, wh = (rec.get("window") or [0, 0])[:2]
    return (wp[0], wp[1], ww, wh) if wp else None


def _map(rec, t, cr, W=1080):
    """Crop -> panel mapping at source time t: (scale, x offset, y offset). Fit-inside crops (framing/focus.py crop_for fit)
    are shown whole at their own scale, centred; the others fill the panel width."""
    tgs = [tg for tg in rec.get("targets") or [] if tg.get("crop")]
    tg = min(tgs, key=lambda g: abs(g["t"] - t)) if tgs else None
    if tg and tg.get("fit"): return float(tg["fit"]["s"]), float(tg["fit"].get("ox", 0)), float(tg["fit"].get("oy", 0))
    return W / float(cr[2]), 0.0, 0.0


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
    cam_faces = pic_faces = 0
    for f in rec.get("faces") or []:
        t = f["t"]; x1, y1, x2, y2 = f["box"]; cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        cp = next(((x, y) for a, e, x, y in cams if a - 1 <= t <= e + 1 and x <= cx <= x + cw and y <= cy <= y + ch), None)
        if cp and cw and ch:
            sx, sy = W / cw, seam / ch
            add([(x1 - cp[0]) * sx - FACE_PAD, (y1 - cp[1]) * sy - FACE_PAD, (x2 - cp[0]) * sx + FACE_PAD, (y2 - cp[1]) * sy + FACE_PAD], "face_cam")
            cam_faces += 1; continue
        if f.get("picture"):                            # a face in a still picture / page media (tweet avatar, photo): QA
            pic_faces += 1; continue                      # face_in_window's own rule, so the title is not pushed off it
        cr = _crop_at(rec, t)
        if cr and cr[0] <= cx <= cr[0] + cr[2] and cr[1] <= cy <= cr[1] + cr[3]:
            sw, ox, oy = _map(rec, t, cr, W)
            add([ox + (x1 - cr[0]) * sw - FACE_PAD, seam + oy + (y1 - cr[1]) * sw - FACE_PAD, ox + (x2 - cr[0]) * sw + FACE_PAD, seam + oy + (y2 - cr[1]) * sw + FACE_PAD], "face_window")
    if pic_faces: out["notes"].append(f"{pic_faces} face(s) in still pictures / page media ignored (QA face_in_window rule)")
    if not cam_faces:
        add([W * 0.2, seam * 0.12, W * 0.8, seam * 0.88], "face_cam_assumed"); out["notes"].append("no face boxes recorded: middle of the cam panel kept clear")
    for tg in rec.get("targets") or []:
        cr = tg.get("crop") or _crop_at(rec, tg["t"])
        if not cr: continue
        sw, ox, oy = (float(tg["fit"]["s"]), float(tg["fit"].get("ox", 0)), float(tg["fit"].get("oy", 0))) if tg.get("fit") else (W / float(cr[2]), 0.0, 0.0)
        for k_, kind in (("box", "focus"), ("header", "header")):
            b = tg.get(k_)
            if not b: continue
            y1 = max(seam, seam + oy + (b[1] - cr[1]) * sw - CONTENT_PAD); y2 = min(H, seam + oy + (b[3] - cr[1]) * sw + CONTENT_PAD)
            if y2 > y1: add([ox + (b[0] - cr[0]) * sw - CONTENT_PAD, y1, ox + (b[2] - cr[0]) * sw + CONTENT_PAD, y2], kind)
    add([0, seam, W, H], "page")                        # the window panel: page text (OCR) -- captions keep off it when they can
    out["known"] = True
    return out


FACE = ("face_cam", "face_cam_assumed", "face_window")
STATIC_CORR, STATIC_MAD = 0.97, 6.0          # bulk/qa_output._static_face: a face whose pixels re-appear unchanged = a picture


def tag_picture_faces(faces, grays, media=None):
    """Faces found on the sampled source stills -> each gets "picture": "still" | "media_image" | "media_video" when it is
    a face in a picture, by the rule QA face_in_window uses on the output (2026-12-26, run 51925749778 c4: tweet avatars
    pushed the title onto the tweet's reply row as 'face_window'):
      media  the face lies inside a page Image / Video box (ScreenParser, rec['media'] at that still) >= 1.3 x its size
      still  its crop (padded 25 %) re-appears near-identical (normalised correlation >= 0.97, mean abs diff <= 6) in
             another sampled still: a live face changes between samples seconds apart. A flat crop proves nothing.
    The creator's cam face is decided by placement.geometry first (inside the cam crop -> face_cam), whatever its tag.
    grays {t: grey array}. Mutates faces; -> count tagged."""
    import numpy as np
    try:
        import cv2
    except Exception: return 0
    n = 0
    for f in faces or []:
        x1, y1, x2, y2 = f["box"]; w, h = x2 - x1, y2 - y1; t = f["t"]
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        for m in media or []:
            if abs(m["t"] - t) > 1e-3 or m.get("label") not in ("Image", "Video"): continue
            bx1, by1, bx2, by2 = m["box"]
            if bx1 <= cx <= bx2 and by1 <= cy <= by2 and (bx2 - bx1) > 1.3 * w and (by2 - by1) > 1.3 * h:
                f["picture"] = "media_" + m["label"].lower(); break
        if f.get("picture"): n += 1; continue
        g = grays.get(t)
        if g is None: continue
        px, py = w // 4, h // 4
        X0, Y0, X1, Y1 = max(0, x1 - px), max(0, y1 - py), min(g.shape[1], x2 + px), min(g.shape[0], y2 + py)
        crop = g[Y0:Y1, X0:X1]
        if crop.size == 0 or crop.std() < 8: continue
        for t2, q in grays.items():
            if t2 == t or q.shape[0] < crop.shape[0] or q.shape[1] < crop.shape[1]: continue
            _, best, _, (lx, ly) = cv2.minMaxLoc(cv2.matchTemplate(q, crop, cv2.TM_CCOEFF_NORMED))
            if best < STATIC_CORR: continue
            mad = float(np.abs(q[ly:ly + crop.shape[0], lx:lx + crop.shape[1]].astype(np.float32) - crop.astype(np.float32)).mean())
            if mad <= STATIC_MAD: f["picture"] = "still"; n += 1; break
    return n
HARD = FACE + ("focus",)


def overlaps(band, blockers, x0=70, x1=1010):
    """Blocker kinds a text band [y0, y1] (x0..x1) covers."""
    return sorted({b["kind"] for b in blockers if _x_overlap(x0, x1, b["box"][0], b["box"][2]) and band[0] < b["box"][3] and band[1] > b["box"][1]})


def least_overlap(blockers, margins, box_h, box_w=1000, W=1080, H=1920, lo=None, hi=None, weights=None):
    """Position with the least weighted overlap (faces 1000, focus 100, other text 100, header 5, page 1). -> choose()-shaped dict."""
    wt = dict({"face_cam": 1000, "face_cam_assumed": 1000, "face_window": 1000, "focus": 100, "extra": 100, "header": 5, "page": 1}, **(weights or {}))
    x0 = max(margins.get("left", 0), (W - box_w) / 2); x1 = min(W - margins.get("right", 0), (W + box_w) / 2)
    lo = margins.get("top", 0) if lo is None else lo; hi = H - margins.get("bottom", 0) if hi is None else hi
    best = None
    for y0 in range(int(lo), int(max(lo, hi - box_h)) + 1, 6):
        c = sum(wt.get(b["kind"], 10) * max(0, min(y0 + box_h, b["box"][3]) - max(y0, b["box"][1])) for b in blockers if _x_overlap(x0, x1, b["box"][0], b["box"][2]))
        if best is None or c < best[0]: best = (c, y0)
    y0 = best[1] if best else lo
    return {"y": int(y0 + box_h / 2), "band": [int(y0), int(y0 + box_h)], "mode": "least_overlap", "why": f"no free band: least weighted overlap ({best[0] if best else 0})"}


def place(geom, margins, seam, box_h, box_w=1000, extra=(), W=1080, H=1920, role="captions"):
    """Geometry + already placed text bands (extra: [[x1, y1, x2, y2]]) -> choose() result + "level" + "over", or None
    without geometry. role captions: strict -> seam_band -> forced seam / least overlap. role title: cam_panel ->
    window -> least overlap. Never a level that allows a face or the focus target under the text."""
    if not geom.get("known"): return None
    B = list(geom["blockers"]) + [{"box": list(e), "kind": "extra"} for e in extra]
    boxes = lambda keep: [b["box"] for b in B if keep(b["kind"])]
    if role in ("title", "title_cam"):
        cam_m = dict(margins, bottom=max(margins.get("bottom", 0), H - seam)) if seam else margins
        # over_seam: below the face, centred at or above the seam (may cover the author line, never face / focus), as
        # high as it fits so the captions keep the seam band under it
        seam_m = dict(margins, bottom=max(margins.get("bottom", 0), H - seam - box_h // 2)) if seam else margins
        levels = (("cam_panel", lambda k: True, None, cam_m), ("over_seam", lambda k: k in HARD or k == "extra", "high", seam_m),
                  ("window", lambda k: k != "page", "low", margins))
        if role == "title_cam": levels = levels[:2]
    else:
        levels = (("strict", lambda k: True, "seam", margins), ("seam_band", lambda k: k in HARD or k == "extra", "seam", margins))
    for name, keep, pref, m in levels:
        r = choose(boxes(keep), m, box_h, box_w, seam if pref == "seam" else None, W, H, prefer=pref or "seam")
        if r["mode"] != "no_room":
            r["level"] = name; r["over"] = overlaps(r["band"], B)
            if name not in ("strict", "cam_panel"): r["why"] += f" (relaxed: {name})"
            if name == "over_seam": r["why"] += "; title below the face, over the seam"
            return r
    if role == "title_cam": return {"mode": "no_room", "level": "none", "why": "no room in the cam panel clear of the face"}
    if role != "title" and seam:
        band = [int(seam - box_h / 2), int(seam + box_h / 2)]
        if not any(k in HARD for k in overlaps(band, B)):
            return {"y": int(seam), "band": band, "mode": "seam", "level": "seam_forced", "over": overlaps(band, B),
                    "why": "no free band: seam band (between cam and window), clear of faces and the focus target"}
    r = least_overlap(B, margins, box_h, box_w, W, H)
    r["level"] = "least_overlap"; r["over"] = overlaps(r["band"], B)
    return r


def _tight(geom):
    """Same geometry with face boxes shrunk back to the face itself (no FACE_PAD): the last title level may touch the pad,
    never the face."""
    B = []
    for b in geom["blockers"]:
        x = list(b["box"])
        if b["kind"] in FACE: x = [x[0] + FACE_PAD, x[1] + FACE_PAD, x[2] - FACE_PAD, x[3] - FACE_PAD]
        B.append({"box": x, "kind": b["kind"]})
    return dict(geom, blockers=B)


def place_pair(geom, margins, seam, cap_h, title_h, cap_w=1000, title_w=900, W=1080, H=1920):
    """Captions + title together (owner 2026-12-23): title in the cam panel (above / below the face), else just below the
    face over the seam, else the same touching only the face's padding; captions then take the seam band under it, clear of
    faces and the focus target. The first title position that leaves the captions a clean level wins. When none does, the
    captions keep the seam band and the title takes what is left (window low / least overlap). -> (captions, title)."""
    if not geom.get("known"): return None, None
    for g, lvl in ((geom, None), (_tight(geom), "over_seam_tight")):
        t = place(g, margins, seam, title_h, title_w, W=W, H=H, role="title_cam")
        if not t or t["mode"] == "no_room": continue
        if lvl: t["level"] = lvl; t["why"] += " (touches the face padding, not the face)"; t["over"] = overlaps(t["band"], geom["blockers"])
        c = place(geom, margins, seam, cap_h, cap_w, extra=[[0, t["band"][0], W, t["band"][1]]], W=W, H=H)
        if c["level"] in ("strict", "seam_band"): return c, t
    c = place(geom, margins, seam, cap_h, cap_w, W=W, H=H)
    t = place(geom, margins, seam, title_h, title_w, extra=[[0, c["band"][0], W, c["band"][1]]], W=W, H=H, role="title")
    return c, t
