"""Source border inside the columns a whole-frame layout really shows (spec render.crop_border, repo renderer;
2026-12-26 after run 51925749778 c1: 5 near-white rows at the top of a face_crop clip, level 250-254).

render_bridge.frame_border measures uniform rows over the WHOLE source width; a band that is flat only over part of the
width (a white strip above the cam picture, the rest of the row holding the page / desktop) is no border there, yet the
face_crop crop shows exactly that part. Here the rows are measured inside the crop's own columns (each shot's x), with
the flatness rule QA edge_band uses on the output (row std < UNI_STD, contiguous from the edge), on source frames spread
over the clip; the border is grown to cover them, the crop recomputed (a shorter crop is narrower: its columns change)
and the measurement repeated until it holds. A run of flat rows longer than MAX_PX is a flat scene, not a band.
Layouts: face_crop (crop columns), blur_fit / full_source (whole width; the bridge measure misses bands that are flat
in only some frames). Engine path untouched."""
UNI_STD = 4.0            # bulk/qa_output.UNI_STD (edge_band): a row this flat is a band
SRC_STD = 3.0            # measured on the source before the lanczos upscale (stricter: the upscale keeps a flat row flat)
MAX_PX = 24              # bulk/render_bridge.BORDER_MAX_PX
SHARE = 0.25             # a band in >= this share of the sampled frames is cut (QA flags any frame)


def crop_cols(L, W, H):
    """face_crop layout -> [(x0, x1)] source columns each shot's crop shows (as layouts.face_crop draws it)."""
    from .layouts import _border_crop, even
    bc = _border_crop(L) or (0, 0, even(int(L["src_w"])), even(int(L["src_h"])))
    bx, by, bw, bh = bc
    cw = even(round(bh * W / float(H)))
    if cw > bw: cw = bw
    X = lambda c: int(max(bx, min(bx + bw - cw, float(c) - cw / 2)))
    fc = L.get("faces_cx")
    if isinstance(fc, (list, tuple)) and fc and isinstance(fc[0], (list, tuple)): xs = sorted({X(c) for _, c in fc})
    else: xs = [X(fc if fc is not None else bx + bw / 2)]
    return [(x, x + cw) for x in xs]


def flat_run(lines, std_max=SRC_STD):
    n = 0
    for v in lines:
        if float(v.std()) >= std_max: break
        n += 1
    return n


def measure(grays, L, W, H):
    """-> {top, bottom, left, right} source px of flat band beyond the layout's current border, in its shown columns."""
    import numpy as np
    b = dict(L.get("border") or {}); out = {}
    cols = crop_cols(L, W, H) if L["id"] == "face_crop" else [(int(b.get("left", 0)), int(L["src_w"]) - int(b.get("right", 0)))]
    for side in ("top", "bottom", "left", "right"):
        if L["id"] == "face_crop" and side in ("left", "right"): continue      # a face_crop's sides are inside the picture
        ns = []
        for g in grays:
            a = g.astype(np.float32)
            t0, b0 = int(b.get("top", 0)), a.shape[0] - int(b.get("bottom", 0))
            l0, r0 = int(b.get("left", 0)), a.shape[1] - int(b.get("right", 0))
            best = 0
            for x0, x1 in cols:
                sub = a[t0:b0, max(l0, x0):min(r0, x1)]
                if sub.size == 0: continue
                lines = {"top": sub, "bottom": sub[::-1], "left": a[t0:b0, l0:r0].T, "right": a[t0:b0, l0:r0].T[::-1]}[side]
                n = flat_run(lines[:MAX_PX + 1])
                if n > MAX_PX: n = 0                                 # flat scene (sky, dark wall): no band
                best = max(best, n)
            ns.append(best)
        ns.sort(reverse=True)
        k = max(1, int(round(SHARE * len(ns))))
        n = ns[k - 1] if ns else 0
        if n > 0: out[side] = n
    return out


def apply(edl, frames_fn, n=10, rounds=3):
    """frames_fn(times) -> [(t, grey source frame)]. Grows layout.border until no flat band is left in the shown columns.
    -> report {applied, added {side: px}, border, rounds, left}."""
    L = edl.get("layout") or {}
    if L.get("id") not in ("face_crop", "blur_fit", "full_source"): return {"skipped": f"layout {L.get('id')}: no whole-frame crop"}
    W, H = edl["canvas"]["w"], edl["canvas"]["h"]; D = float(edl["duration"])
    times = [round(D * (i + 0.5) / n, 3) for i in range(n)]
    F = frames_fn(times)
    if not F: return {"skipped": "source frames unreadable"}
    grays = [g for _, g in F]
    added = {}; before = dict(L.get("border") or {})
    for r in range(rounds):
        m = measure(grays, L, W, H)
        if not m: return {"applied": bool(added), "added": added, "border_before": before, "border": L.get("border"), "rounds": r, "left": {}, "frames": len(F)}
        b = dict(L.get("border") or {})
        for side, px in m.items():
            px = -(-int(px) // 2) * 2
            b[side] = int(b.get(side, 0)) + px; added[side] = added.get(side, 0) + px
        L["border"] = b
    left = measure(grays, L, W, H)
    return {"applied": bool(added), "added": added, "border_before": before, "border": L.get("border"), "rounds": rounds, "left": left, "frames": len(F)}
