"""visual_scenic: spans that look good without sound, for gameplay / music edits (driving, flying, city at night).

Reads a tiny proxy (144p, 4 fps, video only: src.fetch_proxy) -- never the full-quality stream. Per second:
  motion_ok  dense optical flow (Farneback, 160x90): moving camera, neither frozen (menus, pause, loading) nor chaotic
  smooth     low jerk: flow magnitude steady over 2 s (cruising, a pan) rather than shaking / fighting
  clean      few STATIC high-edge pixels while the picture moves = little HUD, minimap, chat box or facecam frame
  forward    radial flow out of the centre (moving forward: driving, flying, running)
  look       night + neon (dark frame with saturated bright lights) or a colourful frame (Hasler-Suesstrunk colourfulness)
  cuts       PySceneDetect ContentDetector (BSD-3) shot cuts: runs never cross a cut unless merge_shots
score = weighted mean (weights in cfg; prefer=['night'] or ['day'] tilts `look`). Runs of score >= thr lasting >=
min_run_s are candidates (prefer=['driving'] weights forward motion up). Burnt-in overlays (HUD, facecam frame, chat box)
are found once for the range (pixels that are edges in most frames) and reported as info.overlay {share, boxes}. A run longer than max_run_s is cut to its best window."""
import subprocess

import numpy as np

from .common import cand, smooth, runs

DEFAULT = {"w": {"motion_ok": 0.3, "smooth": 0.25, "clean": 0.25, "look": 0.2, "forward": 0.1}, "thr": 0.6, "min_run_s": 5, "max_run_s": 20, "fps": 4,
           "size": [160, 90], "prefer": [], "cut_threshold": 27.0, "merge_shots": False, "bridge_s": 1}


def frames(path, fps, size):
    """Stream rgb24 frames (W x H) from the proxy, one at a time (no whole-video array in memory)."""
    W, H = size; fb = W * H * 3
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", path, "-an", "-vf", f"fps={fps},scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         stdout=subprocess.PIPE)
    while True:
        buf = p.stdout.read(fb)
        if len(buf) < fb: break
        yield np.frombuffer(buf, np.uint8).reshape(H, W, 3)
    p.wait()


def scene_cuts(path, threshold):
    try:
        from scenedetect import detect, ContentDetector
        sc = detect(path, ContentDetector(threshold=threshold))
        sec = lambda t: t.seconds if not callable(getattr(t, "seconds", None)) and hasattr(t, "seconds") else t.get_seconds()
        return [float(sec(a)) for a, _b in sc][1:]
    except Exception:
        return None


def colorfulness(rgb):
    r, g, b = [rgb[..., i].astype(np.float32) for i in range(3)]
    rg, yb = r - g, 0.5 * (r + g) - b
    return float(np.sqrt(rg.std() ** 2 + yb.std() ** 2) + 0.3 * np.sqrt(rg.mean() ** 2 + yb.mean() ** 2))


