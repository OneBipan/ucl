#!/usr/bin/env python3
"""Output QA on a rendered clip, independent of the renderer's own report (engine venv: numpy, cv2, engine faces.py).

Checks (each PASS / REVIEW / FAIL with evidence):
  face_in_cam     live face found inside the top cam panel on >= 60 % of 8 sampled frames (campaign 'featured')   FAIL
  no_black_gap    no near-black full-width band >= 8 rows on any sampled frame                                    FAIL
  window_edges    router targets inside the window the clip really shows at that moment (rendered segments, output
                  clock; moments the edit cut out are not checked); lower-panel edge strips not cutting dense
                  detail (gradient energy at the 6-px edge vs the panel's inner median)                           REVIEW
  edge_band       no flat band >= 3 px at an edge of the cam panel (top / sides / seam; progress-bar rows skipped), no
                  pad band (level != the page background) at an edge of the lower panel, no foreign strip (another
                  picture, e.g. the cam) 3-12 px wide at the lower panel's side edges                                REVIEW
  caption_layer   planned caption words == the words of the planned beats (same text, same order); every exact
                  money amount of the moment is in the captions                                                     FAIL
  face_in_window  a live face (moving between samples) in the lower window on >= 2 frames; still pictures ignored   REVIEW
  cut_edges       clip starts at a sentence start and ends at a sentence end (punctuation or >= 0.3 s pause)       REVIEW
  ending          spec cuts.ending on: PASS only when the last word ends a sentence (not dangling), a tail >= min_tail_s
                  follows it, the cut is >= guard_s before the next word (no bleed), the audio fade was applied (and,
                  measured, the clip really fades; the tail is not at speech level unless a reaction was kept)      REVIEW
                  cuts.ending off: last word a conjunction / filler, or no sentence-final punctuation while speech
                  goes on < 1.0 s after the cut: "unfinished ending"                                                REVIEW
  content_centered lower-panel page content centred: |left - right margin| <= max(12 px, 2 % width), nothing touching a
                  side edge, no divider line / sidebar sliver between the content and a side (frames without a page
                  in the lower panel skipped)                                                                         REVIEW
  zoom            the window scale in the plan matches the spec (fit_content <= framing.zoom.max; none = 1.0)      FAIL
                  per window segment (zoom-to-focus): evidence scale / target kind / box per segment; a playing-video
                  target cut at an edge, or the sidebar inside the window while the target ends before it -> REVIEW
  text_placement  captions / title placement report (bulk/spec_apply.py): a band over a face or the focus target,
                  or the title over the captions -> REVIEW
  title_text      the drawn hook title vs the title gate (bulk/titles.py, spec title.rules): generic / empty / too long /
                  emoji / a name or number not said or shown / content words not supported by the spoken words + the
                  screen OCR (title band masked) + meta title_evidence -> REVIEW. No title drawn -> SKIPPED (with why)
  caption_ocr     (conditional: EDL renderer=repo with captions) caption band OCR at cue midpoints vs the EDL cue text  REVIEW
  edge_text       (conditional: EDL renderer=repo, facecam_screen) no text line cut by the cam / window crop edge left in
                  view (source picture measured at the crop rects the EDL draws, 12 frames)                           REVIEW
EDL hooks (docs/EDL.md, only for clips the repo renderer made): caption_layer also FAILs when the EDL cue words differ from
the planned caption words; the verdict step settles an engine freeze REVIEW only inside freezes the EDL declares.
Switched-off elements (spec captions.enabled / title.enabled / overlays.enabled false) make their checks SKIPPED with
the reason, never PASS: caption_layer, title_text, text_placement parts; the verdict step marks the engine OCR caption
check SKIPPED the same way (not_applicable()).
Overall = worst of these and the engine verification (verify.py). Also writes <clip>.phone.jpg (one still, 540 px wide).
QA policy (spec qa.checks): "required" (default) or "advisory". Advisory turns a FAIL into REVIEW (never PASS) and the
check is listed under "advisory"; face_in_cam, no_black_gap, caption_layer, screen_text are always required.

usage: python -m bulk.qa_output <engine_dir> <clip.mp4> <clip.plan.json> <framing.json> <words_local.json> <meta.json> <out.json>
         [--spec spec.json]
"""
import json, os, re, subprocess, sys
try:
    from . import qa_registry as QR
except ImportError:                      # loaded as a plain file: the registry sits next to it
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import qa_registry as QR

RANK = {"PASS": 0, "SKIPPED": 0, "REVIEW": 1, "FAIL": 2, "UNAVAILABLE": 1}
LOCKED_REQUIRED = QR.LOCKED_REQUIRED                                               # bulk/qa_registry.py (one list)
FILLERS = {"and", "but", "so", "because", "like", "or", "the", "a", "to"}


def frames(mp4, n=8):
    import cv2, numpy as np
    d = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", mp4], capture_output=True, text=True).stdout or 0)
    out = []
    for i in range(n):
        t = d * (i + 0.5) / n
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", mp4, "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True).stdout
        im = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR) if raw else None
        if im is not None: out.append((round(t, 2), im))
    return out, d


def c(id_, status, **ev): return {"id": id_, "status": status, "evidence": ev}


def face_in_cam(F, seam):
    import faces as FD
    if not seam: return c("face_in_cam", "REVIEW", why="no cam panel in this layout (not a facecam clip)")
    hits = [t for t, im in F if FD.detect(im[:seam], min_size=40)]
    share = len(hits) / max(1, len(F))
    return c("face_in_cam", "PASS" if share >= 0.6 else "FAIL", share=round(share, 2), frames=len(F), seam=seam)


STATIC_CORR, STATIC_MAD = 0.97, 6.0      # a face whose pixels re-appear unchanged in another sampled frame is a still picture


def _static_face(F, i, seam, box):
    """True when this face's crop (padded 25 %) shows up near-identical (normalised correlation >= STATIC_CORR and mean
    abs diff <= STATIC_MAD), anywhere in the window panel of another sampled frame: a photo in a post, possibly scrolled.
    A live face (the creator's cam shown twice, a guest cam, a person on a call) changes between samples seconds apart."""
    import cv2, numpy as np
    g = cv2.cvtColor(F[i][1][seam:], cv2.COLOR_BGR2GRAY)
    x, y, w, h = box[:4]; px, py = w // 4, h // 4
    x0, y0, x1, y1 = max(0, x - px), max(0, y - py), min(g.shape[1], x + w + px), min(g.shape[0], y + h + py)
    crop = g[y0:y1, x0:x1]
    if crop.size == 0 or crop.std() < 8: return False                   # flat crop: correlation means nothing -> not proven
    for j, (_, im) in enumerate(F):
        if j == i: continue
        q = cv2.cvtColor(im[seam:], cv2.COLOR_BGR2GRAY)
        if q.shape[0] < crop.shape[0] or q.shape[1] < crop.shape[1]: continue
        _, best, _, (lx, ly) = cv2.minMaxLoc(cv2.matchTemplate(q, crop, cv2.TM_CCOEFF_NORMED))
        if best < STATIC_CORR: continue
        mad = float(np.abs(q[ly:ly + crop.shape[0], lx:lx + crop.shape[1]].astype(np.float32) - crop.astype(np.float32)).mean())
        if mad <= STATIC_MAD: return True
    return False


