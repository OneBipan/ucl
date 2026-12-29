"""Visual banned-logo check (core-v2, 2026-12-29): finds a banned brand's logo PICTURE in a finished clip, where the OCR
check (qa_card banned_logo) only reads words. CPU only, OpenCV (Apache-2.0 / BSD), no model, no network.

The card lists the logo image files (`brand.ban_logo_files`: png / jpg, alpha respected). For each sampled frame and logo:
  1. ORB features (patent-free) + ratio test + RANSAC homography: a hit needs >= MIN_INLIERS inliers that are >= 30 % of the
     good matches and a projected box that is a sane convex quad of 0.03 %..40 % of the frame (opposite sides within x1.6,
     the logo's aspect within x2) whose colours agree with the logo warped onto it (mean abs BGR diff <= COLOR_TOL). Survives scale, rotation,
     perspective and partial cover. Needs a logo with texture (>= 15 keypoints).
  2. Multi-scale template match (TM_CCOEFF_NORMED on gray, logo alpha as the mask) at logo widths 4 %..45 % of the frame
     width: catches flat / simple logos ORB finds no keypoints on. Hit at >= TEMPLATE_THR and the logo's colours there
     (mean abs BGR difference inside the mask <= COLOR_TOL).
Areas our own renderer drew (title / caption / graphics boxes from the EDL, same mask as the OCR check) are ignored.
qa_card hard-fails `banned_logo` when one logo is seen on >= 2 sampled frames (same rule as OCR); one frame = note.
Cost: ~0.1-0.3 s per frame per logo at 720 x 1280 (ORB) + ~0.05 s (template, 360 x 640)."""
import os, subprocess

MIN_INLIERS = 12
TEMPLATE_THR = 0.92
COLOR_TOL = 40.0          # mean abs BGR difference (0-255) inside the logo mask at a template hit
FW, FH = 720, 1280            # analysis frame (same size the OCR check reads)


def _cv():
    import cv2, numpy as np
    return cv2, np


def load_logo(path):
    """-> {"path", "gray", "mask", "kp", "des"} or None when the file cannot be read."""
    cv2, np = _cv()
    im = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    if im is None: return None
    if im.ndim == 2: im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGRA)
    if im.shape[2] == 3: im = cv2.cvtColor(im, cv2.COLOR_BGR2BGRA)
    alpha = im[:, :, 3]
    ys, xs = np.where(alpha > 16)
    if len(xs) == 0: return None
    im = im[ys.min():ys.max() + 1, xs.min():xs.max() + 1]; alpha = alpha[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    s = 240.0 / max(im.shape[:2])                       # normalise: longest side 240 px for features
    im = cv2.resize(im, (max(8, int(im.shape[1] * s)), max(8, int(im.shape[0] * s))), interpolation=cv2.INTER_AREA)
    alpha = cv2.resize(alpha, (im.shape[1], im.shape[0]), interpolation=cv2.INTER_NEAREST)
    gray = cv2.cvtColor(im[:, :, :3], cv2.COLOR_BGR2GRAY)
    mask = (alpha > 16).astype(np.uint8) * 255
    orb = cv2.ORB_create(nfeatures=600, scaleFactor=1.2, nlevels=8, edgeThreshold=15, patchSize=15)
    kp, des = orb.detectAndCompute(gray, mask)
    return {"path": path, "name": os.path.basename(path), "gray": gray, "bgr": im[:, :, :3].copy(), "mask": mask, "kp": kp or [], "des": des}


def grab(mp4, t):
    """One frame at t s as BGR FW x FH, or None."""
    _cv2, np = _cv()
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t):.2f}", "-i", mp4, "-frames:v", "1", "-vf", f"scale={FW}:{FH}", "-f", "rawvideo",
                        "-pix_fmt", "bgr24", "-"], capture_output=True, timeout=60)
    if len(r.stdout) < FW * FH * 3: return None
    return np.frombuffer(r.stdout[:FW * FH * 3], np.uint8).reshape(FH, FW, 3)


def _masked(gray, rects, scale):
    """Zero our own drawn areas (rects in 1080 x 1920 output px)."""
    g = gray.copy()
    for x, y, w, h in rects:
        x0, y0 = max(0, int(x * scale)), max(0, int(y * scale)); g[y0:max(y0, int((y + h) * scale)), x0:max(x0, int((x + w) * scale))] = 0
    return g