def features(F, fps):
    """Frame stream -> per-second feature arrays. Static-edge (HUD) share uses the frames of the second +- half a second."""
    import cv2
    from collections import deque
    prev = None; buf = deque(maxlen=2 * fps)          # (gray, edges) of the last 2 s
    per = {"mag": [], "bright": [], "neon": [], "colorful": [], "forward": []}; stat = []
    i = 0; edge_sum = None; rad = None
    for f in F:
        g = cv2.cvtColor(f, cv2.COLOR_RGB2GRAY); hsv = cv2.cvtColor(f, cv2.COLOR_RGB2HSV); S = hsv[..., 1] / 255.0; V = hsv[..., 2] / 255.0
        per["bright"].append(V.mean()); per["neon"].append(float(((S > 0.55) & (V > 0.6)).mean())); per["colorful"].append(colorfulness(f))
        gx = cv2.Sobel(g, cv2.CV_32F, 1, 0); gy = cv2.Sobel(g, cv2.CV_32F, 0, 1); e = np.hypot(gx, gy) > 120
        edge_sum = e.astype(np.float32) if edge_sum is None else edge_sum + e
        if rad is None:
            H, W = g.shape; yy, xx = np.mgrid[0:H, 0:W].astype(np.float32); dx, dy = xx - W / 2, yy - H / 2; nr = np.hypot(dx, dy) + 1e-6
            rad = (dx / nr, dy / nr)
        if prev is not None:
            fl = cv2.calcOpticalFlowFarneback(prev, g, None, 0.5, 2, 9, 2, 5, 1.1, 0); mg = np.hypot(fl[..., 0], fl[..., 1])
            per["mag"].append(float(mg.mean())); per["forward"].append(float((fl[..., 0] * rad[0] + fl[..., 1] * rad[1]).mean() / (mg.mean() + 1e-3)))
        else: per["mag"].append(0.0); per["forward"].append(0.0)
        prev = g; buf.append((g.astype(np.float32), e)); i += 1
        if i % fps == fps // 2 and len(buf) >= 3:                 # centre of a window of up to 2 s
            G = np.stack([x[0] for x in buf]); E = np.stack([x[1] for x in buf])
            stat.append(float(((G.std(0) < 2.5) & E.all(0)).mean()))
    n = i
    if n > 1: per["mag"][0] = per["mag"][1]
    mag = np.array(per["mag"]); secs = int(np.ceil(n / fps))
    out = {k: np.zeros(secs) for k in ("mag", "jerk", "bright", "neon", "colorful", "static_edge", "forward")}
    for s in range(secs):
        a, b = s * fps, min(n, (s + 1) * fps); mw = mag[max(0, a - fps):min(n, b + fps)]
        out["mag"][s] = mag[a:b].mean(); out["jerk"][s] = mw.std() / (mw.mean() + 0.3)
        for k in ("bright", "neon", "colorful", "forward"): out[k][s] = float(np.mean(per[k][a:b]))
        out["static_edge"][s] = stat[min(s, len(stat) - 1)] if stat else 0.0
    out["_frames"] = n
    out["_overlay"] = overlay_boxes(edge_sum / max(1, n)) if edge_sum is not None else {"share": 0.0, "boxes": []}
    return out


def overlay_boxes(edge_freq, thr=0.55, min_area=0.004):
    """Pixels that are an edge in most frames of the whole range = burnt-in overlays (HUD, minimap, facecam frame, chat
    box, alerts). -> {share, boxes [x, y, w, h] as fractions of the frame}. A source with a large share is a poor scenic
    source as-is; core can crop to the clean region."""
    import cv2
    m = (edge_freq >= thr).astype(np.uint8)
    if not m.any(): return {"share": 0.0, "boxes": []}
    d = cv2.dilate(m, np.ones((5, 5), np.uint8), iterations=2)
    n, _lab, st, _c = cv2.connectedComponentsWithStats(d)
    H, W = m.shape; boxes = []
    for k in range(1, n):
        x, y, w, h, a = st[k]
        if a >= min_area * H * W: boxes.append([round(x / W, 3), round(y / H, 3), round(w / W, 3), round(h / H, 3)])
    share = float(sum(b[2] * b[3] for b in boxes))
    return {"share": round(min(1.0, share), 3), "boxes": sorted(boxes, key=lambda b: -b[2] * b[3])[:8]}


