"""Video layouts of the repo renderer: EDL `layout` -> ffmpeg filter lines from [vc] (the concatenated source spans at source
size, output clock) to the canvas W x H (EDL canvas: 9:16 1080x1920 by default, 16:9 / 1:1 / 4:5 with spec output.aspect).
The EDL already holds the geometry for its canvas (bulk/edl.py adapts the router's 9:16 geometry); these functions only
draw it. At 1080 x 1920 every filter string is the same as before the canvas became a parameter (tests compare them).

  facecam_screen  cam crop on top (one size, a position per beat), router window below (native / zoom-to-focus segments /
                  fit inside / padded). Same filter text as bulk/render_bridge.py split() (the engine path today), built
                  from the same helpers (window_filter, segments_filter, fit_tail, expr).
  full_source     the whole source frame (minus a measured border) fitted inside the canvas over a blurred fill of itself
                  (facecam_screen at 16:9: the cam is already in the source picture).
  face_crop       the engine's single-speaker layout drawn here: a canvas-aspect crop of the full (border-trimmed) source
                  height centred on the face x (one value or per shot [[t_out, cx], ...]), scaled to the canvas. The source
                  border (uniform rows / columns at the frame edge, render_bridge measures them) is never shown.
  blur_fit        the engine's wide-shot layout drawn here: whole (border-trimmed) frame fitted to the canvas width over a
                  blurred, darkened copy of itself.
  full_frame      canvas-aspect crop following the main face (router path, eased keys on the output clock).
  sports_follow   same drawing as full_frame (the router's path follows the action).
  podcast_split   split: seat crops stacked (portrait canvas) or side by side (landscape); active_speaker: a crop that cuts
                  (no ease) between the speakers.
  gaming_facecam  cam crop panel (cam_h) on top or bottom + gameplay crop (path) for the rest; no cam = gameplay only.
  passthrough     whole frame scaled to the canvas width: centre crop when taller, blurred (or black) pad when shorter.
Several shots with different layouts in one clip: one chain per output segment (split + trim + setpts), then concat."""
from ..render_bridge import expr, fit_tail, segments_filter, window_filter

OUT_W, OUT_H = 1080, 1920
DRAWN = ("facecam_screen", "full_frame", "sports_follow", "podcast_split", "gaming_facecam", "passthrough")
WHOLE = ("full_source", "face_crop", "blur_fit")          # whole-clip layouts drawn here (no router segments)


def even(v): return int(v) // 2 * 2


def step_expr(keys, i):
    """Hard cuts between keyframes (no ease): value of the last key at or before t."""
    if len({k[i] for k in keys}) <= 1: return str(int(keys[0][i]))
    e = str(int(keys[-1][i]))
    for (_, *a), (t1, *_b) in reversed(list(zip(keys, keys[1:]))):
        e = f"if(lt(t\\,{t1:.3f})\\,{int(a[i - 1])}\\,{e})"
    return f"'{e}'"


def pad_chain(inp, out, win, pw, ph, keys=None):
    """Window smaller than the panel (no zoom): crop at <= 1:1, centred over a blurred, darkened fill of itself."""
    xs = expr(keys, 1) if keys else str(win["x"]); ys = expr(keys, 2) if keys else str(win["y"])
    return [f"[{inp}]crop={win['w']}:{win['h']}:{xs}:{ys},split[{out}a][{out}b]",
            f"[{out}a]scale={pw}:{ph}:force_original_aspect_ratio=increase,crop={pw}:{ph},boxblur=20:2,eq=brightness=-0.10[{out}g]",
            f"[{out}b]scale={win['dw']}:{win['dh']}:flags=lanczos[{out}f]",
            f"[{out}g][{out}f]overlay=x=(W-w)/2:y=(H-h)/2[{out}]"]


