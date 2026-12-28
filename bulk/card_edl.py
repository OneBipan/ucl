"""Card + one clip job -> EDL (ucl-edl-1) for the repo renderer (bulk/render). The card decides everything; this module
only measures what the card's choices need (faces, cam box, speakers, word timings) through bulk/media.py.

job = {"clip": name, "spans": [{"src": path, "in": s, "out": s}, ...]  (source clock, played back to back),
       "hook": text | None, "lyrics_lines": [...]? , "song_offset": s?, "moment": {...}?}

Layout ids (card frame.layout -> EDL layout id): facecam_screen -> card_facecam, center_crop, subject_track, blur_fill,
bars, square_box, two_speaker, filler_split, as_is. When the measurement a layout needs fails (no stable cam face, fewer
than two speakers) the card's frame.fallback is drawn and the EDL says why (intent + notes), never silently.
Text: hook = title_box (existing title system, title styles), captions = caption_styles (word timings from
faster-whisper), fixed lines / CTA = text_item, lyrics = karaoke graphic (bulk/render/cardtext.py). Positions are chosen
per layout from free bands that keep out of the platform UI zones and off detected faces.
"""
import hashlib, json, os

from . import media as MD
from .render import layouts as LY

W, H = 1080, 1920
SAFE_TOP, SAFE_BOTTOM = 150, 430                 # union of TikTok / Reels / Shorts UI bands (presets/_default/campaign.json)
STYLE_ALIAS = {"word_pop": "yellow_pop", "karaoke": "karaoke_fill", "white_box": "white_box", "none": None,
               # styles drawn in the engine's own font (not in the repo): the nearest repo-font look on the card path
               "karaoke_pop": "yellow_pop", "seam_highlight": "impact_yellow", "boxed": "bold_box_pop"}
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONTS_DIR = os.path.join(REPO, "fonts")


def _even(v): return int(v) // 2 * 2


def _g(d, *ks, default=None):
    for k in ks:
        if not isinstance(d, dict): return default
        d = d.get(k)
    return default if d is None else d


# ------------------------------------------------------------------ layout geometry
def facecam_geometry(cam, sw, sh, share=0.36, face=None, text_cx=None, max_rows=None):
    """cam box [x, y, w, h] (source px) -> (seam, cam crop at the panel aspect, window [x, y, w, h] outside the cam box at
    native scale). The cam crop keeps its centre and is cut (never widened past the box) to W : seam; the window is the
    canvas-width slice (W source px when the source is wide enough) beside the cam, as tall as the lower panel needs (narrower
    when the source is not that tall: the panel is never stretched), centred as near the frame centre (or text_cx, the
    burned subtitles' centre) as the cam columns allow (2026-12-28: the window sat in the middle of the free side and cut
    the game subtitles + kept the minimap)."""
    x, y, w, h = cam; seam = _even(min(H * 0.5, max(H * 0.2, H * share)))
    asp = W / float(seam)                                     # panel aspect (w / h)
    if w / float(h) > asp: nw, nh = _even(h * asp), _even(h)
    else: nw, nh = _even(w), _even(w / asp)
    cx, cy = x + w / 2.0, y + h / 2.0
    if face: cx, cy = face[0], face[1] + nh * 0.08                 # face centre slightly above the panel centre (headroom)
    cam2 = [_even(max(x, min(x + w - nw, cx - nw / 2))), _even(max(y, min(y + h - nh, cy - nh / 2))), nw, nh]
    ph = H - seam; s = max(1.0, W / float(sw))                # scale up only when the source is narrower than the canvas
    rows = int(min(sh, max_rows)) if max_rows else sh          # max_rows: window rows above the burned subtitles (top-anchored)
    ww = _even(min(sw, W / s)); wh = _even(min(rows, ph / (W / float(ww))))
    if wh < ph / (W / float(ww)) - 2: ww = _even(wh * W / float(ph))   # source too short for the panel: narrow the window (never stretch)
    tx = float(text_cx) if text_cx is not None else sw / 2.0  # window centred on the action / the burned subtitles, cam columns kept out
    sides = [(0.0, x - ww)] if x >= ww else []
    if sw - (x + w) >= ww: sides.append((x + w, sw - ww))
    if sides:
        wx = min((max(a, min(b, tx - ww / 2.0)) for a, b in sides), key=lambda v: abs(v + ww / 2.0 - tx))
    else: wx = 0 if (sw - (x + w)) < x else sw - ww          # cam spans the middle: take the side with more room
    if not (wx + ww <= x or wx >= x + w):                    # window overlaps the cam columns: keep the rows clear instead
        wy = 0 if y > sh / 2 else sh - wh
    else: wy = (sh - wh) / 2.0 if not max_rows else 0.0
    win = [_even(max(0, min(sw - ww, wx))), _even(max(0, min(sh - wh, wy))), ww, wh]
    overlap = not (win[0] + win[2] <= x or win[0] >= x + w or win[1] + win[3] <= y or win[1] >= y + h)
    return seam, cam2, win, overlap


