"""Focus target per sample + per-segment crop for the lower window of facecam_screen (spec framing.zoom.mode fit_content).

Owner ask (2026-12-23): the lower window crops to WHAT THE STREAMER IS FOCUSED ON. A video playing in a post is framed big
and whole, with the post's author line above it and a small margin; never the page sidebar. When he moves to another post /
thing, the crop follows: a hard cut at a word gap / sentence end when the target changes a lot, a smooth pan for small moves.

Pure Python (stdlib) for everything the router decides; the optional pixel helpers at the bottom (column profile, media
blocks, motion, header rows) need numpy and are only called when the caller hands over frames (bulk/render_bridge.py).

Pipeline per shot:
  select(sample, ...)  -> focus dict: target box + kind + header + column + candidates (why)
  crop_for(...)        -> crop rect in source px, panel aspect, zoom = 1080 / crop w in [zmin, zmax], video kept whole
  build_segments(...)  -> consecutive samples with the same target (IoU > iou_same) = one segment with one crop size
                          (median box); target change -> cut at a sentence end / word gap; segments < min_seg_s merged
Coordinates: source px (W x H). Times: the shot's clip clock (same as Sample.t and words)."""
from .interface import Box

DEFAULTS = {
    "page_wide_frac": 0.7,        # a box wider than this share of the frame is a page, never a focus target
    "image_max_frac": 0.6,        # Image boxes narrower than this share are pictures / post areas (kind Image)
    "header_px": 100,             # fixed author-line height above a post media when none is detected (at 1080 rows)
    "header_min_px": 60, "header_max_px": 110,
    "header_search_px": 220,      # how far above the target a detected header (ScreenParser text / pixel rows) may start
    "margin_frac": 0.04,          # margin around target + header, share of its width
    "iou_same": 0.5,              # same target across samples when IoU > this
    "min_seg_s": 2.0,             # shortest segment (shorter ones merge into a neighbour)
    "motion_min_frac": 0.02,      # share of changed pixels inside a box that counts as playing / active
    "scroll_frac": 0.35,          # changed share over the whole column above this, spread over its height = a scroll
}
KIND_RANK = {"Video": 5, "Media": 4, "Image": 4, "Column": 2, "TextColumn": 2, "Panel": 1}
NOT_CONTENT = ("Side Bar", "Navigation Bar", "List Item", "Link", "Logo", "Avatar", "Rating Indicator", "Button", "Icon")


def P(cfg, k):
    return (cfg or {}).get(k, DEFAULTS[k])


def inter(a, b):
    return max(0.0, min(a.x2, b.x2) - max(a.x1, b.x1)) * max(0.0, min(a.y2, b.y2) - max(a.y1, b.y1))


def iou(a, b):
    i = inter(a, b); u = a.area() + b.area() - i
    return i / u if u > 0 else 0.0


def union(boxes, label=""):
    return Box(min(b.x1 for b in boxes), min(b.y1 for b in boxes), max(b.x2 for b in boxes), max(b.y2 for b in boxes), label)