def facecam_screen(inp, out, L, fps, W=OUT_W, H=OUT_H):
    """L: {seam, cam: {w, h, keys [(t, x, y)]}, window: {...}, keys, segments}. -> filter lines [inp] -> [out]."""
    seam = int(L["seam"]); cam = L["cam"]; cw, ch = int(cam["w"]), int(cam["h"])
    ck = cam.get("keys") or [(0, cam.get("x", 0), cam.get("y", 0))]
    if len({(k[1], k[2]) for k in ck}) > 1:
        ex = lambda i: "'" + "".join(f"if(lt(t\\,{t1:.3f})\\,{a[i]}\\," for a, (t1, _, _) in zip(ck, ck[1:])) + str(ck[-1][i]) + ")" * (len(ck) - 1) + "'"
        cx, cy = ex(1), ex(2)
    else: cx, cy = ck[0][1], ck[0][2]
    win = L["window"]; ph = H - seam
    if L.get("segments"): low = segments_filter(f"{out}c2", f"{out}gm", L["segments"], W, ph)
    elif win.get("pad"): low = pad_chain(f"{out}c2", f"{out}gm", win, W, ph, L.get("keys"))
    else: low = window_filter(f"{out}c2", f"{out}gm", win, ph, L.get("keys"), W)
    return [f"[{inp}]fps={fps},split[{out}c1][{out}c2]",
            f"[{out}c1]crop={cw}:{ch}:{cx}:{cy},scale={W}:{seam}:flags=lanczos,unsharp=5:5:0.7:5:5:0,eq=contrast=1.05:saturation=1.1[{out}cam]",
            *low, f"[{out}cam][{out}gm]vstack[{out}]"]