def score_series(ft, c):
    m = ft["mag"]
    motion_ok = np.clip((m - 0.25) / 0.75, 0, 1) * np.clip((9.0 - m) / 4.0, 0, 1)
    smooth_ = np.clip(1 - ft["jerk"] / 0.9, 0, 1)
    clean = np.clip(1 - ft["static_edge"] / 0.05, 0, 1) * (m > 0.25)
    night = np.clip((0.30 - ft["bright"]) / 0.12, 0, 1)
    forward = np.clip(ft["forward"] / 0.35, 0, 1)
    night_neon = night * np.clip(0.4 + ft["neon"] * 12, 0, 1)
    colorful = np.clip((ft["colorful"] - 15) / 45, 0, 1)
    pref = set(c.get("prefer") or [])
    look = night_neon if "night" in pref else colorful * (1 - night) if "day" in pref else np.maximum(night_neon, colorful)
    w = dict(DEFAULT["w"], **(c.get("w") or {}))
    if "driving" in pref: w["forward"] = max(w.get("forward", 0), 0.25)
    W = sum(w.values())
    S = (w["motion_ok"] * motion_ok + w["smooth"] * smooth_ + w["clean"] * clean + w["look"] * look + w.get("forward", 0) * forward) / W
    S = S * (motion_ok > 0.2)                       # a frozen picture is never scenic
    return smooth(S, 1), {"motion_ok": motion_ok, "smooth": smooth_, "clean": clean, "look": look, "night": night, "forward": forward}


def best_window(S, a, b, L):
    if b - a <= L: return a, b
    cs = np.r_[0, np.cumsum(S[a:b])]; k = int(np.argmax(cs[L:] - cs[:-L])); return a + k, a + k + L


def run(ctx, cfg=None):
    c = dict(DEFAULT, **(cfg or {}))
    try: proxy = ctx.proxy(fps=c["fps"])
    except Exception as ex: return {"candidates": [], "series": {}, "info": {"skipped": f"no proxy video: {str(ex)[:200]}"}}
    ft = features(frames(proxy, c["fps"], c["size"]), c["fps"]); nfr = ft.pop("_frames"); ov = ft.pop("_overlay")
    if nfr < c["fps"] * 3: return {"candidates": [], "series": {}, "info": {"skipped": "proxy too short"}}
    S, parts = score_series(ft, c)
    cuts = scene_cuts(proxy, c["cut_threshold"]) or []
    ok = S >= c["thr"]
    for t in cuts:                                   # a run never crosses a shot cut
        if not c["merge_shots"] and 0 <= int(t) < len(ok): ok[int(t)] = False
    out = []
    for a, b in runs(ok, c["min_run_s"], c["bridge_s"]):
        a2, b2 = best_window(S, a, b, int(c["max_run_s"]))
        sc = float(S[a2:b2].mean()); p = a2 + int(np.argmax(S[a2:b2]))
        desc = []
        if parts["night"][a2:b2].mean() > 0.5: desc.append("night")
        if parts["look"][a2:b2].mean() > 0.5: desc.append("neon/colourful")
        if parts["clean"][a2:b2].mean() > 0.8: desc.append("clean frame")
        if parts["smooth"][a2:b2].mean() > 0.7: desc.append("smooth motion")
        if parts["forward"][a2:b2].mean() > 0.5: desc.append("moving forward (driving / running)")
        out.append(cand("visual_scenic", "scenic", ctx.t0 + p, sc, ctx.t0 + a2, ctx.t0 + b2,
                        why=f"scenic run {b - a} s (kept {b2 - a2} s): {', '.join(desc) or 'moving, clean'}; mean flow {ft['mag'][a2:b2].mean():.1f} px",
                        scenic=sc, motion=float(ft["mag"][a2:b2].mean()), night=float(parts["night"][a2:b2].mean()),
                        clean=float(parts["clean"][a2:b2].mean()), smooth=float(parts["smooth"][a2:b2].mean()), forward=float(parts["forward"][a2:b2].mean()),
                        run_s=float(b - a), overlay_share=ov["share"]))
    ctx.cuts = [ctx.t0 + t for t in cuts]
    return {"candidates": out, "series": {"scenic": np.clip(S, 0, 1).round(3).tolist()},
            "info": {"seconds": len(S), "frames": nfr, "cuts": len(cuts), "runs": len(out), "share_scenic": round(float(ok.mean()), 3),
                     "pyscenedetect": cuts is not None, "overlay": ov}}
