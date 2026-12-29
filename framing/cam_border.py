"""PROTOTYPE (not wired into the router): find a streamer facecam from STATIC BORDERS + a LIVE FACE, without ScreenParser.

Idea credited to NeonClipping (github.com/iamajmeena/neonclipping, AGPL-3.0): a facecam is a fixed rectangle whose
edges stay put while the content inside and outside changes, and it holds the streamer's face. Only the idea is used;
this file is written from scratch (no NeonClipping code was read into or copied into it).

Input: K frames sampled across the span (BGR numpy arrays, same size) and the faces per frame ([(x1, y1, x2, y2, score)],
source px; YuNet by default, see yunet_faces). Steps:
1. Live-face clusters: face centres within 6 % of W / 8 % of H across frames. A cluster counts when it is present in
   >= min_presence of the frames, its median face height <= max_face_h x H (a cam frames a face small next to the
   content; a full-frame talking head is another type) and it moves a little (median centre jitter > 0.3 px: a printed /
   poster face does not move). Game / video faces wander and do not form a persistent cluster.
2. Edge persistence P = share of frames in which a pixel is a Canny edge (+-1 px). A cam border is a line where P is
   high along most of the box side.
3. From the face cluster's median box, each side is searched OUTWARD (closest first) for a line with P >= p_line over
   >= cover of the side's length -> kind 'border'. No line before the frame edge, and the frame edge is within the size
   limits (box <= max_w x W, <= max_h x H) -> that side is 'flush' (cams often sit in a corner). Neither -> the side
   is a guess from the face size (face_only; cut-out / green-screen cams have no rectangle).
   A line only counts as a border when the strip beyond it CHANGES over the frames (temporal grey std >= out_std_min and
   >= out_in_ratio x the strip inside): lines inside the cam (furniture in a still room) have still content both sides.
   Two passes, so the top / bottom search uses the left / right sides found in pass 1.
-> {"box": (x1, y1, x2, y2), "kind": "border" | "border+flush" | "face_only" | None, "conf", "sides", "presence", "reasons"}
conf: 0.85 when >= 3 sides are border / flush lines, 0.7 for 2, else 0.4 (face_only: route to review)."""
import numpy as np

DEFAULT = {"min_presence": 0.4, "max_face_h": 0.35, "p_line": 0.5, "cover": 0.55, "max_w": 0.5, "max_h": 0.6, "canny": (60, 160),
           "face_score": 0.75, "min_jitter_px": 0.3,
           "out_std_min": 15.0, "out_in_ratio": 1.3}


def yunet_faces(frames, model_path, score=0.75):
    import cv2
    out = []; d = None
    for f in frames:
        H, W = f.shape[:2]
        if d is None: d = cv2.FaceDetectorYN.create(model_path, "", (W, H), score, 0.3, 50)
        d.setInputSize((W, H)); _n, faces = d.detect(f)
        out.append([(float(x), float(y), float(x + w), float(y + h), float(r[-1])) for r in (faces if faces is not None else [])
                    for x, y, w, h in [r[:4]]])
    return out


def face_clusters(faces_per_frame, W, H, c):
    pts = []
    for i, fs in enumerate(faces_per_frame):
        for x1, y1, x2, y2, s in fs:
            if s >= c["face_score"]: pts.append((i, (x1 + x2) / 2, (y1 + y2) / 2, x1, y1, x2, y2))
    cl = []
    for p in pts:
        for g in cl:
            if abs(p[1] - g["cx"]) <= 0.06 * W and abs(p[2] - g["cy"]) <= 0.08 * H:
                g["m"].append(p); g["cx"] = float(np.median([q[1] for q in g["m"]])); g["cy"] = float(np.median([q[2] for q in g["m"]])); break
        else: cl.append({"cx": p[1], "cy": p[2], "m": [p]})
    n = max(1, len(faces_per_frame)); out = []
    for g in cl:
        frames = {q[0] for q in g["m"]}; pres = len(frames) / n
        box = tuple(float(np.median([q[k] for q in g["m"]])) for k in (3, 4, 5, 6))
        jit = float(np.median([abs(q[1] - g["cx"]) + abs(q[2] - g["cy"]) for q in g["m"]]))
        out.append({"box": box, "presence": round(pres, 2), "face_h": (box[3] - box[1]) / H, "jitter": round(jit, 2)})
    return sorted(out, key=lambda g: -g["presence"])


def edge_persistence(frames, canny=(60, 160)):
    import cv2
    acc = None
    for f in frames:
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) if f.ndim == 3 else f
        e = cv2.dilate((cv2.Canny(g, *canny) > 0).astype(np.uint8), np.ones((3, 3), np.uint8)).astype(np.float32)
        acc = e if acc is None else acc + e
    return acc / max(1, len(frames))


def temporal_std(frames):
    import cv2
    g = np.stack([cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) if f.ndim == 3 else f for f in frames]).astype(np.float32)
    return g.std(0)


def _line_score(P, side, pos, lo, hi, thr):
    lo, hi = int(max(0, lo)), int(max(lo + 1, hi))
    seg = P[pos, lo:hi] if side in ("top", "bottom") else P[lo:hi, pos]
    return float((seg >= thr).mean()) if len(seg) else 0.0