def _border_crop(L):
    """Source rect without the measured border: (x, y, w, h) even, or None (no border)."""
    b = L.get("border") or {}; sw, sh = int(L["src_w"]), int(L["src_h"])
    l, t = -(-int(b.get("left", 0)) // 2) * 2, -(-int(b.get("top", 0)) // 2) * 2
    r, bo = -(-int(b.get("right", 0)) // 2) * 2, -(-int(b.get("bottom", 0)) // 2) * 2
    if not (l or t or r or bo): return None
    return l, t, even(sw - l - r), even(sh - t - bo)


def _fit_over_blur(inp, out, W, H, sw, sh):
    """[inp] (sw x sh) shown whole, centred, over a blurred darkened cover of itself -> [out] W x H."""
    s = min(W / float(sw), H / float(sh)); fw, fh = min(W, max(2, even(sw * s))), min(H, max(2, even(sh * s)))
    if (fw, fh) == (W, H): return [f"[{inp}]scale={W}:{H}:flags=lanczos,setsar=1[{out}]"]
    return [f"[{inp}]split[{out}a][{out}b]",
            f"[{out}a]scale={W}:{H}:force_original_aspect_ratio=increase:flags=bilinear,crop={W}:{H},boxblur=24:2,eq=brightness=-0.06:saturation=0.9[{out}bg]",
            f"[{out}b]scale={fw}:{fh}:flags=lanczos[{out}fg]",
            f"[{out}bg][{out}fg]overlay=({W}-{fw})/2:({H}-{fh})/2,setsar=1[{out}]"]


def full_source(inp, out, L, fps, W=OUT_W, H=OUT_H):
    bc = _border_crop(L); sw, sh = (bc[2], bc[3]) if bc else (int(L["src_w"]), int(L["src_h"]))
    pre = [f"[{inp}]fps={fps}" + (f",crop={bc[2]}:{bc[3]}:{bc[0]}:{bc[1]}" if bc else "") + f"[{out}s]"]
    return pre + _fit_over_blur(f"{out}s", out, W, H, sw, sh)


def face_crop(inp, out, L, fps, W=OUT_W, H=OUT_H):
    """Canvas-aspect crop of the full source height (border trimmed) at the face x; per-shot x when faces_cx is a list."""
    bc = _border_crop(L) or (0, 0, even(int(L["src_w"])), even(int(L["src_h"])))
    bx, by, bw, bh = bc
    cw = even(round(bh * W / float(H))); ch = bh
    if cw > bw: cw = bw; ch = even(round(cw * H / float(W)))
    X = lambda c: int(max(bx, min(bx + bw - cw, float(c) - cw / 2)))
    fc = L.get("faces_cx")
    if isinstance(fc, (list, tuple)) and fc and isinstance(fc[0], (list, tuple)):
        segs = sorted((float(t), float(c)) for t, c in fc); x = str(X(segs[-1][1]))
        for (t, c), (t2, _) in reversed(list(zip(segs, segs[1:]))): x = f"if(lt(t\\,{t2:.3f})\\,{X(c)}\\,{x})"
        x = f"'{x}'"
    else: x = X(fc if fc is not None else bx + bw / 2)
    y = by + (bh - ch) // 2 // 2 * 2
    return [f"[{inp}]fps={fps},crop={cw}:{ch}:{x}:{y},scale={W}:{H}:flags=lanczos[{out}]"]


def blur_fit(inp, out, L, fps, W=OUT_W, H=OUT_H):
    """Whole (border-trimmed) frame at the canvas width, centred over a blurred, darkened cover of itself."""
    bc = _border_crop(L); sw, sh = (bc[2], bc[3]) if bc else (int(L["src_w"]), int(L["src_h"]))
    fh = min(H, max(2, even(sh * W / float(sw))))
    return [f"[{inp}]fps={fps}" + (f",crop={bc[2]}:{bc[3]}:{bc[0]}:{bc[1]}" if bc else "") + f",split[{out}a][{out}b]",
            f"[{out}a]scale=-2:{H},crop={W}:{H},boxblur=24:2,eq=brightness=-0.08[{out}bg]",
            f"[{out}b]scale={W}:{fh}:flags=lanczos[{out}fg]",
            f"[{out}bg][{out}fg]overlay=x=0:y=(H-h)/2[{out}]"]


def _crop_keys(seg):
    k = seg.get("keys") or [(0.0, seg.get("x", 0), seg.get("y", 0))]
    return k


def follow_crop(inp, out, seg, pw=OUT_W, ph=OUT_H, hard=False):
    """w x h source crop moving along keys (eased between keys by the EDL sampling; hard = step) -> pw x ph."""
    k = _crop_keys(seg); f = step_expr if hard else expr
    xs = f(k, 1) if len({kk[1] for kk in k}) > 1 else str(even(k[0][1]))
    ys = f(k, 2) if len({kk[2] for kk in k}) > 1 else str(even(k[0][2]))
    return [f"[{inp}]crop={even(seg['w'])}:{even(seg['h'])}:{xs}:{ys},scale={pw}:{ph}:flags=lanczos,setsar=1[{out}]"]


def passthrough(inp, out, seg, W=OUT_W, H=OUT_H):
    sw, sh = int(seg["src_w"]), int(seg["src_h"])
    if seg.get("fit") == "crop":
        return [f"[{inp}]crop={even(sw)}:{even(seg['h'])}:0:{even(seg.get('y', 0))},scale={W}:{H}:flags=lanczos,setsar=1[{out}]"]
    fh = min(H, max(2, even(sh * W / sw)))
    if seg.get("fit") == "black_pad":
        return [f"[{inp}]scale={W}:{fh}:flags=lanczos,pad={W}:{H}:0:(oh-ih)/2:color=black,setsar=1[{out}]"]
    return [f"[{inp}]split[{out}a][{out}b]",
            f"[{out}a]scale={W}:{H}:force_original_aspect_ratio=increase:flags=bilinear,crop={W}:{H},boxblur=24:2,eq=brightness=-0.06:saturation=0.9[{out}bg]",
            f"[{out}b]scale={W}:{fh}:flags=lanczos[{out}fg]",
            f"[{out}bg][{out}fg]overlay=0:({H}-{fh})/2,setsar=1[{out}]"]


def podcast_split(inp, out, seg, W=OUT_W, H=OUT_H):
    if seg.get("mode") == "active_speaker": return follow_crop(inp, out, seg, W, H, hard=True)
    ps = seg["panels"]; n = len(ps); lines = [f"[{inp}]split={n}" + "".join(f"[{out}p{k}]" for k in range(n))]
    side = W > H                                                     # landscape canvas: seats side by side
    for k, p in enumerate(ps):
        x1, y1, x2, y2 = [int(v) for v in p["box"]]; o = p["out"]
        size = f"{int(o[2]) - int(o[0])}:{H}" if side else f"{W}:{int(o[3]) - int(o[1])}"
        lines.append(f"[{out}p{k}]crop={even(x2 - x1)}:{even(y2 - y1)}:{even(x1)}:{even(y1)},scale={size}:flags=lanczos,setsar=1[{out}q{k}]")
    lines.append("".join(f"[{out}q{k}]" for k in range(n)) + f"{'hstack' if side else 'vstack'}=inputs={n}[{out}]")
    return lines


def gaming_facecam(inp, out, seg, W=OUT_W, H=OUT_H):
    cam_h = int(seg.get("cam_h") or 0)
    if not cam_h or not seg.get("cam"): return follow_crop(inp, out, seg, W, H)
    x1, y1, x2, y2 = [int(v) for v in seg["cam"]]; ph = H - cam_h
    lines = [f"[{inp}]split[{out}c1][{out}c2]",
             f"[{out}c1]crop={even(x2 - x1)}:{even(y2 - y1)}:{even(x1)}:{even(y1)},scale={W}:{cam_h}:flags=lanczos,setsar=1[{out}cam]",
             *follow_crop(f"{out}c2", f"{out}gp", seg, W, ph)]
    top, bot = (f"[{out}gp]", f"[{out}cam]") if seg.get("cam_position") == "bottom" else (f"[{out}cam]", f"[{out}gp]")
    return lines + [f"{top}{bot}vstack[{out}]"]


def segment_chain(inp, out, seg, fps, W=OUT_W, H=OUT_H):
    k = seg["layout"]
    if k == "facecam_screen": return facecam_screen(inp, out, seg, fps, W, H)
    if k in ("full_frame", "sports_follow"): return follow_crop(inp, out, seg, W, H)
    if k == "podcast_split": return podcast_split(inp, out, seg, W, H)
    if k == "gaming_facecam": return gaming_facecam(inp, out, seg, W, H)
    if k == "passthrough": return passthrough(inp, out, seg, W, H)
    raise ValueError(f"layout {k!r} is not drawn by the repo renderer")


def build(L, fps, inp="vc", out="st", W=OUT_W, H=OUT_H, add_file=None):
    """EDL layout -> filter lines [inp] -> [out] (W x H, the EDL canvas). add_file(path, stream_loop) -> input index
    (filler_split only)."""
    if L["id"] in CARD_FN: return CARD_FN[L["id"]](inp, out, L, fps, W, H)
    if L["id"] == "filler_split": return filler_split(inp, out, L, fps, W, H, add_file)
    if L["id"] == "facecam_screen": return facecam_screen(inp, out, L, fps, W, H)
    if L["id"] == "full_source": return full_source(inp, out, L, fps, W, H)
    if L["id"] == "face_crop": return face_crop(inp, out, L, fps, W, H)
    if L["id"] == "blur_fit": return blur_fit(inp, out, L, fps, W, H)
    segs = L["segments"]
    if len(segs) == 1: return [f"[{inp}]fps={fps}[{out}in]"] + segment_chain(f"{out}in", out, segs[0], fps, W, H)
    n = len(segs); lines = [f"[{inp}]fps={fps},split={n}" + "".join(f"[{out}i{k}]" for k in range(n))]
    for k, sg in enumerate(segs):
        tr = f"trim=start={sg['t0']:.3f}" + (f":end={segs[k + 1]['t0']:.3f}" if k < n - 1 else "")
        lines.append(f"[{out}i{k}]{tr},setpts=PTS-STARTPTS[{out}t{k}]")
        lines += segment_chain(f"{out}t{k}", f"{out}s{k}", dict(sg, keys=[(t - sg["t0"], x, y) for t, x, y in sg.get("keys") or []] or None), fps, W, H)
    lines.append("".join(f"[{out}s{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=0[{out}]")
    return lines


# ------------------------------------------------------------------ geometry for another canvas (bulk/edl.py adapt)
def _clamp(v, lo, hi): return max(lo, min(hi, v))


def adapt_crop(w, h, keys, sw, sh, W, H, rect=None, anchor="centre", keep="h"):
    """A crop (w x h source px, keys [(t, x, y)]) re-cut to the aspect W / H: same centre (anchor top: same top), inside
    rect (x, y, w, h; default the source). keep h: the height is kept when the new width fits (a follow crop of the full
    frame); keep w: the width (the content) is kept when the new height fits (a window over a page column); keep inside:
    never larger than the old crop on either side (a cam crop: no neighbour pixels). -> (w', h', keys')."""
    rx, ry, rw, rh = rect or (0, 0, sw, sh)
    if keep == "inside":
        if w / float(h) < W / float(H): nw = even(w); nh = even(round(nw * H / float(W)))
        else: nh = even(h); nw = even(round(nh * W / float(H)))
    elif keep == "w":
        nw = min(even(w), even(rw)); nh = even(round(nw * H / float(W)))
        if nh > rh: nh = even(rh); nw = min(even(rw), even(round(nh * W / float(H))))
    else:
        nh = min(even(h), even(rh)); nw = even(round(nh * W / float(H)))
        if nw > rw: nw = even(rw); nh = min(even(rh), even(round(nw * H / float(W))))
    out = []
    for t, x, y in keys or [(0.0, 0, 0)]:
        cx = x + w / 2.0; ny = (y if anchor == "top" else y + (h - nh) / 2.0)
        out.append((t, even(_clamp(cx - nw / 2.0, rx, rx + rw - nw)), even(_clamp(ny, ry, ry + rh - nh))))
    return nw, nh, out


def adapt_facecam(L, W, H, sw, sh, cam_max_share=0.42):
    """facecam_screen geometry (9:16) -> the same layout stacked on W x H: cam panel height = the cam crop's own height at
    the canvas width, capped at cam_max_share x H (the crop is cut to the new panel aspect around its centre); window /
    segment crops keep their source width (their content) and get the new panel height (top kept for page columns,
    centre for media); fit-inside segments get a new fit scale."""
    import copy
    L = copy.deepcopy(L); cam = L["cam"]; cw, ch = int(cam["w"]), int(cam["h"])
    cam_h = min(even(W * ch / float(cw)), even(cam_max_share * H))
    ncw, nch, ck = adapt_crop(cw, ch, [tuple(k) for k in cam.get("keys") or [(0.0, cam.get("x", 0), cam.get("y", 0))]], sw, sh, W, cam_h, keep="inside")
    cam.update(w=ncw, h=nch, keys=[list(k) for k in ck]); L["seam"] = cam_h; ph = H - cam_h
    def recut(sg):
        w, h = int(sg["w"]), int(sg["h"]); top = sg.get("kind") not in ("Video", "Media", "Image")
        nw, nh, ks = adapt_crop(w, h, [tuple(k) for k in sg.get("keys") or [(0.0, sg.get("x", 0), sg.get("y", 0))]], sw, sh, W, ph,
                                anchor="top" if top else "centre", keep="w")
        if sg.get("fit"):                                        # shown whole: same crop, new fit scale inside the new panel
            s = min(W / float(w), ph / float(h), float(sg.get("s") or 9)); sg["fit"] = dict(sg["fit"], s=round(s, 4))
            sg["s"] = round(s, 4); return sg
        sg.update(w=nw, h=nh, keys=[list(k) for k in ks], s=round(W / float(nw), 4))
        if sg.get("side_fill") and nw != w: sg["side_fill"] = None    # page-colour fill was sized for the old width
        return sg
    if L.get("segments"): L["segments"] = [recut(dict(sg)) for sg in L["segments"]]
    win = dict(L.get("window") or {})
    if win.get("w"):
        k0 = [tuple(k) for k in (L.get("keys") or [(0.0, win.get("x", 0), win.get("y", 0))])]
        r = recut(dict(win, keys=k0, kind="Column"))
        win.update(w=r["w"], h=r["h"], s=r.get("s"), fit=r.get("fit"), side_fill=r.get("side_fill"), dw=W, dh=ph, pad=False)
        if r.get("keys"): win.update(x=r["keys"][0][1], y=r["keys"][0][2]); L["keys"] = r["keys"] if L.get("keys") else None
        L["window"] = win
    L["adapted"] = {"canvas": [W, H], "cam_h": cam_h, "from_seam": int((L.get("adapted") or {}).get("from_seam") or 0)}
    return L


def adapt_segment(sg, W, H, rect=None):
    """A router geometry segment (9:16) -> canvas W x H."""
    import copy
    sg = copy.deepcopy(sg); sw, sh = int(sg["src_w"]), int(sg["src_h"]); k = sg["layout"]
    if k in ("full_frame", "sports_follow") or (k == "podcast_split" and sg.get("mode") == "active_speaker") or (k == "gaming_facecam" and not sg.get("cam")):
        nw, nh, ks = adapt_crop(int(sg["w"]), int(sg["h"]), [tuple(x) for x in sg.get("keys") or [(0.0, 0, 0)]], sw, sh, W, H, rect)
        sg.update(w=nw, h=nh, keys=[list(x) for x in ks])
    elif k == "podcast_split":
        n = len(sg["panels"]); side = W > H; pw, ph = (W // n // 2 * 2, H) if side else (W, H // n // 2 * 2)
        for i, p in enumerate(sg["panels"]):
            x1, y1, x2, y2 = [int(v) for v in p["box"]]
            nw, nh, ks = adapt_crop(x2 - x1, y2 - y1, [(0.0, x1, y1)], sw, sh, pw, ph, rect)
            p["box"] = [ks[0][1], ks[0][2], ks[0][1] + nw, ks[0][2] + nh]
            p["out"] = [i * pw, 0, (i + 1) * pw, H] if side else [0, i * ph, W, (i + 1) * ph]
    elif k == "gaming_facecam":
        cam_h = min(even(int(sg.get("cam_h") or 0) * H / 1920.0), even(0.5 * H)); sg["cam_h"] = cam_h
        nw, nh, ks = adapt_crop(int(sg["w"]), int(sg["h"]), [tuple(x) for x in sg.get("keys") or [(0.0, 0, 0)]], sw, sh, W, H - cam_h, rect)
        sg.update(w=nw, h=nh, keys=[list(x) for x in ks])
    return sg


# ------------------------------------------------------------------ card layouts (bulk/card_edl.py; docs/CARD_SCHEMA.md)
# Whole-clip layouts the card path asks for. Every one draws [inp] (the concatenated spans at the EDL source size) to
# exactly W x H. Geometry is decided in bulk/card_edl.py (faces, cam box, speakers) and carried in the layout dict.
CARD_LAYOUTS = ("card_facecam", "center_crop", "subject_track", "blur_fill", "bars", "square_box", "two_speaker", "filler_split", "as_is")
SHARP = "unsharp=5:5:0.6:5:5:0"


def _sharp(L, scale):
    return ("," + SHARP) if L.get("sharpen", True) and scale > 1.15 else ""


def center_crop(inp, out, L, fps, W=OUT_W, H=OUT_H):
    """Canvas-aspect crop of the full source height at crop_x (0..1 = centre of the crop across the frame; default 0.5)."""
    sw, sh = int(L["src_w"]), int(L["src_h"])
    cw = min(sw, even(round(sh * W / float(H)))); ch = sh if cw < sw else min(sh, even(round(sw * H / float(W))))
    cx = float(L.get("crop_x") if L.get("crop_x") is not None else 0.5) * sw
    x = even(max(0, min(sw - cw, cx - cw / 2))); y = even((sh - ch) / 2)
    return [f"[{inp}]fps={fps},crop={cw}:{ch}:{x}:{y},scale={W}:{H}:flags=lanczos{_sharp(L, W / float(cw))},setsar=1[{out}]"]


def subject_track(inp, out, L, fps, W=OUT_W, H=OUT_H):
    """Canvas-aspect crop following the subject: keys [(t, x, y)] (bulk/media.subject_path: dead zone, max pan speed,
    reset at cuts), piecewise-linear between keys."""
    sw, sh = int(L["src_w"]), int(L["src_h"])
    cw = min(sw, even(round(sh * W / float(H)))); ch = sh if cw < sw else even(round(cw * H / float(W)))
    seg = {"w": cw, "h": ch, "keys": L.get("keys") or [(0.0, even((sw - cw) / 2), 0)]}
    k = seg["keys"]; xs = expr(k, 1) if len({kk[1] for kk in k}) > 1 else str(even(k[0][1]))
    return [f"[{inp}]fps={fps},crop={cw}:{ch}:{xs}:{even((sh - ch) / 2)},scale={W}:{H}:flags=lanczos{_sharp(L, W / float(cw))},setsar=1[{out}]"]


def blur_fill(inp, out, L, fps, W=OUT_W, H=OUT_H):
    """Whole frame at the canvas width (or height for tall sources), centred over a low-res blurred, darkened copy
    (gblur on a 1/4-size copy: the cheap path measured in formats.md 3.1c). fg_y = top of the picture (default centred)."""
    sw, sh = int(L["src_w"]), int(L["src_h"])
    s = min(W / float(sw), H / float(sh)); fw, fh = min(W, even(sw * s)), min(H, even(sh * s))
    y = L.get("fg_y"); y = (H - fh) // 2 if y is None else int(y)
    bw, bh = W // 4, H // 4
    return [f"[{inp}]fps={fps},split[{out}a][{out}b]",
            f"[{out}a]scale={bw}:{bh}:force_original_aspect_ratio=increase:flags=bilinear,crop={bw}:{bh},gblur=sigma=12,scale={W}:{H}:flags=bilinear,eq=brightness=-0.13:saturation=0.85[{out}bg]",
            f"[{out}b]scale={fw}:{fh}:flags=lanczos{_sharp(L, s)}[{out}fg]",
            f"[{out}bg][{out}fg]overlay=x=({W}-{fw})/2:y={y},setsar=1[{out}]"]


def bars(inp, out, L, fps, W=OUT_W, H=OUT_H):
    """Letterbox: whole frame at the canvas width on a flat colour (default black); the bars above / below carry text
    (placed by bulk/card_edl.py in the bar rects reported by bar_rects())."""
    sw, sh = int(L["src_w"]), int(L["src_h"]); fh = min(H, even(sh * W / float(sw)))
    y = L.get("fg_y"); y = even((H - fh) / 2) if y is None else int(y)
    col = L.get("colour", "black")
    return [f"[{inp}]fps={fps},scale={W}:{fh}:flags=lanczos{_sharp(L, W / float(sw))},pad={W}:{H}:0:{y}:color={col},setsar=1[{out}]"]


def bar_rects(L, W=OUT_W, H=OUT_H):
    """-> (top bar [x, y, w, h], bottom bar) of the bars / square_box / blur_fill layouts (output px)."""
    sw, sh = int(L["src_w"]), int(L["src_h"])
    if L["id"] == "square_box": fh = int(L.get("box", W)); y = int(L.get("box_y", (H - fh) // 2))
    else:
        s = min(W / float(sw), H / float(sh)); fh = min(H, even(sh * s)); y = L.get("fg_y"); y = (H - fh) // 2 if y is None else int(y)
    return [0, 0, W, y], [0, y + fh, W, H - y - fh]


def square_box(inp, out, L, fps, W=OUT_W, H=OUT_H):
    """Centre square of the source (crop_x moves it) scaled to box x box (default the canvas width) on a flat colour."""
    sw, sh = int(L["src_w"]), int(L["src_h"]); sq = even(min(sw, sh)); box = even(int(L.get("box", W)))
    cx = float(L.get("crop_x") if L.get("crop_x") is not None else 0.5) * sw
    x = even(max(0, min(sw - sq, cx - sq / 2))); y = even((sh - sq) / 2)
    by = int(L.get("box_y", (H - box) // 2)); col = L.get("colour", "black")
    return [f"[{inp}]fps={fps},crop={sq}:{sq}:{x}:{y},scale={box}:{box}:flags=lanczos{_sharp(L, box / float(sq))},pad={W}:{H}:{(W - box) // 2}:{by}:color={col},setsar=1[{out}]"]


def two_speaker(inp, out, L, fps, W=OUT_W, H=OUT_H):
    """Two face crops stacked (top = panels[0]); each panel W x H/2, crop boxes [x, y, w, h] already at that aspect."""
    ps = L["panels"]; ph = even(H / 2)
    lines = [f"[{inp}]fps={fps},split=2[{out}p0][{out}p1]"]
    for k, p in enumerate(ps[:2]):
        x, y, w, h = [even(v) for v in p]
        lines.append(f"[{out}p{k}]crop={w}:{h}:{x}:{y},scale={W}:{ph if k == 0 else H - ph}:flags=lanczos{_sharp(L, W / float(w))},setsar=1[{out}q{k}]")
    lines.append(f"[{out}q0][{out}q1]vstack=inputs=2[{out}]")
    return lines


def filler_split(inp, out, L, fps, W=OUT_W, H=OUT_H, add_file=None):
    """Content on top (canvas-width crop of the centre, top_h = (1 - share) x H), a SUPPLIED filler clip below (looped,
    muted, centre-cropped to its panel). Never drawn without a filler file (bulk/card.py refuses the card)."""
    if not (L.get("filler") and add_file): raise ValueError("filler_split needs a supplied filler asset")
    sw, sh = int(L["src_w"]), int(L["src_h"]); th = even(H * (1 - float(L.get("share", 0.4)))); bh = H - th
    cw = min(sw, even(sh * W / float(th))); ch = min(sh, even(cw * th / float(W)))
    cx = float(L.get("crop_x") if L.get("crop_x") is not None else 0.5) * sw; x = even(max(0, min(sw - cw, cx - cw / 2)))
    i = add_file(L["filler"], stream_loop=True)
    return [f"[{inp}]fps={fps},crop={cw}:{ch}:{x}:{even((sh - ch) / 2)},scale={W}:{th}:flags=lanczos{_sharp(L, W / float(cw))},setsar=1[{out}t]",
            f"[{i}:v]fps={fps},scale={W}:{bh}:force_original_aspect_ratio=increase:flags=bilinear,crop={W}:{bh},setsar=1,setpts=PTS-STARTPTS[{out}f]",
            f"[{out}t][{out}f]vstack=inputs=2:shortest=1[{out}]"]


def as_is(inp, out, L, fps, W=OUT_W, H=OUT_H):
    """Whole frame fitted inside the canvas on a flat colour (a 9:16 source is just scaled)."""
    sw, sh = int(L["src_w"]), int(L["src_h"]); s = min(W / float(sw), H / float(sh)); fw, fh = min(W, even(sw * s)), min(H, even(sh * s))
    col = L.get("colour", "black")
    return [f"[{inp}]fps={fps},scale={fw}:{fh}:flags=lanczos,pad={W}:{H}:({W}-{fw})/2:({H}-{fh})/2:color={col},setsar=1[{out}]"]


def card_facecam(inp, out, L, fps, W=OUT_W, H=OUT_H):
    """facecam_screen for the card path: cam box [x, y, w, h] (card frame.cam_box or bulk/media.cam_box) cut to the panel
    aspect and fixed on top (seam px tall); the screen below = a window of the frame outside the cam box at native scale
    (window w x h source px, scaled only when the source is narrower than the canvas), constant position (pans none).
    Geometry from bulk/card_edl.facecam_geometry (cam never inside the window)."""
    seam = int(L["seam"]); cx, cy, cw, ch = [even(v) for v in L["cam_rect"]]; wx, wy, ww, wh = [even(v) for v in L["window_rect"]]
    return [f"[{inp}]fps={fps},split[{out}c1][{out}c2]",
            f"[{out}c1]crop={cw}:{ch}:{cx}:{cy},scale={W}:{seam}:flags=lanczos,{SHARP},setsar=1[{out}cam]",
            f"[{out}c2]crop={ww}:{wh}:{wx}:{wy},scale={W}:{H - seam}:flags=lanczos{_sharp(L, W / float(ww))},setsar=1[{out}gm]",
            f"[{out}cam][{out}gm]vstack[{out}]"]


CARD_FN = {"card_facecam": card_facecam, "center_crop": center_crop, "subject_track": subject_track, "blur_fill": blur_fill, "bars": bars,
           "square_box": square_box, "two_speaker": two_speaker, "as_is": as_is}