def media_locator(P, rec, seam, out_h=1920):
    """-> f(t_out, (x, y, w, h) in lower-panel pixels) = 'Video' / 'Image' when the face sits inside a picture box of the page
    (ScreenParser, recorded per sampled still by bulk/render_bridge.py), else None. Never for a face inside the router's cam
    crop. Returns None (no exclusion at all) when the plan or the framing record lacks what the mapping needs."""
    media = (rec or {}).get("media") or []
    vid = (P.get("video") or [{}])[0]; panel = ((vid.get("layout") or {}).get("panel") or {}); win = panel.get("win") or {}
    clips = vid.get("clips") or []
    if not (media and win.get("w") and win.get("h") and clips and seam): return None
    keys = sorted(panel.get("keys") or [])
    sx, sy = win["w"] / 1080.0, win["h"] / float(out_h - seam)
    so = win.get("segs_out") or []
    cw, ch = ((rec.get("cam_crop") or [0, 0]) + [0, 0])[:2]
    cams = [(a, e, x, y) for a, e, x, y in (rec.get("cam_pos") or [])]
    times = sorted({m["t"] for m in media})

    def src_t(t):
        for k in clips:
            if k["at"] - 0.05 <= t <= k["at"] + (k["out"] - k["in"]) + 0.05: return k["in"] + t - k["at"]
        return None

    def win_xy(t, keys=keys):
        if not keys: return win.get("x", 0), win.get("y", 0)
        if t <= keys[0][0]: return keys[0][1], keys[0][2]
        for (t0, x0, y0), (t1, x1, y1) in zip(keys, keys[1:]):
            if t0 <= t <= t1:
                f = (t - t0) / max(1e-6, t1 - t0); return x0 + f * (x1 - x0), y0 + f * (y1 - y0)
        return keys[-1][1], keys[-1][2]

    def at(t, box):
        st = src_t(t)
        if st is None: return None
        near = min(times, key=lambda u: abs(u - st))
        if abs(near - st) > 2.0: return None                               # no page sample close enough in time
        x, y, w, h = box[:4]
        sg = next((g for g in so if g["t0"] - 1e-3 <= t < g["t1"]), so[-1] if so else None)
        ox = oy = 0.0
        if sg and sg.get("fit"):                                            # fit inside: uniform scale, centred
            wx, wy = win_xy(t, sorted(sg.get("keys") or [])); ssx = ssy = 1.0 / float(sg["fit"]["s"])
            ox, oy = float(sg["fit"].get("ox", 0)), float(sg["fit"].get("oy", 0))
        elif sg:                                                            # zoom-to-focus: this segment's crop and scale
            wx, wy = win_xy(t, sorted(sg.get("keys") or [])); ssx, ssy = sg["w"] / 1080.0, sg["h"] / float(out_h - seam)
        else: (wx, wy), ssx, ssy = win_xy(t), sx, sy
        X, Y, FW, FH = wx + (x + w / 2 - ox) * ssx, wy + (y + h / 2 - oy) * ssy, w * ssx, h * ssy
        if any(cx <= X <= cx + cw and cy <= Y <= cy + ch for a, e, cx, cy in cams if a - 1 <= st <= e + 1): return None
        inside = lambda m: m["box"][0] <= X <= m["box"][2] and m["box"][1] <= Y <= m["box"][3]
        here = [m for m in media if m["t"] == near and inside(m)]
        if any(m["label"] == "Window" for m in here): return None          # a call / app window: its faces always count
        for m in here:
            x1, y1, x2, y2 = m["box"]
            if m["label"] in ("Image", "Video") and (x2 - x1) > 1.3 * FW and (y2 - y1) > 1.3 * FH: return m["label"]
        return None
    return at


def face_in_window(F, seam, detect=None, in_media=None):
    """A LIVE face inside the lower window on 2+ frames: the creator's cam shown twice, or a guest -> REVIEW (never silent).
    Not counted: faces in still pictures (pixels re-appear unchanged in another sample; run 50645884319) and faces inside a
    photo or video player of the page (ScreenParser Image/Video box; run 51077733116: c1-c3 were people in post videos).
    A face outside every page media box, or inside the router's cam crop, still counts."""
    if detect is None:
        import faces as FD
        detect = FD.detect
    if not seam: return c("face_in_window", "PASS", why="no split layout")
    live, still, media, faces = [], [], [], []
    for i, (t, im) in enumerate(F):
        fs = detect(im[seam:], min_size=60)
        if not fs: continue
        kinds = []
        for b in fs:
            m = None
            try: m = in_media(t, b) if in_media else None
            except Exception: m = None
            k = ("media_" + m.lower()) if m else ("still" if _static_face(F, i, seam, b) else "live")
            kinds.append(k); faces.append({"t": t, "box": [int(v) for v in b[:4]], "kind": k})
        if "live" in kinds: live.append(t)
        elif any(k.startswith("media") for k in kinds): media.append(t)
        else: still.append(t)
    return c("face_in_window", "REVIEW" if len(live) >= 2 else "PASS", frames=live, still_picture_frames=still,
             media_frames=media, media_check="on" if in_media else "off (no page boxes)", faces=faces[:24])


def black_gap(F):
    import numpy as np
    worst = 0; where = None
    for t, im in F:
        g = im.mean(2); rows = (g.mean(1) < 6) & (g.std(1) < 3)          # true black pad, not a dark app bar
        run = best = 0
        for i, r in enumerate(rows):
            run = run + 1 if r else 0
            if run > best: best = run; at = i - run + 1
        if best > worst: worst, where = best, (t, int(at))
    return c("no_black_gap", "FAIL" if worst >= 8 else "PASS", longest_black_band_rows=worst, at=where)


def _out_times(P, t_src):
    """Source-clock time (framing samples, plan clip in/out) -> every output time it is shown at ([] = cut out by the edit)."""
    clips = ((P or {}).get("video") or [{}])[0].get("clips") or []
    return [round(k["at"] + t_src - k["in"], 3) for k in clips if k["in"] - 1e-3 <= t_src <= k["out"] + 1e-3]


def _seg_crop(segs, t):
    """Rendered window segment at output time t (panel.win.segs_out) -> (x, y, w, h, segment) with the eased position."""
    sg = next((g for g in segs if g["t0"] - 1e-3 <= t < g["t1"]), segs[-1] if segs and t >= segs[-1]["t0"] else (segs[0] if segs else None))
    if sg is None: return None
    ks = sorted(sg.get("keys") or [])
    if not ks: return None
    if t <= ks[0][0]: x, y = ks[0][1], ks[0][2]
    elif t >= ks[-1][0]: x, y = ks[-1][1], ks[-1][2]
    else:
        for (t0, x0, y0), (t1, x1, y1) in zip(ks, ks[1:]):
            if t0 <= t <= t1:
                f = (t - t0) / max(1e-6, t1 - t0); x, y = x0 + f * (x1 - x0), y0 + f * (y1 - y0); break
    return x, y, sg["w"], sg["h"], sg