def _strip(T, side, pos, lo, hi, a, b):
    """Mean of T in the strip a..b px beyond pos on the OUTER side (a, b < 0: the inner side)."""
    lo, hi = int(max(0, lo)), int(max(lo + 1, hi)); sg = -1 if side in ("left", "top") else 1
    p0, p1 = sorted((pos + sg * a, pos + sg * b)); n = T.shape[0] if side in ("top", "bottom") else T.shape[1]
    p0, p1 = max(0, p0), min(n, p1 + 1)
    if p1 <= p0: return None
    seg = T[p0:p1, lo:hi] if side in ("top", "bottom") else T[lo:hi, p0:p1]
    return float(seg.mean()) if seg.size else None


def search_side(P, side, box, W, H, c, T=None):
    """Closest line outward from box's side -> (pos, 'border' | 'flush' | 'guess')."""
    x1, y1, x2, y2 = box
    if side == "left": rng, lo, hi, edge, far = range(int(x1) - 2, -1, -1), y1, y2, 0, x2 - c["max_w"] * W
    elif side == "right": rng, lo, hi, edge, far = range(int(x2) + 2, W), y1, y2, W, x1 + c["max_w"] * W
    elif side == "top": rng, lo, hi, edge, far = range(int(y1) - 2, -1, -1), x1, x2, 0, y2 - c["max_h"] * H
    else: rng, lo, hi, edge, far = range(int(y2) + 2, H), x1, x2, H, y1 + c["max_h"] * H
    for pos in rng:
        if (side in ("left", "top") and pos < far) or (side in ("right", "bottom") and pos > far): break
        if pos in (0, W - 1, H - 1) and side in ("left", "right", "top", "bottom"): continue
        if _line_score(P, side, pos, lo, hi, c["p_line"]) >= c["cover"]:
            if T is None: return pos, "border"
            out_, in_ = _strip(T, side, pos, lo, hi, 3, 10), _strip(T, side, pos, lo, hi, -10, -3)
            # a cam's edge has CHANGING content beyond it (game / page); a line inside the cam (a door frame, a shelf
            # in the streamer's room) has the same still room on both sides
            if out_ is not None and out_ >= c["out_std_min"] and out_ >= c["out_in_ratio"] * (in_ or 0): return pos, "border"
    reach = (edge >= far) if side in ("left", "top") else (edge <= far)
    return (edge, "flush") if reach else (None, "guess")


def detect_cam(frames, faces_per_frame, cfg=None):
    c = dict(DEFAULT, **(cfg or {}))
    H, W = frames[0].shape[:2]; why = []
    cl = [g for g in face_clusters(faces_per_frame, W, H, c) if g["presence"] >= c["min_presence"] and g["face_h"] <= c["max_face_h"]
          and g["jitter"] >= c["min_jitter_px"]]
    if not cl: return {"box": None, "kind": None, "conf": 0.0, "sides": {}, "presence": 0.0, "reasons": ["no persistent live face cluster"]}
    g = cl[0]; fx1, fy1, fx2, fy2 = g["box"]; fw, fh = fx2 - fx1, fy2 - fy1
    why.append(f"face cluster in {g['presence']:.0%} of frames, face {g['face_h']:.0%} of H, jitter {g['jitter']} px")
    P = edge_persistence(frames, c["canny"]); T = temporal_std(frames)
    seed = [max(0, fx1 - 0.5 * fw), max(0, fy1 - 0.3 * fh), min(W, fx2 + 0.5 * fw), min(H, fy2 + 0.6 * fh)]   # head-and-shoulders
    box = list(seed); sides = {}
    for _pass in range(2):                       # pass 2: each side's segment spans the other two sides found in pass 1
        cur = list(box)
        for side, k in (("left", 0), ("right", 2), ("top", 1), ("bottom", 3)):
            probe = list(seed) if _pass == 0 else list(cur)          # segment: the seed (pass 1) / the sides found (pass 2)
            probe[k] = seed[k]                                       # always search outward from the face seed
            pos, how = search_side(P, side, probe, W, H, c, T)
            if pos is not None: box[k] = pos
            sides[side] = how
    guess = {"left": fx1 - 1.2 * fw, "right": fx2 + 1.2 * fw, "top": fy1 - 0.8 * fh, "bottom": fy2 + 2.2 * fh}
    for side, k in (("left", 0), ("right", 2), ("top", 1), ("bottom", 3)):
        if sides[side] == "guess": box[k] = guess[side]
    box = (int(max(0, box[0])), int(max(0, box[1])), int(min(W, box[2])), int(min(H, box[3])))
    nb = sum(v == "border" for v in sides.values()); nf = sum(v == "flush" for v in sides.values())
    kind = "face_only" if nb == 0 else ("border+flush" if nf else "border")
    conf = 0.85 if nb + nf >= 3 and nb >= 1 else 0.7 if nb + nf >= 2 and nb >= 1 else 0.4
    why.append(f"sides {sides}")
    return {"box": box, "kind": kind, "conf": conf, "sides": sides, "presence": g["presence"], "reasons": why}


def iou(a, b):
    if not a or not b: return 0.0
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0])); iy = max(0, min(a[3], b[3]) - max(a[1], b[1])); i = ix * iy
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0.0
