"""Video layouts of the repo renderer: EDL `layout` -> ffmpeg filter lines from [vc] (the concatenated source spans at source
size, output clock) to a 1080 x 1920 picture.

  facecam_screen  cam crop on top (one size, a position per beat), router window below (native / zoom-to-focus segments /
                  fit inside / padded). Same filter text as bulk/render_bridge.py split() (the engine path today), built
                  from the same helpers (window_filter, segments_filter, fit_tail, expr).
  full_frame      9:16 crop following the main face, scaled to 1080 x 1920 (router path, eased keys on the output clock).
  sports_follow   same drawing as full_frame (the router's path follows the action).
  podcast_split   split: two seat crops stacked 1080 x 960 each; active_speaker: a 9:16 crop that cuts (no ease) between
                  the speakers.
  gaming_facecam  cam crop panel (cam_h) on top or bottom + gameplay crop (path) for the rest; no cam = gameplay only.
  passthrough     whole frame scaled to 1080 wide: centre crop when taller than 9:16, blurred (or black) pad when shorter.
Several shots with different layouts in one clip: one chain per output segment (split + trim + setpts), then concat."""
from ..render_bridge import expr, fit_tail, segments_filter, window_filter

OUT_W, OUT_H = 1080, 1920
DRAWN = ("facecam_screen", "full_frame", "sports_follow", "podcast_split", "gaming_facecam", "passthrough")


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


def facecam_screen(inp, out, L, fps):
    """L: {seam, cam: {w, h, keys [(t, x, y)]}, window: {...}, keys, segments}. -> filter lines [inp] -> [out]."""
    seam = int(L["seam"]); cam = L["cam"]; cw, ch = int(cam["w"]), int(cam["h"])
    ck = cam.get("keys") or [(0, cam.get("x", 0), cam.get("y", 0))]
    if len({(k[1], k[2]) for k in ck}) > 1:
        ex = lambda i: "'" + "".join(f"if(lt(t\\,{t1:.3f})\\,{a[i]}\\," for a, (t1, _, _) in zip(ck, ck[1:])) + str(ck[-1][i]) + ")" * (len(ck) - 1) + "'"
        cx, cy = ex(1), ex(2)
    else: cx, cy = ck[0][1], ck[0][2]
    win = L["window"]; ph = OUT_H - seam
    if L.get("segments"): low = segments_filter(f"{out}c2", f"{out}gm", L["segments"], OUT_W, ph)
    elif win.get("pad"): low = pad_chain(f"{out}c2", f"{out}gm", win, OUT_W, ph, L.get("keys"))
    else: low = window_filter(f"{out}c2", f"{out}gm", win, ph, L.get("keys"))
    return [f"[{inp}]fps={fps},split[{out}c1][{out}c2]",
            f"[{out}c1]crop={cw}:{ch}:{cx}:{cy},scale={OUT_W}:{seam}:flags=lanczos,unsharp=5:5:0.7:5:5:0,eq=contrast=1.05:saturation=1.1[{out}cam]",
            *low, f"[{out}cam][{out}gm]vstack[{out}]"]


def _crop_keys(seg):
    k = seg.get("keys") or [(0.0, seg.get("x", 0), seg.get("y", 0))]
    return k


def follow_crop(inp, out, seg, pw=OUT_W, ph=OUT_H, hard=False):
    """w x h source crop moving along keys (eased between keys by the EDL sampling; hard = step) -> pw x ph."""
    k = _crop_keys(seg); f = step_expr if hard else expr
    xs = f(k, 1) if len({kk[1] for kk in k}) > 1 else str(even(k[0][1]))
    ys = f(k, 2) if len({kk[2] for kk in k}) > 1 else str(even(k[0][2]))
    return [f"[{inp}]crop={even(seg['w'])}:{even(seg['h'])}:{xs}:{ys},scale={pw}:{ph}:flags=lanczos,setsar=1[{out}]"]