def _orb_hit(frame_gray, logo, frame_bgr=None, orb_frame=None):
    cv2, np = _cv()
    if logo["des"] is None or len(logo["kp"]) < 15: return None
    orb = orb_frame or cv2.ORB_create(nfeatures=2500, scaleFactor=1.2, nlevels=8, edgeThreshold=15, patchSize=15)
    kp, des = orb.detectAndCompute(frame_gray, None)
    if des is None or len(kp) < 15: return None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(logo["des"], des, k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
    if len(good) < MIN_INLIERS: return None
    src = np.float32([logo["kp"][m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dst = np.float32([kp[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    Hm, inl = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
    if Hm is None or inl is None: return None
    n = int(inl.sum())
    if n < MIN_INLIERS or n < 0.3 * len(good): return None
    h, w = logo["gray"].shape
    quad = cv2.perspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]).reshape(-1, 1, 2), Hm).reshape(-1, 2)
    area = cv2.contourArea(quad); fa = frame_gray.shape[0] * frame_gray.shape[1]
    if not cv2.isContourConvex(quad.astype(np.float32)) or not (0.0003 * fa <= area <= 0.4 * fa): return None
    # shape sanity: opposite sides of similar length and the logo's aspect kept within x2 (a degenerate homography fits noise)
    sides = [float(np.linalg.norm(quad[(i + 1) % 4] - quad[i])) for i in range(4)]
    if min(sides) < 6 or max(sides[0], sides[2]) > 1.6 * min(sides[0], sides[2]) or max(sides[1], sides[3]) > 1.6 * min(sides[1], sides[3]): return None
    asp = ((sides[0] + sides[2]) / 2) / max(1e-6, (sides[1] + sides[3]) / 2)
    if not 0.5 <= asp / (w / float(h)) <= 2.0: return None
    if frame_bgr is not None:          # colours must agree too (letters of a caption share corners with a word logo)
        sz = (frame_bgr.shape[1], frame_bgr.shape[0])
        wl = cv2.warpPerspective(logo["bgr"], Hm, sz); wm = cv2.warpPerspective(logo["mask"], Hm, sz, flags=cv2.INTER_NEAREST) > 0
        if wm.sum() < 50 or float(np.abs(frame_bgr.astype(np.float32) - wl.astype(np.float32))[wm].mean()) > COLOR_TOL: return None
    x0, y0 = quad.min(axis=0); x1, y1 = quad.max(axis=0)
    return {"method": "orb", "score": n, "good": len(good), "box": [int(x0), int(y0), int(x1 - x0), int(y1 - y0)]}


def _color_ok(frame_bgr, logo, box):
    """The template matched on gray: the hit must also carry the logo's colours (mean abs BGR diff inside the mask)."""
    cv2, np = _cv()
    if frame_bgr is None: return True
    x, y, w, h = box
    crop = frame_bgr[max(0, y):y + h, max(0, x):x + w]
    if crop.shape[0] != h or crop.shape[1] != w or w < 4 or h < 4: return False
    lb = cv2.resize(logo["bgr"], (w, h), interpolation=cv2.INTER_AREA); m = cv2.resize(logo["mask"], (w, h), interpolation=cv2.INTER_NEAREST) > 0
    return float(np.abs(crop.astype(np.float32) - lb.astype(np.float32))[m].mean()) <= COLOR_TOL


def _template_hit(frame_gray, logo, frame_bgr=None):
    cv2, np = _cv()
    small = cv2.resize(frame_gray, (FW // 2, FH // 2), interpolation=cv2.INTER_AREA)
    best = None
    lh, lw = logo["gray"].shape
    for frac in (0.04, 0.055, 0.075, 0.1, 0.13, 0.17, 0.22, 0.28, 0.36, 0.45):
        tw = int(small.shape[1] * frac); th = int(tw * lh / lw)
        if tw < 12 or th < 8 or th >= small.shape[0] or tw >= small.shape[1]: continue
        t = cv2.resize(logo["gray"], (tw, th), interpolation=cv2.INTER_AREA); m = cv2.resize(logo["mask"], (tw, th), interpolation=cv2.INTER_NEAREST)
        if float(t[m > 0].std()) < 8: continue                    # a flat patch matches anything flat
        r = cv2.matchTemplate(small, t, cv2.TM_CCOEFF_NORMED, mask=m) if (m == 0).any() else cv2.matchTemplate(small, t, cv2.TM_CCOEFF_NORMED)
        r = np.nan_to_num(r, nan=0.0, posinf=0.0, neginf=0.0)
        _, mx, _, loc = cv2.minMaxLoc(r)
        if best is None or mx > best[0]: best = (mx, loc, tw, th)
    if best and best[0] >= TEMPLATE_THR:
        mx, (x, y), tw, th = best
        box = [x * 2, y * 2, tw * 2, th * 2]
        if _color_ok(frame_bgr, logo, box): return {"method": "template", "score": round(float(mx), 3), "box": box}
    return None


def match_frame(frame_bgr, logo, mask_rects=()):
    """-> hit dict (method, score, box in analysis px) or None. mask_rects in 1080 x 1920 output px."""
    cv2, _np = _cv()
    g = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    if mask_rects: g = _masked(g, mask_rects, g.shape[1] / 1080.0)
    return _orb_hit(g, logo, frame_bgr) or _template_hit(g, logo, frame_bgr)


def scan(mp4, dur, files, n=8, mask=()):
    """-> ({logo name: [{"t", "method", "score", "box"}]}, notes). mask = qa_card OCR mask [(x, y, w, h, (t0, t1) | None)]."""
    logos, notes = [], []
    for f in files or []:
        L = load_logo(f) if f and os.path.exists(f) else None
        if L is None: notes.append(f"banned logo file not readable: {os.path.basename(str(f))} (visual check skipped for it)"); continue
        logos.append(L)
    hits = {}
    if not logos: return hits, notes
    for k in range(n):
        t = dur * (k + 0.5) / n
        fr = grab(mp4, t)
        if fr is None: continue
        rects = [m[:4] for m in mask if m[4] is None or m[4][0] - 0.2 <= t <= m[4][1] + 0.2]
        for L in logos:
            h = match_frame(fr, L, rects)
            if h: hits.setdefault(L["name"], []).append(dict(h, t=round(t, 2)))
    return hits, notes