def median_box(boxes, label=None):
    m = lambda v: sorted(v)[len(v) // 2]
    return Box(m([b.x1 for b in boxes]), m([b.y1 for b in boxes]), m([b.x2 for b in boxes]), m([b.y2 for b in boxes]),
               label if label is not None else boxes[0].label)


def _box(v, label=""):
    return v if isinstance(v, Box) else Box(*v[:4], label=label)


# ------------------------------------------------------------------ page layout (column vs sidebar)
def sidebar_from_boxes(regions, page):
    """Left edge x of a ScreenParser 'Side Bar' that sits in the right part of the page box, or None."""
    xs = [r.x1 for r in regions if r.label == "Side Bar" and r.x1 > page.x1 + 0.3 * page.w and r.x1 < page.x2 - 60
          and r.x2 > page.x2 - 0.2 * page.w]
    return min(xs) if xs else None


def _smooth(p, r=4):
    n = len(p); c = [0.0]
    for v in p: c.append(c[-1] + v)
    return [(c[min(n, i + r + 1)] - c[max(0, i - r)]) / (min(n, i + r + 1) - max(0, i - r)) for i in range(n)]


def _mean(p, a, b):
    a, b = max(0, a), min(len(p), b)
    return sum(p[a:b]) / (b - a) if b > a else 0.0


def find_gap(profile, x0, lo_frac=0.35, hi_frac=0.92, half=12, side=70, max_v=0.25, left_k=1.2, right_k=1.8):
    """Vertical gap between a page's main column and its right sidebar. profile[i] = share of non-background pixels in
    source column x0 + i over the page's rows. A gap centre x: the mean over x +- half is <= max_v, the content just left
    of it (side px) is >= left_k x that mean and the content right of it is >= right_k x (a sidebar is there). The
    leftmost such centre in [lo_frac, hi_frac] of the profile wins (a sidebar's own inner gaps lie further right); the gap
    then spans the run around it that stays <= 1.6 x its mean + 0.02. Tolerates overlay text crossing the gap (captions
    on output stills). -> (gap_x1, gap_x2) source px, or None."""
    n = len(profile)
    if n < 4 * side: return None
    p = _smooth(profile)
    for x in range(max(side + half, int(lo_frac * n)), min(n - side - half, int(hi_frac * n))):
        v = _mean(p, x - half, x + half)
        if v > max_v: continue
        L, R = _mean(p, x - half - side, x - half), _mean(p, x + half, x + half + side)
        if L >= left_k * v + 0.01 and R >= right_k * v + 0.02:
            lim = 1.6 * v + 0.02; a = x; b = x
            while a > 0 and p[a - 1] <= lim: a -= 1
            while b < n - 1 and p[b + 1] <= lim: b += 1
            if b - a + 1 >= 16: return x0 + a, x0 + b + 1
    return None


def post_column(page, regions, W, profile=None, cfg=None, gap=None):
    """Main column of a page box = the page minus its right sidebar. -> (Box 'Column', how, sidebar_x or None).
    Order: ScreenParser Side Bar box; whitespace gap in the pixel column profile (vertical gap between the main column and
    the sidebar); else the page box itself (no sidebar evidence: nothing is assumed)."""
    sb = sidebar_from_boxes(regions, page)
    if sb is not None: return Box(page.x1, page.y1, sb, page.y2, "Column"), "sidebar box", sb
    g = gap if gap else (find_gap(profile, int(page.x1)) if profile else None)
    if g: return Box(page.x1, page.y1, g[0], page.y2, "Column"), f"whitespace gap {g[0]}-{g[1]}", g[1]
    return Box(page.x1, page.y1, page.x2, page.y2, "Column"), "no sidebar found: page box", None


def is_page(r, W, H):
    """A page-sized box (browser page / post area): wide (> 40 % of the frame) and tall (>= 50 %), any picture-like label."""
    return r.w > 0.4 * W and r.h >= 0.5 * H and r.label in ("Image", "Video", "Window", "Column/Browser", "Panel", "Screen")


def page_like(b, W, sidebar_x=None, cfg=None):
    """A box that is a whole page: wider than page_wide_frac of the frame, or reaching over a known sidebar start."""
    if b.w > P(cfg, "page_wide_frac") * W: return True
    return sidebar_x is not None and b.x1 < sidebar_x - 20 and b.x2 > sidebar_x + 40


# ------------------------------------------------------------------ focus selection
def _content(regions, cam):
    out = []
    for r in regions:
        if r.label in NOT_CONTENT: continue
        if cam is not None and inter(r, cam) > 0.6 * max(r.area(), 1): continue
        if cam is not None and inter(r, cam) > 0:           # a page box covering the cam: trimmed to the side away from it
            if cam.cx < r.cx and cam.x2 < r.x2 - 120: r = Box(cam.x2, r.y1, r.x2, r.y2, r.label, r.conf)
            elif cam.cx >= r.cx and cam.x1 > r.x1 + 120: r = Box(r.x1, r.y1, cam.x1, r.y2, r.label, r.conf)
            elif cam.cy < r.cy and cam.y2 < r.y2 - 120: r = Box(r.x1, cam.y2, r.x2, r.y2, r.label, r.conf)
            elif cam.cy >= r.cy and cam.y1 > r.y1 + 120: r = Box(r.x1, r.y1, r.x2, cam.y1, r.label, r.conf)
        out.append(r)
    return out


def text_column(regions):
    texts = [r for r in regions if r.label in ("Text", "Heading")]
    groups = []
    for r in sorted(texts, key=lambda r: r.x1):
        if groups and r.x1 - groups[-1][0].x1 <= 80: groups[-1].append(r)
        else: groups.append([r])
    groups = [g for g in groups if max(r.x2 for r in g) - min(r.x1 for r in g) >= 250 and len(g) >= 3]
    if not groups: return None
    return union(max(groups, key=lambda g: sum(r.area() for r in g)), "TextColumn")


def score(c, motion=None, activity=None, W=1920, H=1080, prev=None):
    """kind rank (Video > Media/Image > column > panel) + motion inside the box (playing video / active area) + activity
    point inside + continuity (same target as the previous sample: he is still on it) + a small visible-area tie-break."""
    s = KIND_RANK.get(c["kind"], 0) * 10.0; why = [c["kind"]]
    if prev is not None and iou(prev, c["box"]) > 0.5: s += 3.0; why.append("same as before")
    m = (motion or {}).get(c["key"])
    if m is not None and m >= c.get("motion_min", 0.02) and not (motion or {}).get("_scroll"):
        s += 15.0; why.append(f"motion {m:.2f}")
    if activity and any(c["box"].contains(x, y) for x, y in activity): s += 5.0; why.append("activity inside")
    s += 2.0 * c["box"].area() / float(W * H)
    return round(s, 3), why


def select(regions, cam, W, H, cfg=None, layout=None, motion=None, activity=None, priority=None, prev=None):
    """One sample's focus target. regions: ScreenParser boxes; cam: the creator's cam box (never content).
    layout (pixel helpers, optional): {"profile": {page_key: [share per column]}, "media": {col_key: [Box]}, "motion": {...}}
    motion: {candidate key: changed share} (+ "_scroll": True when the whole column moved); activity: [(x, y)].
    -> {"box", "kind", "column", "sidebar_x", "why", "candidates": [...] } or None."""
    layout = layout or {}
    cont = _content(regions, cam)
    sb_any = None
    cands = []
    pages = [r for r in cont if is_page(r, W, H)]
    cols = []
    for pg in pages:
        prof = (layout.get("profile") or {}).get(key(pg))
        col, how, sbx = post_column(pg, regions, W, prof, cfg, (layout.get("gap") or {}).get(key(pg)))
        if sbx is not None and (sb_any is None or sbx < sb_any): sb_any = sbx
        if page_like(col, W, sbx, cfg): continue                      # even the column is page-wide: not a target
        cols.append((col, how, pg))
    for col, how, pg in cols:
        cands.append({"box": col, "kind": "Column", "key": key(col), "why": f"post column of page box {key(pg)} ({how})"})
    for r in cont:
        if r.w < 120 or r.h < 80: continue
        if any(r is pg for pg in pages) or page_like(r, W, sb_any, cfg): continue
        if r.label == "Video": cands.append({"box": r, "kind": "Video", "key": key(r), "why": "ScreenParser Video box"})
        elif r.label == "Image" and r.w < P(cfg, "image_max_frac") * W:
            k = "Column" if r.h >= 0.6 * H else "Image"                 # a tall post area is a column, not a picture
            cands.append({"box": r, "kind": k, "key": key(r), "why": f"ScreenParser Image box (< 60 % width{', post-area height' if k == 'Column' else ''})"})
    for ck, blocks in (layout.get("media") or {}).items():
        for b in blocks:
            if any(iou(b, c["box"]) > 0.8 for c in cands if c["kind"] in ("Video", "Image")): continue
            cands.append({"box": b, "kind": "Media", "key": key(b), "why": f"media block in column {ck} (pixels)"})
    if not cands:
        tc = text_column(cont)
        if tc is not None and not page_like(tc, W, sb_any, cfg): cands.append({"box": tc, "kind": "TextColumn", "key": key(tc), "why": "densest text column"})
    if not cands:
        pan = [r for r in cont if r.w >= 300 and r.h >= 0.3 * H]
        if pan:
            p = max(pan, key=lambda r: r.area())
            cands.append({"box": Box(p.x1, p.y1, p.x2, p.y2, "Panel"), "kind": "Panel", "key": key(p), "why": "largest panel (chart / full page)"})
    blank = set((layout or {}).get("blank") or [])
    cands = [c for c in cands if c["key"] not in blank]                 # a flat box (no pixels of content) is no target
    if not cands: return None
    mm = dict(motion or {})
    for c in cands:
        c["motion_min"] = P(cfg, "motion_min_frac")
        c["score"], c["score_why"] = score(c, mm, activity, W, H, prev)
    # a playing box (motion) is a Video whatever ScreenParser called it
    best = max(cands, key=lambda c: c["score"])
    kind = best["kind"]
    if kind in ("Media", "Image") and "motion" in " ".join(best["score_why"]): kind = "Video"
    col = next((c["box"] for c in cands if c["kind"] == "Column" and inter(c["box"], best["box"]) >= 0.9 * best["box"].area()), None)
    return {"box": Box(best["box"].x1, best["box"].y1, best["box"].x2, best["box"].y2, kind), "kind": kind, "column": col,
            "sidebar_x": sb_any, "why": best["why"] + "; score " + "+".join(best["score_why"]),
            "candidates": [{"kind": c["kind"], "box": [int(c["box"].x1), int(c["box"].y1), int(c["box"].x2), int(c["box"].y2)],
                            "score": c["score"]} for c in sorted(cands, key=lambda c: -c["score"])[:6]]}


def key(b):
    return f"{int(b.x1)},{int(b.y1)},{int(b.x2)},{int(b.y2)}"


def header_for(focus, regions, cam, H, cfg=None, pixel_top=None):
    """Author line / post header above a post media (Video / Media / Image): ScreenParser Avatar/Text/Heading/Link boxes
    ending just above the target within header_search_px, else the pixel text-rows top (pixel_top), else a fixed band of
    header_px (clamped to header_min_px..header_max_px, scaled to the frame height). Columns / panels get none.
    -> (Box 'Header*' or None, how)."""
    if focus["kind"] not in ("Video", "Media", "Image", "Column"): return None, "no header for a text column / panel target"
    t = focus["box"]; sp = P(cfg, "header_search_px") * H / 1080.0
    hs = [r for r in regions if r.label in ("Avatar", "Text", "Heading", "Link") and r.h <= 140 and t.y1 - sp <= r.y1 and r.y2 <= t.y1 + 8
          and r.x2 > t.x1 - 80 and r.x1 < t.x2 and not (cam is not None and inter(r, cam) > 0)]
    if hs:
        y1 = min(r.y1 for r in hs)
        return Box(max(min(r.x1 for r in hs), t.x1 - 80), y1, min(max(r.x2 for r in hs), t.x2), t.y1, "Header"), "ScreenParser text boxes above"
    if focus["kind"] == "Column": return None, "column: no header box above (its own top is shown)"
    if pixel_top is not None and t.y1 - sp <= pixel_top < t.y1 - 8:
        return Box(t.x1, pixel_top, t.x2, t.y1, "HeaderPixels"), "text rows above (pixels)"
    k = H / 1080.0
    hp = max(P(cfg, "header_min_px") * k, min(P(cfg, "header_max_px") * k, P(cfg, "header_px") * k))
    return Box(t.x1, max(0, t.y1 - hp), t.x2, t.y1, "HeaderAssumed"), f"fixed {hp:.0f} px band (no header detected)"


# ------------------------------------------------------------------ crop
def _even(v): return int(round(v)) // 2 * 2


def free_regions(cam, W, H):
    """Screen areas the window may use (never the cam): the whole frame without a cam, else the four sides of the cam."""
    if cam is None: return [Box(0, 0, W, H, "free")]
    out = [Box(cam.x2, 0, W, H, "right"), Box(0, 0, cam.x1, H, "left"), Box(0, 0, W, cam.y1, "above"), Box(0, cam.y2, W, H, "below")]
    return [r for r in out if r.w >= 160 and r.h >= 160]


def crop_for(focus_box, content, cam, W, H, aspect, zmax=2.0, zmin=1.0, margin_frac=0.04, size=None, out_w=1080, keep_video=True, wall_x=None):
    """Crop rect (source px) for one target. aspect = panel w / h (1080 / (1920 - cam_h)).
    content = target + header. Width = content + margins, widened to hold the content height at the panel aspect, never
    narrower than out_w / zmax (zoom cap), never wider than out_w / zmin, bounded by the free screen area (cam excluded).
    A video target is never cut: if the aspect forces a choice, the full video width is kept. size=(w, h) = fixed crop size
    (inside a segment); only the position follows. wall_x = the page's sidebar start: when the target ends before it, the
    crop stays left of it (a little more zoom rather than a slice of sidebar). -> dict x, y, w, h, scale, fits, region."""
    regs = free_regions(cam, W, H)
    reg = max(regs, key=lambda r: (inter(r, focus_box), r.area()))
    if wall_x is not None and focus_box.x2 <= wall_x and wall_x - max(reg.x1, 0) >= 300 and reg.x1 < wall_x < reg.x2:
        reg = Box(reg.x1, reg.y1, wall_x, reg.y2, reg.label + "+wall")
    m = margin_frac * content.w
    tall_ok = focus_box.label in ("Column", "TextColumn", "Panel")     # a column / panel: width decides, its top is shown
    want = None
    if size:
        cw, ch = size
    else:
        cw = max(content.w + 2 * m, 0 if tall_ok else (content.h + 2 * m) * aspect, out_w / zmax)
        cw = min(cw, out_w / max(zmin, 1e-6))
        want = cw                                                    # before the height bound (caller may grow the cam panel)
        ch = cw / aspect
        if ch > reg.h: ch = reg.h; cw = ch * aspect
        if cw > reg.w: cw = reg.w; ch = cw / aspect
        if keep_video and focus_box.label == "Video" and cw < focus_box.w + 2:   # full video width first
            cw = min(reg.w, focus_box.w + 2 * m); ch = min(reg.h, cw / aspect); cw = ch * aspect
        cw = min(int(-(-cw // 2)) * 2, int(reg.w) // 2 * 2); ch = _even(cw / aspect)     # round up: never over zoom.max
        if ch > reg.h: ch = int(reg.h) // 2 * 2; cw = _even(ch * aspect)
    cx = content.cx
    x = max(reg.x1, min(reg.x2 - cw, cx - cw / 2))
    if content.h + 2 * m <= ch: y = content.cy - ch / 2
    else: y = content.y1 - m                                        # taller than the window: header + top shown
    y = max(reg.y1, min(reg.y2 - ch, y))
    x, y = _even(x), _even(y)
    x = max(int(reg.x1), min(int(reg.x2 - cw), x)); y = max(int(reg.y1), min(int(reg.y2 - ch), y))
    crop = Box(x, y, x + cw, y + ch, "crop")
    fits = focus_box.x1 >= x - 1 and focus_box.x2 <= x + cw + 1 and focus_box.y1 >= y - 1 and focus_box.y2 <= y + ch + 1
    return {"x": int(x), "y": int(y), "w": int(cw), "h": int(ch), "scale": round(out_w / cw, 4), "fits": bool(fits),
            "region": reg.label, "region_h": int(reg.h), "want_w": round(want, 1) if want else None,
            "cam_overlap": bool(cam is not None and inter(crop, cam) > 0)}


# ------------------------------------------------------------------ segments
SENT_END = (".", "!", "?")


def cut_time(t_a, t_b, words):
    """Cut between the last sample of the old target (t_a) and the first of the new (t_b): a sentence end in the later
    half of (t_a, t_b] (latest first), else the widest word gap there (>= 0.15 s), else t_b. -> (t, how)."""
    lo = t_a + (t_b - t_a) / 2
    ws = sorted([w for w in (words or []) if lo - 2 <= w["s"] <= t_b + 2], key=lambda w: w["s"])
    gaps = []
    for a, b in zip(ws, ws[1:]):
        g0, g1 = a["e"], b["s"]
        mid = (g0 + g1) / 2
        if lo <= mid <= t_b and g1 - g0 >= 0.05:
            gaps.append((mid, g1 - g0, str(a["w"]).strip().endswith(SENT_END)))
    se = [g for g in gaps if g[2]]
    if se: g = max(se, key=lambda g: g[0]); return round(g[0], 3), "sentence end"
    wg = [g for g in gaps if g[1] >= 0.15]
    if wg: g = max(wg, key=lambda g: g[1]); return round(g[0], 3), f"word gap {g[1]:.2f} s"
    return round(t_b, 3), "sample time (no word gap)"


def group_samples(items, iou_same=0.5):
    """items: [{"t", "focus": Box, ...}] time-ordered -> list of groups (lists of items); a new group starts when the target's
    IoU with the current group's median target is <= iou_same."""
    groups = []
    for it in items:
        if groups and iou(it["focus"], median_box([x["focus"] for x in groups[-1]])) > iou_same: groups[-1].append(it)
        else: groups.append([it])
    return groups


def build_segments(items, t_start, t_end, words=None, cfg=None):
    """Time-ordered focus items -> segments [{"t0", "t1", "items"}] covering t_start..t_end. Cuts at cut_time(); a segment
    shorter than min_seg_s merges into the neighbour whose median target overlaps it most (ties: the longer one)."""
    if not items: return []
    gs = group_samples(items, P(cfg, "iou_same"))
    segs = []
    for k, g in enumerate(gs):
        segs.append({"items": list(g), "t0": t_start if k == 0 else None, "t1": t_end, "cut": None})
    for k in range(1, len(segs)):
        t, how = cut_time(segs[k - 1]["items"][-1]["t"], segs[k]["items"][0]["t"], words)
        segs[k]["t0"] = t; segs[k]["cut"] = how; segs[k - 1]["t1"] = t
    ms = P(cfg, "min_seg_s")
    while len(segs) > 1:
        short = [k for k, s in enumerate(segs) if s["t1"] - s["t0"] < ms]
        if not short: break
        k = min(short, key=lambda k: segs[k]["t1"] - segs[k]["t0"])
        mb = median_box([x["focus"] for x in segs[k]["items"]])
        nb = [j for j in (k - 1, k + 1) if 0 <= j < len(segs)]
        j = max(nb, key=lambda j: (iou(mb, median_box([x["focus"] for x in segs[j]["items"]])), segs[j]["t1"] - segs[j]["t0"]))
        a, b = (j, k) if j < k else (k, j)
        segs[a] = {"items": segs[a]["items"] + segs[b]["items"], "t0": segs[a]["t0"], "t1": segs[b]["t1"], "cut": segs[a]["cut"],
                   "merged": (segs[a].get("merged") or 0) + 1 + (segs[b].get("merged") or 0)}
        del segs[b]
    k = 1                                           # neighbours left with the same target after a merge: one segment, no cut
    while k < len(segs):
        if iou(median_box([x["focus"] for x in segs[k - 1]["items"]]), median_box([x["focus"] for x in segs[k]["items"]])) > P(cfg, "iou_same"):
            segs[k - 1] = dict(segs[k - 1], items=segs[k - 1]["items"] + segs[k]["items"], t1=segs[k]["t1"],
                               merged=(segs[k - 1].get("merged") or 0) + (segs[k].get("merged") or 0))
            del segs[k]
        else: k += 1
    return segs


def seg_at(segs, t):
    for s in segs:
        if s["t0"] - 1e-6 <= t < s["t1"]: return s
    return segs[-1] if segs and t >= segs[-1]["t0"] else (segs[0] if segs else None)


# ------------------------------------------------------------------ pixel helpers (numpy; optional)
def bg_level(g):
    import numpy as np
    v = np.asarray(g)
    hist = np.bincount(v.ravel() // 4, minlength=64)
    return int(hist.argmax() * 4 + 2)


def column_profile(gray, box, thr=22):
    """Share of non-background pixels per source column inside box (grey uint8 array, full source size)."""
    import numpy as np
    x1, y1, x2, y2 = [int(v) for v in (box.x1, box.y1, box.x2, box.y2)]
    g = np.asarray(gray)[max(0, y1):y2, max(0, x1):x2].astype(np.int16)
    if g.size == 0: return []
    bg = bg_level(g)
    return [round(float(v), 4) for v in (np.abs(g - bg) > thr).mean(axis=0)]


def band_gap(gray, page, bands=6):
    """find_gap() on horizontal bands of the page (each ~1/6 of its height) -> the gap most bands agree on (>= 2 bands
    within 40 px; median), so an overlay or banner crossing the gap in one band does not hide it. -> (x1, x2) or None."""
    h = (page.y2 - page.y1) / bands; found = []
    for k in range(bands):
        b = Box(page.x1, page.y1 + k * h, page.x2, page.y1 + (k + 1) * h)
        g = find_gap(column_profile(gray, b), int(page.x1))
        if g: found.append(g)
    full = find_gap(column_profile(gray, page), int(page.x1))
    if full: found.append(full)
    best = []
    for g in found:
        cl = [o for o in found if abs(o[0] - g[0]) <= 40]
        if len(cl) > len(best) or (len(cl) == len(best) and best and g[0] < best[0][0]): best = cl
    if len(best) < 2: return None
    m = lambda v: sorted(v)[len(v) // 2]
    return m([g[0] for g in best]), m([g[1] for g in best])


def media_blocks(gray, col, thr=22, row_dense=0.4, min_h=100, min_w_frac=0.35):
    """Picture / video blocks inside a page column: runs of rows (>= min_h, gaps < 6 rows bridged; text lines have wider
    gaps) where >= row_dense of the column's inner width differs from the page background; x-extent from the columns
    that are dense over the run (>= min_w_frac of the column: a vertical video counts). -> [Box 'Media']."""
    import numpy as np
    x1, y1, x2, y2 = [int(v) for v in (col.x1, col.y1, col.x2, col.y2)]
    g = np.asarray(gray)[max(0, y1):y2, max(0, x1):x2].astype(np.int16)
    if g.shape[0] < min_h or g.shape[1] < 100: return []
    bg = bg_level(g); nb = np.abs(g - bg) > thr
    inner = nb[:, 8:-8]
    rows = inner.mean(axis=1) >= row_dense
    out, i, n = [], 0, len(rows)
    while i < n:
        if rows[i]:
            j = i
            while j < n and (rows[j] or (j + 6 < n and rows[j:j + 6].any())): j += 1   # bridge thin gaps (player bars)
            if j - i >= min_h:
                cd = nb[i:j].mean(axis=0) >= 0.5
                xs = np.where(cd)[0]
                if len(xs) and xs[-1] - xs[0] >= min_w_frac * g.shape[1]:
                    out.append(Box(x1 + int(xs[0]), y1 + i, x1 + int(xs[-1]) + 1, y1 + j, "Media"))
            i = j
        else: i += 1
    return out


def motion_share(gray_a, gray_b, box, thr=18):
    """Share of pixels inside box that changed between two frames (grey uint8 arrays of the same size)."""
    import numpy as np
    x1, y1, x2, y2 = [int(v) for v in (box.x1, box.y1, box.x2, box.y2)]
    a = np.asarray(gray_a)[max(0, y1):y2, max(0, x1):x2].astype(np.int16); b = np.asarray(gray_b)[max(0, y1):y2, max(0, x1):x2].astype(np.int16)
    if a.size == 0 or a.shape != b.shape: return 0.0
    return round(float((np.abs(a - b) > thr).mean()), 4)


def is_scroll(gray_a, gray_b, col, thr=18, frac=0.35):
    """Whole-column change spread over most of its height = the page scrolled (not a playing video)."""
    import numpy as np
    x1, y1, x2, y2 = [int(v) for v in (col.x1, col.y1, col.x2, col.y2)]
    a = np.asarray(gray_a)[y1:y2, x1:x2].astype(np.int16); b = np.asarray(gray_b)[y1:y2, x1:x2].astype(np.int16)
    if a.size == 0 or a.shape != b.shape: return False
    ch = np.abs(a - b) > thr
    return bool(ch.mean() > frac and (ch.mean(axis=1) > 0.05).mean() > 0.7)


def header_top(gray, col, top, max_px=220, gap_px=26, thr=22):
    """Top y of the text rows directly above a media block (author line + post text): walk up from `top` while rows hold
    content (>= 1 % non-background) with gaps < gap_px, at most max_px. -> y or None."""
    import numpy as np
    x1, x2 = int(col.x1) + 8, int(col.x2) - 8; y0 = max(0, int(top - max_px))
    g = np.asarray(gray)[y0:int(top), x1:x2].astype(np.int16)
    if g.shape[0] < 10: return None
    bg = bg_level(g); rows = (np.abs(g - bg) > thr).mean(axis=1) >= 0.01
    y, gap, top_seen = len(rows) - 1, 0, None
    while y >= 0 and rows[y]: y -= 1                               # the media's own frame line
    while y >= 0:
        if rows[y]: top_seen = y; gap = 0
        else:
            gap += 1
            if gap >= gap_px and top_seen is not None: break
            if gap >= 2 * gap_px: break
        y -= 1
    return y0 + top_seen if top_seen is not None else None


def pixel_layout(regions, cam, gray, gray_next, W, H, cfg=None):
    """Everything select() can use from pixels: column profiles of page-sized boxes, media blocks in their main column,
    motion shares per candidate (needs gray_next), scroll flag. -> (layout dict, motion dict)."""
    lay = {"profile": {}, "media": {}, "gap": {}}; mot = {}
    cont = _content(regions, cam)
    pages = [r for r in cont if is_page(r, W, H) or (r.label == "Image" and r.w >= 300 and r.h >= 0.6 * H)]
    for pg in pages:
        gp = band_gap(gray, pg)
        if gp: lay.setdefault("gap", {})[key(pg)] = gp
        col, how, sbx = post_column(pg, regions, W, None, cfg, gp)
        if True:
            mb = media_blocks(gray, col)
            if mb: lay["media"][key(col)] = mb
            if gray_next is not None:
                mot[key(col)] = motion_share(gray, gray_next, col)
                if is_scroll(gray, gray_next, col, frac=P(cfg, "scroll_frac")): mot["_scroll"] = True
                for b in mb: mot[key(b)] = motion_share(gray, gray_next, b)
    if gray_next is not None:
        for r in cont:
            if r.label in ("Video", "Image") and r.w >= 120: mot[key(r)] = motion_share(gray, gray_next, r)
    import numpy as np
    g = np.asarray(gray)
    for r in cont:                                   # flat boxes (blank panel, empty canvas): never a target
        a = g[max(0, int(r.y1)):int(r.y2), max(0, int(r.x1)):int(r.x2)]
        if a.size and float(a.std()) < 6.0: lay.setdefault("blank", []).append(key(r))
    return lay, mot