def window_edges(F, seam, rec, P=None):
    """Router targets whole in the window + no dense detail cut at the lower panel's side edges.
    Zoom-to-focus: each target sample (source clock t_src, as framing.json records it) is checked against the window the
    clip REALLY shows at every output time that source moment appears (plan clips -> output clock -> rendered segment
    panel.win.segs_out, its eased position): run 51326272201 c6 'target at t=56.33' was a source-clock time on a
    43 s clip, and the router's own crop can differ from the rendered one when segments_out merges a short piece. A
    target moment the edit cut out is not on screen (listed under not_shown). Without a plan: the router's crop."""
    issues, not_shown = [], []
    so = ((((P or {}).get("video") or [{}])[0].get("layout") or {}).get("panel") or {}).get("win", {}).get("segs_out") or []
    if rec and rec.get("used") == "router":
        ww, wh = rec["window"]; Pk = []
        for s in rec["shots"]: Pk += [(k["t"], k["x"], k["y"]) for k in s.get("path") or []]
        Pk.sort()
        for tg in rec.get("targets") or []:
            x1, y1, x2, y2 = tg["box"]
            strict_y = tg.get("label") in ("Video", "Media")
            if tg.get("crop"):                                   # zoom-to-focus
                outs = _out_times(P, tg["t"]) if (so and P) else None
                if outs == []: not_shown.append(tg["t"]); continue
                crops = [(to, _seg_crop(so, to)) for to in outs] if outs else [(None, tuple(tg["crop"]) + (None,))]
                for to, cr in crops:
                    if cr is None: continue
                    cx, cy, cw_, ch_ = cr[:4]
                    if x1 < cx - 4 or x2 > cx + cw_ + 4 or (strict_y and (y1 < cy - 4 or y2 > cy + ch_ + 4)):
                        when = f"t_src={tg['t']}" + (f" (out {to:.2f} s)" if to is not None else "")
                        issues.append(f"{when}: target {tg['label']} {x1},{y1}-{x2},{y2} outside crop {int(cx)},{int(cy)} {cw_}x{ch_}")
                continue
            k = min(Pk, key=lambda k: abs(k[0] - tg["t"])) if Pk else None
            tol = 0.05 * ww if tg.get("label") not in ("Panel", "Screen") else 10 ** 9   # same 5 % rule as the router
            if k and x2 - x1 <= ww + tol and (x1 < k[1] - 4 - tol / 2 or x2 > k[1] + ww + 4 + tol / 2):
                issues.append(f"t={tg['t']}: target {tg['label']} {x1}-{x2} outside window {k[1]}-{k[1] + ww}")
    edge = []
    if F: import numpy as np
    for t, im in F:
        p = im[seam:] if seam else im
        g = np.abs(np.diff(p.mean(2), axis=1))
        if g.shape[1] < 40: continue
        inner = float(np.median(g[:, 20:-20].mean(0))) + 1e-3
        l, r = float(g[:, :6].mean()), float(g[:, -6:].mean())
        edge.append(round(max(l, r) / inner, 2))
    hot = [e for e in edge if e > 6]
    if len(hot) >= max(2, len(edge) // 2): issues.append(f"dense detail cut at a panel edge in {len(hot)}/{len(edge)} frames (ratio {max(hot)})")
    ev = {"issues": issues, "edge_ratio": edge, "checked_on": "rendered segments (output clock)" if (so and P) else "router crops"}
    if not_shown: ev["not_shown"] = not_shown[:12]
    return c("window_edges", "REVIEW" if issues else "PASS", **ev)


EDGE_BAND_PX = 3          # a uniform band this thick at an output edge or the cam / content seam -> REVIEW
UNI_STD, UNI_STEP = 4.0, 12.0


def _uniform_run(lines, std_max=UNI_STD):
    """lines: iterable of 1-D arrays from the edge inward -> (count of leading uniform lines, their mean level)."""
    n, lv = 0, []
    for v in lines:
        if float(v.std()) >= std_max: break
        n += 1; lv.append(float(v.mean()))
    return n, (sum(lv) / len(lv) if lv else None)


def edge_band(F, seam, P=None):
    """Flat pad / foreign bands at the edges of the output's panels (run 51326272201: 7-10 rows of page white at the top
    of the cam panel in c3, c4, c5; 3 px of the cam in the lower panel's left edge in c4).
      cam panel (rows 0..seam): a uniform band (row / column std < 4) >= 3 px at its top, left, right or bottom (seam)
        edge. A real camera picture has no flat full-width row; the engine progress bar rows (seam-6..seam) are skipped
        when the plan draws one.
      lower panel: a uniform band >= 3 px at its top (seam), bottom, left or right edge whose level differs from the
        panel's background level (its most common grey) by > 12 (a pad / bar / border, not page background running to
        the edge), and a foreign strip: 3..12 px
        at the left / right edge, over >= 120 rows, whose pixels step sharply (> 40 mean abs diff) from the panel next to
        it while being continuous among themselves (another picture, e.g. the cam, cut into the window).
    -> REVIEW with every band found (frame time, panel, edge, px)."""
    import numpy as np
    if not F: return c("edge_band", "SKIPPED", why="no frames")
    bar = any(g.get("id") == "progress_bar" for g in ((P or {}).get("graphics") or [])) if P else True
    found = []
    for t, im in F:
        g = im.astype(np.float32).mean(2); Hh, Ww = g.shape
        panels = [("cam", 0, seam), ("window", seam, Hh)] if seam else [("frame", 0, Hh)]
        for name, a, b in panels:
            if b - a < 20: continue
            p = g[a:b]
            if name == "cam" and bar: p_bot = p[:max(1, p.shape[0] - 6)]
            else: p_bot = p
            sides = {"top": (p[i] for i in range(min(40, p.shape[0]))),
                     "bottom": (p_bot[-1 - i] for i in range(min(40, p_bot.shape[0]))),
                     "left": (p[:, i] for i in range(min(40, Ww))),
                     "right": (p[:, -1 - i] for i in range(min(40, Ww)))}
            bg = None
            if name != "cam":                                   # the page's own background level (most common grey)
                hist = np.bincount((p[::4, ::4].astype(np.int32) // 4).ravel(), minlength=64); bg = float(hist.argmax() * 4 + 2)
            for side, lines in sides.items():
                n, lvl = _uniform_run(lines)
                if n < EDGE_BAND_PX: continue
                if name != "cam" and abs(lvl - bg) <= UNI_STEP: continue   # page background running to the edge: content
                found.append({"t": t, "panel": name, "edge": side, "px": n if n < 40 else ">=40", "level": round(lvl, 1)})
            if name in ("window", "frame"):                     # foreign strip at the side edges
                for side in ("left", "right"):
                    cols = p if side == "left" else p[:, ::-1]
                    for k in range(EDGE_BAND_PX, 13):
                        step = np.abs(cols[:, k - 1] - cols[:, k])
                        inner = np.abs(cols[:, 1:k] - cols[:, :k - 1]).max(axis=1)   # every column of the strip alike (no soft ramp)
                        rows = (step > 40) & (inner < 0.5 * step)
                        if rows.sum() < 120: continue
                        if float(cols[rows, :k].std()) <= 8: continue          # a flat margin / border line, not a picture
                        if bg is not None and abs(float(cols[rows, :k].mean()) - bg) <= 2 * UNI_STEP: continue   # page margin left of a video
                        sm = np.convolve(rows.astype(np.float32), np.ones(31) / 31, mode="same")
                        if (sm > 0.6).sum() >= 120:
                            found.append({"t": t, "panel": name, "edge": side, "px": k, "kind": "foreign_strip", "rows": int(rows.sum())}); break
    return c("edge_band", "REVIEW" if found else "PASS", bands=found[:24], min_px=EDGE_BAND_PX, progress_bar_rows_skipped=bool(seam and bar))


CENTER_TOL_PX, CENTER_TOL_FRAC = 12, 0.02      # |left margin - right margin| above max(12 px, 2 % of the width) -> REVIEW
CENTER_TOUCH_PX = 3                            # content within this of a side edge = touching it
CENTER_EDGE_ZONE = 0.12                        # a page line / foreign content this close to a side (share of width) is reported


def _runs(mask):
    out, i, n = [], 0, len(mask)
    while i < n:
        if mask[i]:
            j = i
            while j < n and mask[j]: j += 1
            out.append((i, j)); i = j
        else: i += 1
    return out


def centre_frame(p, thr=22, line_thr=4, bridge_px=24, min_share=0.01, flat_min=0.35):
    """One lower panel (grey float array, rows x cols, title / caption rows already removed) -> measurement dict or None
    when the panel is no page (page background < flat_min of the pixels: a full-screen video, a chart, a fit-inside
    blurred fill: nothing to centre). Content = the main run of columns whose share of rows differing from the page
    background by > thr is >= min_share (empty gaps < bridge_px bridged; the run with the most content wins);
    page lines = runs <= 6 px wide where >= 50 % of the rows differ by > line_thr with page background on both sides
    (a column divider, a sidebar card border); other content runs outside the main run = foreign (a sidebar sliver, a
    neighbour column)."""
    import numpy as np
    Hh, Ww = p.shape
    hist = np.bincount((p[::2, ::2].astype(np.int32) // 4).ravel(), minlength=64); bg = float(hist.argmax() * 4 + 2)
    d = np.abs(p - bg)
    flat = float((d <= 6).mean())
    if flat < flat_min: return None
    dense = (d > thr).mean(axis=0); light = (d > line_thr).mean(axis=0)
    lines = []
    for a, b in _runs(list(light >= 0.5)):
        if b - a > 6: continue
        L = dense[max(0, a - 12):max(0, a - 3)]; R = dense[min(Ww, b + 3):min(Ww, b + 12)]
        if (L.mean() if L.size else 0) <= 0.12 and (R.mean() if R.size else 0) <= 0.12: lines.append((a, b))
    isl = np.zeros(Ww, bool)
    for a, b in lines: isl[a:b] = True
    has = (dense >= min_share) & ~isl
    runs = []
    for a, b in _runs(list(has)):
        if runs and a - runs[-1][1] < bridge_px and not isl[runs[-1][1]:a].any(): runs[-1] = (runs[-1][0], b)
        else: runs.append((a, b))
    if not runs: return None
    mass = [float(dense[a:b].sum()) for a, b in runs]
    k = int(np.argmax(mass)); a, b = runs[k]
    left, right = int(a), int(Ww - b)
    outside_lines = [[int(x), int(y)] for x, y in lines if y <= a or x >= b]
    foreign = [[int(x), int(y)] for i, (x, y) in enumerate(runs) if i != k]
    return {"bg": round(bg, 1), "flat": round(flat, 3), "content": [int(a), int(b)], "left": left, "right": right,
            "lines": outside_lines, "foreign": foreign}


def is_chart(p, min_lines=4, min_labels=8):
    """A price chart, not a page (run 51808525751 c5: a TradingView chart on a white background read as a page; its cursor
    / crosshair lines were taken for dividers and the chart's own left part for a 'sidebar sliver'). True only when BOTH:
      - >= min_lines thin (<= 5 px) horizontal lines run across >= 60 % of the panel and end at the same x (+-12 px):
        price levels / grid lines stopping at the price axis; and
      - right of that x (the next 36 px) a strip of >= min_labels short label rows at a regular pitch (70 % of the gaps within
        +-25 % of the median, median 14..70 px): the axis labels.
    A page's separators end at the column edge with no labelled axis behind them, so pages keep being measured."""
    import numpy as np
    Hh, Ww = p.shape
    hist = np.bincount((p[::2, ::2].astype(np.int32) // 4).ravel(), minlength=64); bg = float(hist.argmax() * 4 + 2)
    d = np.abs(p - bg); ink = d > 4
    full = ink.mean(axis=1) > 0.6; ends = []
    i = 0
    while i < Hh:
        if not full[i]: i += 1; continue
        j = i
        while j < Hh and full[j]: j += 1
        if j - i <= 5:
            r = ink[i:j].any(axis=0)
            gaps = np.where(~r[int(0.3 * Ww):])[0]          # the line's right end: its first break after 30 % of the width
            ends.append(int(0.3 * Ww) + int(gaps[0]) if gaps.size else Ww)
        i = j
    if len(ends) < min_lines: return False
    xe = int(np.median(ends))
    if sum(1 for e in ends if abs(e - xe) <= 12) < 0.6 * len(ends) or xe > Ww - 20: return False
    strip = d[:, xe + 2:min(Ww, xe + 38)] > 40               # the labels start at the axis line (a sidebar may follow)
    if strip.shape[1] < 16: return False
    rows = strip.mean(axis=1) > 0.05; cen = []; i = 0
    while i < Hh:
        if not rows[i]: i += 1; continue
        j = i
        while j < Hh and rows[j]: j += 1
        if 3 <= j - i <= 24: cen.append((i + j) / 2.0)
        i = j
    if len(cen) < min_labels: return False
    gp = np.diff(cen); med = float(np.median(gp))
    return 14 <= med <= 70 and float((np.abs(gp - med) <= 0.25 * med).mean()) >= 0.7


def content_centered(F, seam, P=None, rec=None, mask_rows=()):
    """Owner 2026-12-23 (run 51380791886 c6): the lower panel's content must be centred with equal margins, nothing beyond
    the margin (no sidebar, no divider, no empty page), nothing touching an edge. Per sampled frame (centre_frame), on
    the lower panel's rows minus title / caption bands (mask_rows, output px):
      - |left margin - right margin| > max(CENTER_TOL_PX, CENTER_TOL_FRAC x width) -> 'off-centre'
      - content within CENTER_TOUCH_PX of the left / right edge -> 'touches left / right edge'
      - a page line (divider / card border) between the content and a side, within CENTER_EDGE_ZONE of it -> 'divider'
      - other content between the main content and a side within CENTER_EDGE_ZONE of it (a sidebar sliver, a
        neighbour column) -> 'sliver'
    Frames whose lower panel is no page (full-screen video, fit-inside blurred fill, a dark chart: flat background share;
    a light price chart: is_chart) are skipped. REVIEW when
    >= 2 checked frames (or every checked frame, when fewer than 2) show an issue; SKIPPED with why when no frame is a page.
    Vertical margins are not measured (a page column runs on above / below the crop by design)."""
    import numpy as np
    if not F: return c("content_centered", "SKIPPED", why="no frames")
    per, bad, checked = [], 0, 0
    for t, im in F:
        g = im.astype(np.float32).mean(2)
        a0 = (seam or 0) + 8; p = g[a0:g.shape[0] - 8]
        keep = np.ones(p.shape[0], bool)
        for y1, y2 in mask_rows or ():
            keep[max(0, int(y1) - a0):max(0, int(y2) - a0)] = False
        p = p[keep]
        if p.shape[0] < 100: continue
        m = centre_frame(p)
        if m is None: per.append({"t": t, "page": False}); continue
        if is_chart(p): per.append({"t": t, "page": False, "chart": True}); continue      # a light price chart: no page to centre
        checked += 1; Ww = p.shape[1]; zone = CENTER_EDGE_ZONE * Ww; tol = max(CENTER_TOL_PX, CENTER_TOL_FRAC * Ww)
        issues = []
        if abs(m["left"] - m["right"]) > tol: issues.append(f"off-centre: margins {m['left']} / {m['right']} px (tol {tol:.0f})")
        if m["left"] <= CENTER_TOUCH_PX: issues.append("content touches the left edge")
        if m["right"] <= CENTER_TOUCH_PX: issues.append("content touches the right edge")
        for x, y in m["lines"]:
            side = "left" if y <= m["content"][0] else "right"
            if (side == "left" and x < zone) or (side == "right" and Ww - y < zone): issues.append(f"divider / border line at the {side} side x{x}-{y}")
        for x, y in m["foreign"]:
            side = "left" if y <= m["content"][0] else "right"
            if (side == "left" and x < zone) or (side == "right" and Ww - y < zone): issues.append(f"foreign content (sidebar / neighbour sliver) at the {side} side x{x}-{y}")
        if issues: bad += 1
        per.append(dict(m, t=t, page=True, issues=issues))
    if not checked: return c("content_centered", "SKIPPED", why="no sampled frame shows a page in the lower panel (video / fill / chart)", frames=per[:8])
    review = bad >= 2 or (checked < 2 and bad == checked)
    return c("content_centered", "REVIEW" if review else "PASS", frames_checked=checked, frames_with_issues=bad,
             tol_px=round(max(CENTER_TOL_PX, CENTER_TOL_FRAC * (F[0][1].shape[1])), 1), frames=per[:8])


def _title_rows(fr, clip_name):
    """Output rows of the title / caption bands (placement report) so content_centered does not measure the overlay."""
    rep = next((r for r in ((fr or {}).get("spec_applied") or []) if r.get("clip") == clip_name), None)
    out = []
    for k in ("captions", "title"):
        b = (((rep or {}).get("placement") or {}).get(k) or {}).get("band")
        if b and len(b) == 2: out.append((int(b[0]), int(b[1])))
    return out


def _n(w): return re.sub(r"[^a-z0-9$%]", "", w.lower())


def captions_off(spec):
    """-> reason text when the spec switched speech captions off, else ''."""
    if not spec: return ""
    if not ((spec.get("overlays") or {}).get("enabled", True)): return "overlays.enabled=false (spec): no captions drawn"
    if not ((spec.get("captions") or {}).get("enabled", True)): return "captions.enabled=false (spec): no captions drawn"
    return ""


def caption_layer(P, words, meta, spec=None, edl=None):
    off = captions_off(spec)
    if not P.get("captions") and off:
        # 'captions_exact' = shown captions must match the speech: not applicable when none are shown. Only a campaign that
        # REQUIRES captions ('captions_required' in compliance render_checks) turns captions-off into REVIEW.
        need = "captions_required" in ((meta.get("compliance") or {}).get("render_checks") or [])
        return c("caption_layer", "REVIEW" if need else "SKIPPED", why=off + ("; campaign compliance requires captions" if need else "; not applicable"))
    cap = [w["w"] for w in ((P.get("captions") or {}).get("words") or []) if isinstance(w, dict)]
    beats = (P.get("director") or {}).get("beats") or []
    said = [w["w"] for b in beats for w in words if b["s"] - 0.05 <= w["s"] and w["e"] <= b["e"] + 0.05]
    import difflib
    a, b = [_n(x) for x in cap if _n(x)], [_n(x) for x in said if _n(x)]
    ratio = difflib.SequenceMatcher(None, a, b).ratio() if a and b else 0.0
    capj = " ".join(cap).replace(" ", "")
    money = list((meta.get("compliance") or {}).get("money_exact") or [])
    missing = [m for m in money if re.sub(r"[^0-9]", "", m) and re.sub(r"[^0-9]", "", m) not in re.sub(r"[^0-9]", "", capj)]
    in_clip = [m for m in missing if m in " ".join(said)]           # only amounts actually said inside the planned beats
    st = "FAIL" if ratio < 0.9 or in_clip else "PASS"
    ev = dict(words_planned=len(a), words_in_beats=len(b), match=round(ratio, 3), money_missing=in_clip)
    if edl and edl.get("renderer") == "repo" and (edl.get("captions") or {}).get("enabled"):
        # the repo renderer draws exactly the EDL cues: they must carry the planned caption words (extra condition, never a pass)
        drawn = [_n(x) for q in edl["captions"].get("cues") or [] for x in str(q.get("text", "")).split() if _n(x)]
        er = difflib.SequenceMatcher(None, a, drawn).ratio() if a and drawn else 0.0
        ev.update(edl_cue_words=len(drawn), edl_match=round(er, 3))
        if er < 0.9: st = "FAIL"
    return c("caption_layer", st, **ev)


def cut_edges(P, words):
    beats = (P.get("director") or {}).get("beats") or []
    if not beats or not words: return c("cut_edges", "REVIEW", why="no beats/words")
    s0, e1 = beats[0]["s"], beats[-1]["e"]
    inside = [w for w in words if s0 - 0.05 <= w["s"] and w["e"] <= e1 + 0.05]
    if not inside: return c("cut_edges", "REVIEW", why="no words inside the clip")
    prev = [w for w in words if w["e"] <= inside[0]["s"] + 1e-3]; nxt = [w for w in words if w["s"] >= inside[-1]["e"] - 1e-3 and w is not inside[-1]]
    start_ok = not prev or re.search(r"[.!?]$", prev[-1]["w"]) or inside[0]["s"] - prev[-1]["e"] >= 0.3
    end_ok = re.search(r"[.!?]$", inside[-1]["w"]) or not nxt or nxt[0]["s"] - inside[-1]["e"] >= 0.3
    return c("cut_edges", "PASS" if start_ok and end_ok else "REVIEW", start_ok=bool(start_ok), end_ok=bool(end_ok),
             first=inside[0]["w"], last=inside[-1]["w"])


def ending(P, words, spec=None, fr_end=None, audio=None, meta=None):
    """Spec cuts.ending on (bulk/endings.py): PASS only when ALL hold, else REVIEW with every reason (never FAIL):
      sentence  the last word ends a sentence: sentence-final punctuation or a pause >= sentence_gap_s (or no more speech),
                and it is not a dangling word / phrase of the lexicon (a conjunction / preposition / filler with an ASR
                full stop, e.g. 'into.', is still dangling)
      tail      the cut is >= min_tail_s after the last word
      bleed     the cut is >= guard_s before the next word and inside no word
      fade      the renderer added the audio fade (framing.json spec_applied[].ending, filters.afade) and, when the audio
                was measured, the last 30 ms are >= 12 dB below the level before the fade (or below -45 dBFS)
      tail sound  measured: the tail is not at speech level (median of the clip's speech - 6 dB) unless the plan kept a
                reaction there (meta length_fix.ending.reaction)
    Evidence: times, levels, word class only (no transcript text: verdict.json is public).
    Spec cuts.ending off: the earlier check (unfinished last word / speech goes on < 1.0 s after the cut)."""
    beats = (P.get("director") or {}).get("beats") or []
    if not beats or not words: return c("ending", "SKIPPED", why="no beats/words (cut_edges reports this)")
    s0, e1 = beats[0]["s"], beats[-1]["e"]
    ws = sorted(words, key=lambda w: w["s"])
    inside = [w for w in ws if s0 - 0.05 <= w["s"] and w["e"] <= e1 + 0.05]
    if not inside: return c("ending", "SKIPPED", why="no words inside the clip")
    last = inside[-1]; nxt = next((w for w in ws if w["s"] >= last["e"] - 1e-3 and w is not last), None)
    gap = round(nxt["s"] - e1, 2) if nxt else None
    from . import endings as EN
    EP = EN.params(spec)
    if not (spec and EP.get("enabled")):
        bare = re.sub(r"[^a-z']", "", last["w"].lower())
        conj = bare in FILLERS; nopunct = not re.search(r"[.!?][\"')\]]*$", last["w"].strip())
        bad = conj or (nopunct and gap is not None and gap < 1.0)
        why = ("last word is a conjunction/filler" if conj else "no sentence-final punctuation and speech goes on") if bad else ""
        return c("ending", "REVIEW" if bad else "PASS", last=last["w"], next_speech_after_cut_s=gap, mode="legacy (cuts.ending off)",
                 why=("unfinished ending: " + why) if bad else "")
    lex = EN.lexicon((spec or {}).get("campaign") or "_default")
    i = ws.index(last); why = []
    wgap = round(nxt["s"] - last["e"], 3) if nxt else None
    punct = bool(EN.END_PUNCT.search(last["w"].strip()))
    dg = EN.dangling(ws, i, lex)
    complete = (punct or wgap is None or wgap >= EP["sentence_gap_s"]) and not dg
    if not complete:
        why.append("last word does not end a sentence" + (f" (dangling {dg})" if dg else f" (no punctuation, next word {wgap} s later)"))
    tail = round(e1 - last["e"], 3)
    if tail < EP["min_tail_s"] - 0.005: why.append(f"no tail: cut {tail} s after the last word (< min_tail_s {EP['min_tail_s']})")
    strad = any(w["s"] + 0.02 < e1 < w["e"] - 0.02 for w in ws)
    if strad: why.append("cut inside a word")
    if nxt is not None and nxt["s"] - e1 < EP["guard_s"] - 0.005: why.append(f"next speech bleed: next word {round(nxt['s'] - e1, 3)} s after the cut (< guard_s {EP['guard_s']})")
    fe = fr_end or {}
    fade_ok = bool(fe.get("applied") and (fe.get("filters") or {}).get("afade") and float(fe.get("audio_fade_s") or 0) > 0)
    if not fe: why.append("audio fade not recorded (no spec_applied ending report for this clip)")
    elif not fade_ok: why.append("audio fade not applied" + (f" ({fe.get('error')})" if fe.get("error") else ""))
    rx = (((meta or {}).get("length_fix") or {}).get("ending") or {}).get("reaction")
    if audio:
        if fade_ok and audio.get("final_db") is not None and audio.get("prefade_db") is not None \
                and audio["final_db"] > max(-45.0, audio["prefade_db"] - 12.0):
            why.append(f"fade not measurable: last 30 ms {audio['final_db']} dB vs {audio['prefade_db']} dB before the fade")
        if audio.get("tail_db") is not None and audio.get("speech_db") is not None and not rx and audio["tail_db"] >= audio["speech_db"] - 6.0:
            why.append(f"sound at speech level after the last word ({audio['tail_db']} dB vs speech {audio['speech_db']} dB): unrecognised speech or a cut mid-sound")
    ev = dict(last_class=EN.word_class(last["w"], lex), punct=punct, word_gap_next_s=wgap, next_speech_after_cut_s=gap, tail_s=tail,
              guard_s=EP["guard_s"], min_tail_s=EP["min_tail_s"], style=fe.get("style_used") or fe.get("style"), audio_fade_s=fe.get("audio_fade_s"),
              video_fade_s=fe.get("video_fade_s"), filters=fe.get("filters"), reaction=rx, audio=audio, mode="cuts.ending")
    return c("ending", "REVIEW" if why else "PASS", why="; ".join(why), **ev)


def ending_audio(mp4, P, words, fade_s):
    """Levels (dBFS, 50 ms RMS) on the rendered clip for the ending check: speech median, tail (last word + 0.05 s .. fade
    start), the 100 ms before the fade, the last 30 ms. None when the last word cannot be placed on the output clock."""
    import numpy as np
    from . import endings as EN
    lw, _ = EN.last_word_out(P, words)
    if lw is None: return None
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", mp4, "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True).stdout
    a = np.frombuffer(raw[: len(raw) // 2 * 2], np.int16).astype(np.float32) / 32768
    if len(a) < 1600: return None
    D = len(a) / 16000.0; db = lambda x: round(float(20 * np.log10(np.sqrt((x ** 2).mean()) + 1e-9)), 1) if len(x) else None
    seg = lambda t0, t1: a[max(0, int(t0 * 16000)):max(0, int(t1 * 16000))]
    fr = a[: len(a) // 800 * 800].reshape(-1, 800); lv = 20 * np.log10(np.sqrt((fr ** 2).mean(1)) + 1e-9)
    speech = lv[lv > np.percentile(lv, 40)]
    fs = D - (fade_s or 0)
    return {"dur": round(D, 3), "last_word_out": lw, "speech_db": round(float(np.median(speech)), 1) if len(speech) else None,
            "tail_db": db(seg(lw + 0.05, fs)) if fs - (lw + 0.05) >= 0.05 else None,
            "prefade_db": db(seg(fs - 0.1, fs)), "final_db": db(seg(D - 0.03, D))}


def zoom_check(P, spec):
    """The window scale the plan draws vs the spec: fit_content may enlarge up to framing.zoom.max, 'none' must be 1.0.
    Zoom-to-focus plans (panel.win.segs_out): every segment's scale is checked; evidence per segment (time, scale, target
    kind, box); REVIEW when a playing video target is cut at an edge, or the sidebar shows inside the window on a segment
    whose target ends before the sidebar."""
    win = (((P.get("video") or [{}])[0].get("layout") or {}).get("panel") or {}).get("win") or {}
    if not win.get("w"): return c("zoom", "SKIPPED", why="no window panel in this layout")
    segs = win.get("segs_out") or []
    sc_of = lambda g: round(float(g["fit"]["s"]), 4) if g.get("fit") else round(1080.0 / g["w"], 4)   # fit inside: its own scale
    scales = [sc_of(g) for g in segs] if segs else [round(1080.0 / win["w"], 4) if not win.get("pad") else 1.0]
    sc = max(scales)
    ev = [{"t0": g["t0"], "t1": g["t1"], "scale": sc_of(g), "fit": bool(g.get("fit")), "kind": g.get("kind"), "box": g.get("focus"),
           "crop": [g["w"], g["h"]], "target_whole": g.get("target_whole"), "sidebar_in_window": g.get("sidebar_in_window")} for g in segs]
    z = ((spec or {}).get("framing") or {}).get("zoom") or {}
    extra = {"segments": ev} if segs else {}
    if not spec: return c("zoom", "PASS" if sc <= 1.001 else "REVIEW", scale=sc, scales=scales, why="no spec: any enlargement needs a look", **extra)
    mode, mx = z.get("mode", "none"), float(z.get("max", 2.0))
    if mode == "none" and sc > 1.001: return c("zoom", "FAIL", scale=sc, scales=scales, why="window enlarged but spec framing.zoom.mode is none", **extra)
    if sc > mx + 0.01: return c("zoom", "FAIL", scale=sc, scales=scales, max=mx, why="window enlarged beyond spec framing.zoom.max", **extra)
    bad = [f"segment {i} {g['t0']}-{g['t1']} s: playing video cut at an edge" for i, g in enumerate(segs) if g.get("kind") == "Video" and g.get("video_cut")]
    bad += [f"segment {i} {g['t0']}-{g['t1']} s: sidebar inside the window, target ends before it" for i, g in enumerate(segs) if g.get("sidebar_in_window")]
    if bad: return c("zoom", "REVIEW", scale=sc, scales=scales, max=mx, mode=mode, why="; ".join(bad), **extra)
    return c("zoom", "PASS", scale=sc, scales=scales, mode=mode, max=mx, **extra)


def text_placement(fr, clip_name):
    """Placement report of this clip (framing.json spec_applied, bulk/spec_apply.py; for repo-rendered clips with text
    auto-avoid / another output format, the positions bulk/render resolved and measured): captions or title over a face
    or the focus target, over page / tweet text or a chart (page_text: only measured by the repo renderer's probe), owner
    text items over any of these, or the title over the captions -> REVIEW (evidence: level, band, kinds covered)."""
    rep = next((r for r in (fr.get("spec_applied") or []) if r.get("clip") == clip_name), None)
    if not rep: return c("text_placement", "SKIPPED", why="no placement report for this clip (no spec / not rendered by the bridge)")
    pl = rep.get("placement") or {}; issues = []; ev = {}
    for k in ("captions", "title"):
        r = pl.get(k) or {}
        if not r: continue
        ev[k] = {"level": r.get("level"), "mode": r.get("mode"), "band": r.get("band"), "over": r.get("over")}
        if r.get("moved_px") is not None: ev[k].update(requested=r.get("requested"), moved_px=r.get("moved_px"), busy=r.get("busy"))
        hard = [o for o in (r.get("over") or []) if o.startswith("face") or o in ("focus", "page_text")]
        if hard: issues.append(f"{k} over {', '.join(hard)}")
        if k == "title" and "extra" in (r.get("over") or []): issues.append("title over the captions")
    for r in pl.get("items_resolved") or pl.get("items") or []:
        hard = [o for o in (r.get("over") or []) if o.startswith("face") or o in ("focus", "page_text")]
        ev.setdefault("items", []).append({"item": r.get("item"), "band": r.get("band"), "over": r.get("over")})
        if hard: issues.append(f"text item {r.get('item')} over {', '.join(hard)}")
    return c("text_placement", "REVIEW" if issues else "PASS", issues=issues, **ev)


def title_text(P, words, meta, spec, screen_txt=""):
    """Hook title drawn on the clip vs the title gate, with support from what is said and shown."""
    from . import titles as TT
    tg = next((g for g in P.get("graphics", []) if g.get("id") == "title_box"), None)
    if not tg:
        T = (spec or {}).get("title") or {}
        if spec and not ((spec.get("overlays") or {}).get("enabled", True)): why = "overlays.enabled=false (spec)"
        elif spec and (not T.get("enabled", True) or T.get("text_source") == "none"): why = "title.enabled=false (spec)"
        else: why = "no title drawn (title gate found no passing title, or the planner gave none)"
        return c("title_text", "SKIPPED", why=why + "; not applicable")
    if tg.get("owner_text"):            # the owner wrote it (title.text_source fixed / per-clip text): the gate judges automatic titles
        return c("title_text", "SKIPPED", title=tg.get("text"), why="owner-written title (title.text_source fixed / per-clip text): not an automatic hook title; not judged")
    beats = (P.get("director") or {}).get("beats") or []
    said = " ".join(w["w"] for b in beats for w in words if b["s"] - 0.05 <= w["s"] and w["e"] <= b["e"] + 0.05)
    if not said: said = " ".join(str(w.get("w", "")) for w in ((P.get("captions") or {}).get("words") or []) if isinstance(w, dict))
    ev = {"spoken": said, "screen": " ".join(x for x in (screen_txt, str((meta or {}).get("title_evidence") or "")) if x)}
    camp = (spec or {}).get("campaign") or "_default"
    lex = ((spec or {}).get("_registry") or {}).get("titles") or TT.lexicon(camp)
    v = TT.evaluate(tg.get("text", ""), ev if any(ev.values()) else None, TT.rules_of(spec), lex)
    st = "PASS" if v["ok"] and v["support"] != "unchecked" else "REVIEW"
    why = "; ".join(v["reasons"]) or ("no spoken words / screen text to check the title against" if v["support"] == "unchecked" else "")
    return c("title_text", st, title=tg.get("text"), score=v["score"], support=v["support"], concrete=v["concrete"], generic=v["generic"],
             why=why, evidence_chars={"spoken": len(ev["spoken"]), "screen": len(ev["screen"])})


def screen_ocr(F, seam, mask=()):
    """OCR text of the screen panel on every 2nd sampled frame; rows in `mask` ([y0, y1] bands, e.g. our own title) blanked
    first so the title can never support itself."""
    try:
        from ucl import verify as V
    except Exception:
        import verify as V
    out = []
    for t, im in F[::2]:
        im = im.copy()
        for y0, y1 in mask: im[max(0, int(y0)):max(0, int(y1))] = 127
        out.append(" ".join(x["text"] for x in V.ocr(im[seam:] if seam else im)))
    return " ".join(out)


def _sim(a, b):
    import difflib
    x, y = [_n(w) for w in a.split() if _n(w)], [_n(w) for w in b.split() if _n(w)]
    return difflib.SequenceMatcher(None, x, y).ratio() if x and y else 0.0


def caption_ocr(mp4, edl, ocr=None, n=8):
    """EDL hook (repo renderer, captions drawn): OCR of the caption band at up to n cue midpoints vs the EDL cue text.
    PASS when the median similarity >= 0.6 and no sampled cue reads as nothing; else REVIEW (it never settles anything)."""
    cq = [q for q in (edl.get("captions") or {}).get("cues") or [] if q["e"] - q["s"] >= 0.25]
    if not cq: return c("caption_ocr", "SKIPPED", why="no caption cue >= 0.25 s in the EDL")
    pick = [cq[int(i * len(cq) / min(n, len(cq)))] for i in range(min(n, len(cq)))]
    y = int((edl["captions"].get("y") or 760)); y0, y1 = max(0, y - 130), min(1920, y + 130)
    if ocr is None:
        try:
            from ucl import verify as V
        except Exception:
            import verify as V
        ocr = lambda im: " ".join(x["text"] for x in V.ocr(im))
    import cv2, numpy as np
    rows = []
    for q in pick:
        t = (q["s"] + q["e"]) / 2
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", mp4, "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True).stdout
        im = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR) if raw else None
        got = ocr(im[y0:y1]) if im is not None else ""
        rows.append({"t": round(t, 2), "want": q["text"][:60], "got": got[:80], "sim": round(_sim(q["text"], got), 2)})
    sims = sorted(r["sim"] for r in rows); med = sims[len(sims) // 2]
    empty = [r["t"] for r in rows if not r["got"].strip()]
    return c("caption_ocr", "PASS" if med >= 0.6 and not empty else "REVIEW", median_sim=med, cues_checked=len(rows), empty_at=empty, rows=rows)


def _edgetext():
    try:
        from . import edgetext as ET
    except ImportError:                  # loaded as a plain file: bulk/edgetext.py sits next to it
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import edgetext as ET
    return ET


def edge_text(mp4, edl, n=12, src_frames=None):
    """EDL hook (repo renderer, facecam_screen; 2026-12-26 sim: a yellow caption word sliced at the bottom of the cam panel,
    not flagged by any check). On n source frames (phase 0.37, between the renderer's own 4 fps samples) the crop rects the
    EDL draws (cam, window, as moved / trimmed by render.edge_text) are measured for a text line running across their top /
    bottom edge (bulk/edgetext.py: the line continues outside the crop and its part inside ends in quiet rows). Any -> REVIEW
    with frame time, panel, edge and rows in view. The renderer's own report is not read."""
    L = (edl or {}).get("layout") or {}
    if L.get("id") != "facecam_screen": return c("edge_text", "SKIPPED", why=f"layout {L.get('id')}: only facecam_screen panels are measured")
    ET = _edgetext()
    D = float(edl["duration"]); times = ET.sample_times(D, n, phase=0.37)
    F = src_frames if src_frames is not None else ET.source_frames(edl, times)
    if not F: return c("edge_text", "REVIEW", why="source frames unreadable (source missing?): cut text at panel edges not measured")
    found = ET.scan(edl, frames=F)
    cut = [{"t": f["t"], "panel": f["panel"], "edge": f["edge"], "inside_src_px": f["inside_px"], "outside_src_px": f["outside_px"],
            "rect": f["rect"]} for f in found]
    return c("edge_text", "REVIEW" if cut else "PASS", cut=cut[:16], n_cut=len(cut), frames=len(F),
             cam_trim=(L.get("cam") or {}).get("edge_trim"), window_moves=[m for m in L.get("edge_moves") or [] if m.get("applied")])


def intentional_freezes(checks, edl):
    """Verdict step EDL hook (repo renderer): an engine 'freeze' REVIEW whose frozen spans ALL lie inside freezes the EDL
    declares (plan freeze clips, +-0.15 s) is settled as intended. Any span outside them, or a FAIL, stays as it is."""
    fz = [(float(f["t0"]) - 0.15, float(f["t1"]) + 0.15) for f in (edl or {}).get("freezes") or []]
    if not fz or (edl or {}).get("renderer") != "repo": return checks
    for ch in checks:
        if ch.get("id") != "freeze" or ch.get("status") != "REVIEW": continue
        ev = ch.get("evidence") or {}; iv = (ev.get("frozen_review") or [])
        if iv and not ev.get("frozen_fail") and all(any(a <= float(x["start"]) and float(x["end"]) <= b for a, b in fz) for x in iv):
            ch["status"] = "PASS"; ch["settled_by"] = f"EDL intentional freeze(s) {[(round(a + .15, 2), round(b - .15, 2)) for a, b in fz]}"
    return checks


def not_applicable(checks, spec, plan=None):
    """Verdict step (bulk.yml): engine checks of a switched-off element -> SKIPPED with the reason (never PASS). The engine
    reports 'captions' PASS ('no captions planned') when captions are off; that is not a pass, it is not applicable."""
    off = captions_off(spec)
    for ch in checks:
        if ch.get("id") == "captions" and off and not (plan or {}).get("captions"):
            ch["status"] = "SKIPPED"; ch["settled_by"] = f"not applicable: {off}"
    return checks


def apply_policy(checks, spec):
    """Spec qa.checks policy. Advisory: FAIL -> REVIEW (never PASS), listed separately. Locked checks stay required."""
    pol = ((spec or {}).get("qa") or {}).get("checks") or {}; adv = []
    for x in checks:
        p = pol.get(x["id"], "required")
        if x["id"] in LOCKED_REQUIRED: p = "required"
        x["policy"] = p
        if p == "advisory" and x["status"] not in ("PASS", "SKIPPED"):
            if x["status"] == "FAIL": x["status"] = "REVIEW"; x["downgraded_from"] = "FAIL"
            adv.append(x["id"])
    return adv


def screen_text(F, meta, seam):
    """Campaign 'banned_screen' patterns (casino / broker logos ...) read by OCR on 4 frames of the screen panel -> FAIL."""
    pats = (meta.get("compliance") or {}).get("banned_screen") or []
    if not pats: return c("screen_text", "PASS", why="no banned screen words for this campaign")
    try:
        from ucl import verify as V
    except Exception:
        import verify as V
    hits = []
    for t, im in F[::2]:
        txt = " ".join(x["text"] for x in V.ocr(im[seam:] if seam else im)).lower()
        for p in pats:
            m = re.search(p, txt)
            if m: hits.append(f"t={t}: '{m.group(0)}'")
    return c("screen_text", "FAIL" if hits else "PASS", hits=hits[:8], why=(meta.get("compliance") or {}).get("banned_screen_why", ""))


def _end_rep(fr, mp4):
    rep = next((r for r in (fr.get("spec_applied") or []) if r.get("clip") == os.path.basename(mp4)), None) or {}
    return rep.get("ending")


def _end_audio(mp4, P, W, fr):
    try: return ending_audio(mp4, P, W, float((_end_rep(fr, mp4) or {}).get("audio_fade_s") or 0))
    except Exception: return None


def _ocr_for_title(F, seam, fr, clip_name):
    rep = next((r for r in (fr.get("spec_applied") or []) if r.get("clip") == clip_name), None) or {}
    band = ((rep.get("placement") or {}).get("title") or {}).get("band")
    try: return screen_ocr(F, seam, [band] if band else [])
    except Exception: return ""


def _module():
    import hashlib
    f = os.path.abspath(__file__)
    return {"file": f, "sha256_12": hashlib.sha256(open(f, "rb").read()).hexdigest()[:12], "version": QA_VERSION}


QA_VERSION = "qa_output 2026-12-26 edge_text (cut text at panel crop edges, repo EDL); 2026-12-25 text_placement page_text + output_format + light-chart skip in content_centered + owner title SKIPPED; 2026-12-24 EDL hooks (caption_layer edl cues, caption_ocr, intentional freezes) + 2026-12-23d ending (cuts.ending: sentence, tail, bleed, fade) + edge_band + window_edges output clock + content_centered"
MODULE = _module()


def _panel_motion(mp4, a, b, seam, fps=10):
    """Mean abs difference between consecutive frames (grey, 1/4 size) in the cam panel and in the lower window, a..b s."""
    import numpy as np
    w, h = 270, 480
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0, a):.2f}", "-t", f"{max(0.2, b - a):.2f}", "-i", mp4, "-vf",
                          f"fps={fps},scale={w}:{h},format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    n = len(raw) // (w * h)
    if n < 2: return None
    v = np.frombuffer(raw[:n * w * h], np.uint8).reshape(n, h, w).astype(np.float32); s4 = int(seam * h / 1920) if seam else 0
    d = np.abs(np.diff(v, axis=0))
    out = {"frames": n, "whole": round(float(d.mean()), 2)}
    if s4: out.update(cam=round(float(d[:, :s4].mean()), 2), window=round(float(d[:, s4:].mean()), 2),
                      window_max_step=round(float(d[:, s4:].mean(axis=(1, 2)).max()), 2))
    return out


def _static_run(path, a, b, w=135, h=240):
    """Same grid and threshold as the engine freeze rule (135x240 grey, mean abs diff < 0.25): longest run of static frame
    pairs and how many of the pairs in a..b are exactly identical (diff 0). Run on the rendered clip and on the source span
    to tell a frozen source (stream stall) from a freeze the render made."""
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0, a - 0.2):.2f}", "-t", f"{max(0.3, b - a + 0.4):.2f}", "-i", path, "-vf",
                          f"scale={w}:{h},format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    n = len(raw) // (w * h)
    if n < 2: return {"frames": n}
    v = np.frombuffer(raw[:n * w * h], np.uint8).reshape(n, h, w).astype(np.float32)
    d = np.abs(np.diff(v, axis=0)).mean((1, 2)); best = run = 0
    for x in d < 0.25:
        run = run + 1 if x else 0; best = max(best, run)
    return {"frames": n, "longest_static_pairs": int(best), "identical_pairs": int((d == 0).sum()), "median_diff": round(float(np.median(d)), 3)}


def engine_context(mp4, P, words, seam):
    """Diagnostics only (no verdict effect): what the rendered clip shows where the engine flagged freeze / cut_edges /
    frame_check, so the next fix rests on evidence. Reads produce_<fid>.json next to the clip."""
    import glob
    pr = sorted(glob.glob(os.path.join(os.path.dirname(mp4), "produce_*.json")))
    if not pr: return {"why": "no produce json"}
    eng = (json.load(open(pr[0])).get("clips") or [{}])[0]
    chk = {x.get("id"): x for x in (eng.get("verification") or {}).get("checks", [])}
    out = {}
    fz = (chk.get("freeze") or {}).get("evidence") or {}
    iv = (fz.get("frozen_review") or []) + (fz.get("frozen_fail") or [])
    if iv:
        src = ((P.get("sources") or {}).get("main") or {}).get("path", "")
        clips = ((P.get("video") or [{}])[0].get("clips") or [])
        def to_src(t):
            for k in clips:
                if k["at"] - 0.05 <= t <= k["at"] + (k["out"] - k["in"]) + 0.05: return k["in"] + t - k["at"]
        fr = []
        for x in iv[:6]:
            d = dict(x, motion=_panel_motion(mp4, x["start"] - 0.3, x["end"] + 0.3, seam), output_static=_static_run(mp4, x["start"], x["end"]))
            a, b = to_src(x["start"]), to_src(x["end"])
            if src and os.path.exists(src) and a is not None and b is not None:
                d["source_span"] = [round(a, 2), round(b, 2)]; d["source_static"] = _static_run(src, a, b)
            else: d["source_static"] = {"why": "source file or mapping unavailable", "src_exists": bool(src and os.path.exists(src))}
            fr.append(d)
        out["freeze"] = fr
    beats = (P.get("director") or {}).get("beats") or []
    if beats and words:
        edges = []
        for k, b in enumerate(beats):
            for side, cut in (("start", b["s"]), ("end", b["e"])):
                strad = [w["w"] for w in words if w["s"] + 0.02 < cut < w["e"] - 0.02]
                before = [w for w in words if w["e"] <= cut + 0.02]; after = [w for w in words if w["s"] >= cut - 0.02]
                edges.append({"beat": k, "side": side, "cut": cut, "mid_word": strad[:2],
                              "gap_prev_word": round(cut - before[-1]["e"], 2) if before else None,
                              "gap_next_word": round(after[0]["s"] - cut, 2) if after else None})
        out["edges"] = edges
    out["engine_flags"] = {k: (v.get("evidence") or {}) for k, v in chk.items() if v.get("status") not in ("PASS", "SKIPPED", None)}
    return out


def main(a):
    spec = None
    if "--spec" in a:
        i = a.index("--spec"); sp_ = a[i + 1]; del a[i:i + 2]
        spec = json.load(open(sp_, encoding="utf-8")) if os.path.exists(sp_) else None
    eng, mp4, pp, fp, wp, mp, out = a[:7]
    sys.path.insert(0, eng); os.chdir(eng)
    import cv2
    P = json.load(open(pp)); meta = json.load(open(mp)) if os.path.exists(mp) else {}
    W = json.load(open(wp)) if os.path.exists(wp) else []; W = W.get("words", []) if isinstance(W, dict) else W
    fr = json.load(open(fp)) if os.path.exists(fp) else {}
    src = os.path.basename(((P.get("sources") or {}).get("main") or {}).get("path", ""))
    rec = next((r for r in reversed(fr.get("framing") or []) if r.get("path") == src), None)
    lay = ((P.get("video") or [{}])[0].get("layout") or {})
    seam = int(((lay.get("cam") or {}).get("seam")) or (760 if lay.get("id") == "split" else 0))
    F, dur = frames(mp4)
    edl = None
    try:
        if os.path.exists(mp4[:-4] + ".edl.json"): edl = json.load(open(mp4[:-4] + ".edl.json", encoding="utf-8"))
    except Exception: edl = None
    checks = []
    # one entry per check id; the run order and the list of checks live in bulk/qa_registry.py (ORDER)
    table = {"face_in_cam": lambda: face_in_cam(F, seam), "no_black_gap": lambda: black_gap(F),
             "window_edges": lambda: window_edges(F, seam, rec, P), "edge_band": lambda: edge_band(F, seam, P),
             "caption_layer": lambda: caption_layer(P, W, meta, spec, edl), "cut_edges": lambda: cut_edges(P, W),
             "ending": lambda: ending(P, W, spec, _end_rep(fr, mp4), _end_audio(mp4, P, W, fr), meta),
             "zoom": lambda: zoom_check(P, spec), "content_centered": lambda: content_centered(F, seam, P, rec, _title_rows(fr, os.path.basename(mp4))),
             "screen_text": lambda: screen_text(F, meta, seam), "text_placement": lambda: text_placement(fr, os.path.basename(mp4)),
             "title_text": lambda: title_text(P, W, meta, spec, _ocr_for_title(F, seam, fr, os.path.basename(mp4))),
             "face_in_window": lambda: face_in_window(F, seam, in_media=media_locator(P, rec, seam, F[0][1].shape[0] if F else 1920))}
    assert set(table) == set(QR.ORDER), f"qa_output table != bulk/qa_registry.py ORDER: {sorted(set(table) ^ set(QR.ORDER))}"
    for fn in (table[i] for i in QR.ORDER):
        try: checks.append(fn())
        except Exception as ex: checks.append(c("error", "REVIEW", error=f"{type(ex).__name__}: {ex}"))
    if rec and rec.get("handoff"):
        why = [r for sh in rec.get("shots", []) for r in (sh.get("reasons") or [])][:12]
        checks.append(c("framing_handoff", "REVIEW", shots=len(rec["handoff"]), confidence=rec.get("confidence"),
                        reasons=[str(r)[:200] for r in why], handoff=json.loads(json.dumps(rec["handoff"], default=str))[:2]))
    if rec and rec.get("used") == "engine_fallback": checks.append(c("framing_fallback", "REVIEW", why="router found no facecam_screen shot; engine framing used"))
    if edl and edl.get("renderer") == "repo" and (edl.get("captions") or {}).get("enabled"):
        try: checks.append(caption_ocr(mp4, edl))
        except Exception as ex: checks.append(c("caption_ocr", "REVIEW", error=f"{type(ex).__name__}: {ex}"))
    if edl and edl.get("renderer") == "repo" and ((edl.get("canvas") or {}).get("w"), (edl.get("canvas") or {}).get("h")) != (1080, 1920):
        cv = edl["canvas"]
        checks.append(c("output_format", "REVIEW", format=cv.get("format"), canvas=[cv.get("w"), cv.get("h")],
                        why="output format other than 9:16: the panel / seam geometry these checks measure is the 9:16 one; a look is needed"))
    if edl and edl.get("renderer") == "repo" and (edl.get("layout") or {}).get("id") == "facecam_screen":
        try: checks.append(edge_text(mp4, edl))
        except Exception as ex: checks.append(c("edge_text", "REVIEW", error=f"{type(ex).__name__}: {ex}"))
    advisory = apply_policy(checks, spec)
    overall = max((x["status"] for x in checks), key=lambda s: RANK.get(s, 1)) if checks else "REVIEW"
    if F:
        t, im = F[len(F) // 2]; h = int(im.shape[0] * 540 / im.shape[1])
        cv2.imwrite(mp4[:-4] + ".phone.jpg", cv2.resize(im, (540, h), interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 85])
    try: diag = engine_context(mp4, P, W, seam)
    except Exception as ex: diag = {"error": f"{type(ex).__name__}: {ex}"}
    res = {"clip": os.path.basename(mp4), "dur": round(dur, 2), "overall": overall, "checks": checks, "diag": diag, "module": MODULE,
           "edl": {"renderer": edl.get("renderer"), "version": edl.get("version"), "layout": (edl.get("layout") or {}).get("id")} if edl else None,
           "reasons": [f"{x['id']}: {x['status']}" for x in checks if x["status"] not in ("PASS", "SKIPPED") and x["id"] not in advisory],
           "advisory": [f"{x['id']}: {x['status']}" for x in checks if x["id"] in advisory],
           "spec_sha256": ((spec or {}).get("_meta") or {}).get("sha256")}
    json.dump(res, open(out, "w"), indent=1, default=str)
    print("qa_output module:", json.dumps(MODULE))
    print(json.dumps({"clip": res["clip"], "overall": overall, "reasons": res["reasons"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