def passthrough(inp, out, seg):
    W, H = int(seg["src_w"]), int(seg["src_h"])
    if seg.get("fit") == "crop":
        return [f"[{inp}]crop={even(W)}:{even(seg['h'])}:0:{even(seg.get('y', 0))},scale={OUT_W}:{OUT_H}:flags=lanczos,setsar=1[{out}]"]
    fh = min(OUT_H, max(2, even(H * OUT_W / W)))
    if seg.get("fit") == "black_pad":
        return [f"[{inp}]scale={OUT_W}:{fh}:flags=lanczos,pad={OUT_W}:{OUT_H}:0:(oh-ih)/2:color=black,setsar=1[{out}]"]
    return [f"[{inp}]split[{out}a][{out}b]",
            f"[{out}a]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase:flags=bilinear,crop={OUT_W}:{OUT_H},boxblur=24:2,eq=brightness=-0.06:saturation=0.9[{out}bg]",
            f"[{out}b]scale={OUT_W}:{fh}:flags=lanczos[{out}fg]",
            f"[{out}bg][{out}fg]overlay=0:({OUT_H}-{fh})/2,setsar=1[{out}]"]


def podcast_split(inp, out, seg):
    if seg.get("mode") == "active_speaker": return follow_crop(inp, out, seg, hard=True)
    ps = seg["panels"]; n = len(ps); lines = [f"[{inp}]split={n}" + "".join(f"[{out}p{k}]" for k in range(n))]
    for k, p in enumerate(ps):
        x1, y1, x2, y2 = [int(v) for v in p["box"]]; o = p["out"]
        lines.append(f"[{out}p{k}]crop={even(x2 - x1)}:{even(y2 - y1)}:{even(x1)}:{even(y1)},scale={OUT_W}:{int(o[3]) - int(o[1])}:flags=lanczos,setsar=1[{out}q{k}]")
    lines.append("".join(f"[{out}q{k}]" for k in range(n)) + f"vstack=inputs={n}[{out}]")
    return lines


def gaming_facecam(inp, out, seg):
    cam_h = int(seg.get("cam_h") or 0)
    if not cam_h or not seg.get("cam"): return follow_crop(inp, out, seg)
    x1, y1, x2, y2 = [int(v) for v in seg["cam"]]; ph = OUT_H - cam_h
    lines = [f"[{inp}]split[{out}c1][{out}c2]",
             f"[{out}c1]crop={even(x2 - x1)}:{even(y2 - y1)}:{even(x1)}:{even(y1)},scale={OUT_W}:{cam_h}:flags=lanczos,setsar=1[{out}cam]",
             *follow_crop(f"{out}c2", f"{out}gp", seg, OUT_W, ph)]
    top, bot = (f"[{out}gp]", f"[{out}cam]") if seg.get("cam_position") == "bottom" else (f"[{out}cam]", f"[{out}gp]")
    return lines + [f"{top}{bot}vstack[{out}]"]


def segment_chain(inp, out, seg, fps):
    k = seg["layout"]
    if k == "facecam_screen": return facecam_screen(inp, out, seg, fps)
    if k in ("full_frame", "sports_follow"): return follow_crop(inp, out, seg)
    if k == "podcast_split": return podcast_split(inp, out, seg)
    if k == "gaming_facecam": return gaming_facecam(inp, out, seg)
    if k == "passthrough": return passthrough(inp, out, seg)
    raise ValueError(f"layout {k!r} is not drawn by the repo renderer")


def build(L, fps, inp="vc", out="st"):
    """EDL layout -> filter lines [inp] -> [out] (1080 x 1920)."""
    if L["id"] == "facecam_screen": return facecam_screen(inp, out, L, fps)
    segs = L["segments"]
    if len(segs) == 1: return [f"[{inp}]fps={fps}[{out}in]"] + segment_chain(f"{out}in", out, segs[0], fps)
    n = len(segs); lines = [f"[{inp}]fps={fps},split={n}" + "".join(f"[{out}i{k}]" for k in range(n))]
    for k, sg in enumerate(segs):
        tr = f"trim=start={sg['t0']:.3f}" + (f":end={segs[k + 1]['t0']:.3f}" if k < n - 1 else "")
        lines.append(f"[{out}i{k}]{tr},setpts=PTS-STARTPTS[{out}t{k}]")
        lines += segment_chain(f"{out}t{k}", f"{out}s{k}", dict(sg, keys=[(t - sg["t0"], x, y) for t, x, y in sg.get("keys") or []] or None), fps)
    lines.append("".join(f"[{out}s{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=0[{out}]")
    return lines