def speaker_panels(sp, sw, sh):
    """two speaker centres [(cx, cy, fw)] -> two crop boxes [x, y, w, h] at the W : H/2 aspect, each one person."""
    asp = W / (H / 2.0); gap = abs(sp[1][0] - sp[0][0]); out = []
    for k, (cx, cy, fw) in enumerate(sp):
        cw = min(sw, max(fw * 3.0, min(fw * 5.0, gap * 0.95))); ch = cw / asp
        if ch > sh: ch = sh; cw = ch * asp
        anchor = 0.56 if k == 0 else 0.40                        # top face low in its panel (hook room above), bottom face high
        x = max(0, min(sw - cw, cx - cw / 2)); y = max(0, min(sh - ch, cy - ch * anchor))
        out.append([_even(x), _even(y), _even(cw), _even(ch)])
    return out


def _crop_map(L, sw, sh):
    """layout -> function(source box) -> output box, for face avoidance (whole-frame crops only; None when unknown)."""
    lid = L["id"]
    if lid in ("center_crop", "subject_track"):
        cw = min(sw, _even(round(sh * W / float(H)))); sc = W / float(cw)
        if lid == "center_crop":
            cx = float(L.get("crop_x") if L.get("crop_x") is not None else 0.5) * sw; x0 = max(0, min(sw - cw, cx - cw / 2))
        else: x0 = sorted(k[1] for k in L["keys"])[len(L["keys"]) // 2]
        return lambda b: [(b[0] - x0) * sc, b[1] * sc, b[2] * sc, b[3] * sc]
    if lid in ("blur_fill", "bars"):
        s = min(W / float(sw), H / float(sh)); fh = sh * s; y0 = (H - fh) / 2 if L.get("fg_y") is None else L["fg_y"]
        return lambda b: [b[0] * s, y0 + b[1] * s, b[2] * s, b[3] * s]
    if lid == "as_is":
        s = min(W / float(sw), H / float(sh)); x0, y0 = (W - sw * s) / 2, (H - sh * s) / 2
        return lambda b: [x0 + b[0] * s, y0 + b[1] * s, b[2] * s, b[3] * s]
    return None


BURNED_MIN_H = 40          # output px: burned titles / captions are big; HUD numbers, chat and page text are smaller


def burned_boxes(L, job):
    """Big burned-in text of the source (its own title, captions, subtitles) in output px, for the layouts that show it
    (whole-frame crops / fits). -> [[x, y, w, h]] (one box per OCR line, all sampled times); [] when none / no OCR."""
    m = _crop_map(L, int(L["src_w"]), int(L["src_h"]))
    if not m: return []
    sp0 = job["spans"][0]; a, b = float(sp0["in"]), float(sp0["out"])
    out = []
    for x in MD.burned_text(sp0["src"], a, b, n=4, band=(0.0, 1.0)) or []:
        bx = [int(v) for v in m(x["box"])]
        if bx[3] < BURNED_MIN_H or bx[0] + bx[2] < 0 or bx[0] > W: continue
        out.append(bx)
    return out


def build_layout(card, job, notes):
    """-> layout dict (EDL) for the job's first source + the face boxes in output px [(t, [x, y, w, h])] for text avoidance."""
    fr = card.get("frame") or {}; want = fr.get("layout") or "blur_fill"
    sp0 = job["spans"][0]; src = sp0["src"]; pr = MD.probe(src); sw, sh = pr["w"], pr["h"]
    a, b = float(sp0["in"]), float(sp0["out"]); base = {"src_w": sw, "src_h": sh, "sharpen": fr.get("sharpen", True)}
    fallback = fr.get("fallback") or "blur_fill"
    if want == "speaker_switch": notes.append("speaker_switch not built: two_speaker stack drawn"); want = "two_speaker"
    L = None
    if want == "facecam_screen":
        cam = fr.get("cam_box") or MD.cam_box(src, a, b, sw, sh)
        if cam:
            tcx, bt = None, []
            if "subtitles" in ((card.get("text") or {}).get("no_text_over") or ["subtitles"]):
                try:
                    bt = MD.burned_text(src, a, b, n=6) or []
                    if bt: w0 = max(bt, key=lambda t: t["box"][2]); tcx = w0["box"][0] + w0["box"][2] / 2.0
                except Exception as ex: notes.append(f"burned-text check skipped: {type(ex).__name__}")
            geo = lambda mr=None: facecam_geometry(cam[:4], sw, sh, float(fr.get("cam_share") or 0.36), cam[4:6] if len(cam) >= 6 else None, text_cx=tcx, max_rows=mr)
            seam, cam2, win, ov = geo()
            cut = [t for t in bt if (t["box"][0] < win[0] - 4 or t["box"][0] + t["box"][2] > win[0] + win[2] + 4) and t["box"][1] < win[1] + win[3]]
            if len({t["t"] for t in cut}) >= 2:                  # subtitles wider than the window: keep the window above them
                top = min(t["box"][1] for t in cut) - 10            # (the clip's own captions carry the words)
                if top >= sh * 0.6:
                    seam, cam2, win, ov = geo(top)
                    notes.append(f"facecam_screen: burned subtitles wider than the window beside the cam (e.g. {cut[0]['text']!r}): window rows 0-{top} only, subtitles left out")
                else: notes.append(f"facecam_screen: {len(cut)} burned text line(s) cut at the window edge (e.g. {cut[0]['text']!r})")
            L = dict(base, id="card_facecam", seam=seam, cam_rect=cam2, window_rect=win, cam_box=cam, source="card cam_box" if fr.get("cam_box") else "YuNet stable face")
            if ov: notes.append("facecam_screen: the cam box sits where no window can avoid it; window rows moved away from it")
        else: notes.append(f"facecam_screen: no stable cam face found -> fallback {fallback}"); want = fallback
    if L is None and want == "subject_track":
        cw = min(sw, _even(round(sh * W / float(H)))); keys = []; t_out = 0.0; rep = []
        for s in job["spans"]:
            if s["src"] != src: continue
            k, r = MD.subject_path(s["src"], float(s["in"]), float(s["out"]), cw, sw); rep.append(r)
            keys += [(round(t + t_out, 3), x, y) for t, x, y in k]; t_out += float(s["out"]) - float(s["in"])
        dedup = []
        for k in keys:
            if not dedup or k[0] > dedup[-1][0] + 1e-3: dedup.append(k)
        L = dict(base, id="subject_track", keys=dedup, track=rep)
        if all(r.get("faces_seen", 0) == 0 for r in rep): notes.append("subject_track: no face found, centre crop drawn")
    if L is None and want == "two_speaker":
        spk = MD.speaker_boxes(src, a, b, sw, sh)
        if spk: L = dict(base, id="two_speaker", panels=speaker_panels(spk, sw, sh), speakers=spk)
        else: notes.append(f"two_speaker: fewer than two stable faces -> fallback {fallback}"); want = fallback
    if L is None and want == "filler_split":
        from .card import resolve_path
        L = dict(base, id="filler_split", filler=resolve_path(fr.get("filler_asset"), card), share=float(fr.get("filler_share") or 0.4), crop_x=fr.get("crop_x"))
    if L is None and want in ("center_crop", "blur_fill", "bars", "square_box", "as_is"):
        L = dict(base, id=want, crop_x=fr.get("crop_x"), colour=fr.get("bar_colour") or "black")
        if want == "square_box": L.update(box=W, box_y=(H - W) // 2 + 40)
        if want == "bars": L.update(fg_y=None)
    if L is None: L = dict(base, id="blur_fill"); notes.append(f"layout {want}: not drawable, blur_fill used")
    # burned-in subtitles cut by a 9:16 crop: show the whole frame instead (card frame.fallback, default blur_fill)
    if L["id"] in ("center_crop", "subject_track", "square_box") and "subtitles" in ((card.get("text") or {}).get("no_text_over") or ["subtitles"]):
        try:
            bt = MD.burned_text(src, a, b) or []
            cw = min(sw, _even(round(sh * W / float(H)))) if L["id"] != "square_box" else min(sw, sh)
            x0 = (sw - cw) / 2 if L["id"] != "subject_track" else sorted(k[1] for k in L["keys"])[len(L["keys"]) // 2]
            if L.get("crop_x") is not None and L["id"] != "subject_track": x0 = max(0, min(sw - cw, float(L["crop_x"]) * sw - cw / 2))
            cut = [x for x in bt if x["box"][0] < x0 - 4 or x["box"][0] + x["box"][2] > x0 + cw + 4]
            if len({x["t"] for x in cut}) >= 2 and fallback in ("blur_fill", "bars", "as_is"):
                notes.append(f"{L['id']}: burned-in text cut by the crop on {len({x['t'] for x in cut})} frames (e.g. {cut[0]['text']!r}) -> {fallback} shows the whole frame")
                L = dict(base, id=fallback, colour=fr.get("bar_colour") or "black", fg_y=None)
            elif bt: L["burned_text"] = bt[:6]
        except Exception as ex: notes.append(f"burned-text check skipped: {type(ex).__name__}")
    # faces in output px (for hook / caption / logo avoidance)
    fx = []
    try:
        m = _crop_map(L, sw, sh)
        if m:
            for s in MD.faces(src, a, b, fps=1.0):
                for f in s["faces"]: fx.append((s["t"] - a, [int(v) for v in m(f[:4])]))
        elif L["id"] == "card_facecam":
            cx_, cy_, cw_, ch_ = L["cam_rect"]; sc = W / float(cw_)
            for s in MD.faces(src, a, b, fps=1.0):
                for f in s["faces"]:
                    if cx_ <= f[0] + f[2] / 2 <= cx_ + cw_ and cy_ <= f[1] + f[3] / 2 <= cy_ + ch_:
                        fx.append((s["t"] - a, [int((f[0] - cx_) * sc), int((f[1] - cy_) * sc), int(f[2] * sc), int(f[3] * sc * 1.25)]))
        elif L["id"] == "two_speaker":
            ph = H // 2
            for s in MD.faces(src, a, b, fps=1.0):
                for f in s["faces"]:
                    for k, (px, py, pw, phh) in enumerate(L["panels"][:2]):
                        if px <= f[0] + f[2] / 2 <= px + pw and py <= f[1] + f[3] / 2 <= py + phh:
                            sc = W / float(pw)
                            fx.append((s["t"] - a, [int((f[0] - px) * sc), int((f[1] - py) * sc + k * ph), int(f[2] * sc), int(f[3] * sc * 1.2)]))
    except Exception as ex: notes.append(f"face scan for text avoidance failed: {type(ex).__name__}")
    return L, fx


# ------------------------------------------------------------------ text placement
def _overlaps(a, b, pad=16):
    return not (a[0] + a[2] + pad <= b[0] or b[0] + b[2] + pad <= a[0] or a[1] + a[3] + pad <= b[1] or b[1] + b[3] + pad <= a[1])


def bands(L):
    """-> dict of named centre-y candidates for this layout (top = hook default, low = captions default)."""
    lid = L["id"]
    if lid == "card_facecam":
        return {"hook": [L["seam"], L["seam"] + 260, 300], "captions": [L["seam"] + 520, 1380], "lyrics": [L["seam"] + 420, 1320]}
    if lid in ("blur_fill", "bars", "square_box"):
        top, bot = LY.bar_rects(L)
        tb = (max(SAFE_TOP, top[1]) + top[1] + top[3]) / 2 if top[3] > 160 else 380
        bb = (bot[1] + min(H - SAFE_BOTTOM, bot[1] + bot[3])) / 2 if bot[3] > 200 else 1360
        return {"hook": [int(tb), 380, 1360], "captions": [int(bb), 1360, 1250], "lyrics": [int(bb), 1300], "top_bar": top, "bottom_bar": bot}
    if lid == "two_speaker": return {"hook": [250, 960, 1440], "captions": [960, 1440, 1300, 1490], "lyrics": [960, 1440, 1490]}
    if lid == "filler_split":
        th = _even(H * (1 - float(L.get("share", 0.4))))
        return {"hook": [300, th], "captions": [th, 1300], "lyrics": [th]}
    return {"hook": [400, 330, 560, 1320], "captions": [1300, 1380, 1180, 760], "lyrics": [1260, 1360, 1120]}


def pick_y(cands, h, faces, t0, t1, taken=(), x0=60, w=W - 120):
    """first candidate centre y whose box (x0, y - h/2, w, h) avoids faces seen in [t0, t1] and boxes already taken and
    stays inside the UI-safe band; -> (y, report)."""
    tried = []
    for y in cands:
        box = [x0, int(y - h / 2), w, int(h)]
        if box[1] < SAFE_TOP - 20 or box[1] + box[3] > H - SAFE_BOTTOM + 60: tried.append((y, "ui_zone")); continue
        hit = [f for t, f in faces if t0 - 0.5 <= t <= t1 + 0.5 and _overlaps(box, f)]
        if hit:
            ov = sum(max(0, min(box[1] + box[3], f[1] + f[3]) - max(box[1], f[1])) * max(0, min(box[0] + box[2], f[0] + f[2]) - max(box[0], f[0])) for f in hit)
            tried.append((y, f"face x{len(hit)}", ov)) if not any(_overlaps(box, b, 8) for b in taken) else tried.append((y, "text"))
            continue
        if any(_overlaps(box, b, 8) for b in taken): tried.append((y, "text")); continue
        return int(y), {"y": int(y), "tried": [list(t[:2]) for t in tried]}
    fb = [t for t in tried if len(t) == 3]                      # every band blocked: a face under the text beats text on text;
    if fb:                                                     # the band covering the least face area
        y = min(fb, key=lambda t: t[2])[0]
        return int(y), {"y": int(y), "tried": [list(t[:2]) for t in tried], "fallback": "over a face (no band clear of faces and text)"}
    return int(cands[0]), {"y": int(cands[0]), "tried": [list(t[:2]) for t in tried], "fallback": "first candidate (every band blocked)"}


# ------------------------------------------------------------------ main
def words_for(job, model="base", lang=None):
    """faster-whisper word timings of every span, mapped to the output clock."""
    out, t_out = [], 0.0
    for s in job["spans"]:
        a, b = float(s["in"]), float(s["out"])
        if not s.get("freeze"):
            for w in MD.transcribe(s["src"], a, b, model, lang):
                if w["e"] <= w["s"]: continue
                out.append({"w": w["w"], "s": round(w["s"] + t_out, 3), "e": round(min(w["e"], b - a) + t_out, 3)})
        t_out += b - a
    return out


def build(card, job, words=None):
    """-> (edl, notes). card = resolved card (bulk/card.resolve)."""
    from . import caption_styles as CS
    from .render import text as TX
    from .card import resolve_path
    notes = []
    spans, t = [], 0.0
    for s in job["spans"]:
        n = float(s["out"]) - float(s["in"])
        d = {"src": s["src"], "in": round(float(s["in"]), 3), "out": round(float(s["out"]), 3), "at": round(t, 3)}
        if s.get("freeze"): d["freeze"] = True
        spans.append(d); t += n
    D = round(t, 3)
    pr = MD.probe(spans[0]["src"]); fps = int((card.get("frame") or {}).get("fps") or 30)
    L, faces = build_layout(card, job, notes)
    B = bands(L); graphics, taken, place = [], [], {}
    tx = card.get("text") or {}
    burned = []
    if any((tx.get(k) or {}).get("on") for k in ("hook", "captions", "lyrics")) or tx.get("fixed_lines") or tx.get("cta"):
        try: burned = burned_boxes(L, job)
        except Exception as ex: notes.append(f"burned-text scan for text placement skipped: {type(ex).__name__}")
    if burned:
        taken.extend(burned); place["burned_text"] = burned[:8]
    # hook (existing title system: title_box in a title style)
    hk = tx.get("hook") or {}; hook = job.get("hook") or hk.get("text")
    if hk.get("on") and not hook and hk.get("examples"): hook = hk["examples"][int(job.get("index", 0)) % len(hk["examples"])]
    M = TX.TextMetrics(FONTS_DIR)
    if hk.get("on") and hook:
        t1 = min(D, float(hk["show_s"])) if hk.get("show_s") else D
        g = {"id": "title_box", "text": hook, "t0": 0.0, "t1": round(t1, 3), "style": STYLE_ALIAS.get(hk.get("style"), hk.get("style")) or "white_box", "max_lines": 3}
        CS._G_OVERRIDE.append(M)
        try: bh = CS.title_geometry(dict(g, yc=0), M, W)["box"][3]
        finally: CS._G_OVERRIDE.pop()
        cand = B["hook"] if hk.get("position") in (None, "auto", "bars") else {"top": [330], "upper_third": [520], "center": [960]}[hk["position"]]
        req = bool(hk.get("required"))
        if burned and L["id"] == "as_is" and not req:
            cand = []; notes.append(f"hook dropped: as_is source carries its own burned-in title / captions ({len(burned)} big text lines); a second title on top reads as clutter")
        elif burned: cand = list(cand) + [c for c in (260, 560, 760, 960, 1180, 1400) if c not in cand]
        y, rep = pick_y(cand, bh, faces, 0, t1, taken) if cand else (None, {"dropped": "burned text"})
        if burned and rep.get("fallback") and req: notes.append("hook required by the card but every band touches burned-in text / faces: kept at the first band")
        elif burned and rep.get("fallback"):
            notes.append("hook dropped: every band is blocked by the source's burned-in text / faces"); y = None; rep["dropped"] = "no clear band"
        place["hook"] = rep
        if y is not None:
            g["yc"] = y; graphics.append(g)
            CS._G_OVERRIDE.append(M)
            try: taken.append(CS.title_geometry(g, M, W)["box"])
            finally: CS._G_OVERRIDE.pop()
    elif hk.get("on"): notes.append("hook on but no hook text (moment.hook / card text.hook.text / examples): none drawn")
    # fixed lines + CTA (text_item, own title style)
    pos = {"top": [300], "upper_third": [520, 600], "center": [960], "lower_third": [1300, 1380], "bottom": [1450, 1400]}
    items = list(tx.get("fixed_lines") or [])
    if tx.get("cta") and tx["cta"].get("text"): items.append(dict(tx["cta"], position=tx["cta"].get("position", "lower_third"), _cta=True))
    for k, it in enumerate(items):
        secs = float(it.get("secs") or 3.0); when = it.get("when", "all")
        t0, t1 = (0.0, D) if when == "all" else ((0.0, min(D, secs)) if when == "start" else (max(0.0, D - secs), D))
        g = {"id": "text_item", "item": f"line{k}", "text": it["text"], "t0": round(t0, 3), "t1": round(t1, 3), "style": it.get("style") or ("tiktok_stroke" if not it.get("_cta") else "white_box"), "max_lines": 2}
        CS._G_OVERRIDE.append(M)
        try: bh = CS.title_geometry(dict(g, yc=0), M, W)["box"][3]
        finally: CS._G_OVERRIDE.pop()
        y, rep = pick_y(pos.get(it.get("position") or "lower_third", [1300]) + B["captions"], bh, faces, t0, t1, taken); g["yc"] = y; graphics.append(g)
        place[f"line{k}"] = rep
        CS._G_OVERRIDE.append(M)
        try: taken.append(CS.title_geometry(g, M, W)["box"])
        finally: CS._G_OVERRIDE.pop()
    # lyrics
    ly = tx.get("lyrics") or {}
    if ly.get("on") and job.get("lyrics_lines"):
        y, rep = pick_y(B["lyrics"], 200, faces, 0, D, taken); place["lyrics"] = rep
        graphics.append({"id": "lyrics", "lines": job["lyrics_lines"], "yc": y, "t0": 0.0, "t1": D})
        taken.append([60, y - 100, W - 120, 200])
    # captions (faster-whisper words; original / music_bed audio only)
    cp = tx.get("captions") or {}; am = (card.get("audio") or {}).get("mode", "original")
    cap = None; cues = []
    if cp.get("on") and am in ("original", "music_bed"):
        ws = words if words is not None else words_for(job, cp.get("model") or "base", None if (tx.get("language") or "en") == "auto" else tx.get("language"))
        if ws:
            st = STYLE_ALIAS.get(cp.get("style"), cp.get("style")) or "yellow_pop"
            if st not in CS.SPEC: notes.append(f"caption style {st} unknown: yellow_pop used"); st = "yellow_pop"
            ch = int(CS.SPEC[st].get("size", 84) * 1.5)
            y, rep = pick_y(B["captions"], ch, faces, 0, D, taken); place["captions"] = rep
            cap = {"words": ws, "ucl_style": st, "style": st, "y": y, "ucl": {"words_per_page": int(cp.get("words_per_page") or 3), "emoji": {"enabled": False}}}
            cues = TX.cues(cap, D, M)
        else: notes.append("captions on but no speech found")
    elif cp.get("on"): notes.append(f"captions skipped: audio mode {am} has no speech")
    # logo
    logos = []; lg = (card.get("brand") or {}).get("logo") or {}
    if lg.get("file"):
        f = resolve_path(lg["file"], card); lp = MD.probe(f); lw = int(lg.get("width_px") or 200); lh = int(round(lp["h"] * lw / max(1, lp["w"])))
        place_ = lg.get("place") or "corner"
        if place_ == "template": logos.append({"file": f, "x": 0, "y": 0, "w": W, "t0": None, "t1": None, "opacity": 1.0})
        elif place_ == "bottom_banner":
            lw = int(lg.get("width_px") or 760); lh = int(round(lp["h"] * lw / max(1, lp["w"])))
            logos.append({"file": f, "x": (W - lw) // 2, "y": H - SAFE_BOTTOM - lh - 30, "w": lw, "t0": None, "t1": None, "opacity": float(lg.get("opacity") or 1.0)})
        elif place_ == "midroll_freeze":
            pass                                                     # placed with the freeze below
        else:
            corners = {"corner_tl": (60, SAFE_TOP + 10), "corner_tr": (W - lw - 150, SAFE_TOP + 10), "corner_bl": (60, H - SAFE_BOTTOM - lh - 20),
                       "corner_br": (W - lw - 150, H - SAFE_BOTTOM - lh - 20)}
            order = [place_] if place_ in corners else ["corner_tl", "corner_tr", "corner_bl", "corner_br"]
            order += [c for c in corners if c not in order]
            for cn in order:
                x, y = corners[cn]; box = [x, y, lw, lh]
                if not any(_overlaps(box, fb) for _, fb in faces) and not any(_overlaps(box, tb) for tb in taken): break
            else: notes.append("logo: every corner touches a face or text; first corner used"); cn = order[0]; x, y = corners[cn]
            logos.append({"file": f, "x": x, "y": y, "w": lw, "t0": None, "t1": None, "opacity": float(lg.get("opacity") or 1.0), "corner": cn})
    freezes = []
    if lg.get("file") and (lg.get("place") == "midroll_freeze"):
        fa = float(lg["freeze_at_s"]) if lg.get("freeze_at_s") is not None else round(D * 0.4, 2); fs = float(lg.get("freeze_s") or 1.5)
        spans, D2 = _insert_freeze(spans, fa, fs); D = D2
        f = resolve_path(lg["file"], card); lp = MD.probe(f); lw = int(lg.get("width_px") or 640); lh = int(round(lp["h"] * lw / max(1, lp["w"])))
        logos.append({"file": f, "x": (W - lw) // 2, "y": (H - lh) // 2, "w": lw, "t0": fa, "t1": fa + fs, "opacity": 1.0})
        freezes.append({"t0": fa, "t1": round(fa + fs, 3), "why": "card brand.logo midroll_freeze"})
        for g in graphics:                                           # text after the freeze shifts by its length
            if g.get("t1", 0) >= D - fs - 0.01: g["t1"] = D
        if cap: cap["words"] = [dict(w, s=w["s"] + (fs if w["s"] >= fa else 0), e=w["e"] + (fs if w["s"] >= fa else 0)) for w in cap["words"]]; cues = TX.cues(cap, D, M)
    # audio
    A = card.get("audio") or {}
    mode = {"mute_for_in_app_sound": "mute"}.get(am, am)
    if job.get("audio_mode"): mode = job["audio_mode"]
    aspans = [{"src": s["src"], "in": s["in"], "out": s["out"], "at": s["at"]} for s in spans if not s.get("freeze")] if mode in ("original", "music_bed") else []
    song = None
    if mode in ("song_replace", "music_bed"):
        song = {"file": job.get("song_file") or resolve_path(A.get("song_file") or (A.get("song_files") or [None])[0], card), "offset": float(job.get("song_offset", A.get("snippet_offset_s") or 0)),
                "gain_db": float(A.get("song_gain_db") or 0) if mode == "song_replace" else float(A.get("bed_gain_db") or -16), "duck": bool(A.get("duck", True)),
                "fade_out": 0.35 if mode == "song_replace" else 0.8}
    fade = {"audio_s": 0.25 if (mode == "original" and (card.get("edit") or {}).get("fades", True)) else 0.0, "video_s": 0.0}
    audio = {"mode": mode, "song": song, "spans": aspans, "gain_db": None, "mutes": [], "bleeps": [], "sfx": [], "music": None,
             "target": {"lufs": float(A.get("lufs") or -14), "tp": -1.5, "limit": 0.89, "two_pass": mode != "mute"}, "fade": fade}
    intent = [{"op": "layout", "switch": "card.frame.layout", "on": True, "why": f"{(card.get('frame') or {}).get('layout')} -> {L['id']}"},
              {"op": "audio", "switch": "card.audio.mode", "on": True, "why": mode},
              {"op": "title", "switch": "card.text.hook.on", "on": any(g["id"] == "title_box" for g in graphics), "why": hook or "no hook"},
              {"op": "captions", "switch": "card.text.captions.on", "on": bool(cap), "why": (cap or {}).get("ucl_style") or "off"}]
    sig = hashlib.sha256(json.dumps({"card": {k: v for k, v in card.items() if not str(k).startswith("_")}, "job": job}, sort_keys=True, default=str).encode()).hexdigest()
    edl = {"version": "ucl-edl-1", "clip": job.get("clip", "clip.mp4"), "renderer": "repo",
           "canvas": {"w": W, "h": H, "fps": fps, "format": "9:16"}, "duration": round(D, 3),
           "source": {"path": spans[0]["src"], "w": pr["w"], "h": pr["h"]}, "fonts_dir": FONTS_DIR,
           "video": {"spans": spans, "crop": None, "prescale": None, "normalize": len({s["src"] for s in spans}) > 1},
           "layout": L, "title": None, "captions": {"enabled": bool(cap), "style": (cap or {}).get("ucl_style"), "y": (cap or {}).get("y"), "cues": cues, "plan": cap},
           "graphics": [dict(g, drawn_by="repo") for g in graphics], "overlays": [], "logos": logos, "effects": [], "text": None,
           "audio": audio, "freezes": freezes, "intent": intent, "render": {"threads": 0},
           "unsupported": [], "unhonoured": [], "notes": notes, "placement": place,
           "provenance": {"plan_sha256": sig, "card": card.get("slug"), "framing": L["id"], "font_engine": False}}
    tb = next((g for g in graphics if g["id"] == "title_box"), None)
    if tb: edl["title"] = {"text": tb["text"], "t0": tb["t0"], "t1": tb["t1"], "box": None, "yc": tb["yc"], "style": tb["style"]}
    return edl, notes


def _insert_freeze(spans, at, secs):
    """split the span holding output time `at` and insert a freeze of `secs` (one frame held) -> (spans, new duration)."""
    out, t = [], 0.0
    for s in spans:
        n = s["out"] - s["in"]
        if s["at"] <= at < s["at"] + n and not s.get("freeze"):
            cut = s["in"] + (at - s["at"])
            if cut - s["in"] > 0.05: out.append(dict(s, out=round(cut, 3)))
            out.append(dict(s, **{"in": round(cut, 3), "out": round(cut + secs, 3), "freeze": True}))
            if s["out"] - cut > 0.05: out.append(dict(s, **{"in": round(cut, 3)}))
        else: out.append(dict(s))
    t = 0.0
    for s in out: s["at"] = round(t, 3); t += s["out"] - s["in"]
    return out, round(t, 3)
