"""Footage-type classifier per shot (rule-based, explainable). Returns (type, confidence, reasons).
Signals: live faces (size, count, position), picture boxes, page/text structure, aspect, optional reelsaw hint.
Never assumes where a facecam sits: a cam is 'a live face inside a smaller picture box', wherever it is."""
from .interface import Box, Shot


def cam_boxes(sample, W, H):
    """Every picture box that frames a live face (one per face, smallest box). Two or more = a guest / second camera."""
    out = []
    for f in sample.faces:
        best = None
        for r in sample.regions:
            if r.label not in ("Image", "Video", "Window") or r.w >= 0.6 * W or r.h >= 0.6 * H: continue
            if r.label == "Video" and f.h < 0.18 * r.h: continue
            if r.contains(f.cx, f.cy) and r.w > 1.3 * f.w and r.h > 1.3 * f.h and (best is None or r.area() < best.area()): best = r
        if best is not None and all(abs(best.cx - o.cx) > 40 or abs(best.cy - o.cy) > 40 for o in out): out.append(best)
    return out


def cam_box(sample, W, H):
    """Smallest picture box (Image/Video, < 60 % of the width and height) that contains a live face, any position."""
    best = None
    for f in sample.faces:
        for r in sample.regions:
            if r.label not in ("Image", "Video", "Window"): continue
            if r.w >= 0.6 * W or r.h >= 0.6 * H: continue
            # a cam frames one person close (face >= 18 % of the box height); a small face inside a big Video box is
            # footage the streamer is watching (IRL video, clip), not the streamer's camera
            if r.label == "Video" and f.h < 0.18 * r.h: continue
            if r.contains(f.cx, f.cy) and r.w > 1.3 * f.w and r.h > 1.3 * f.h:
                if best is None or r.area() < best.area(): best = r
    return best


def classify(shot: Shot):
    W, H = shot.W, shot.H; n = max(1, len(shot.samples)); why = []
    if H > W * 1.2: return "vertical", 0.9, ["portrait source"]
    cams = [cam_box(s, W, H) for s in shot.samples]
    with_cam = sum(c is not None for c in cams)
    big_faces = [max((f.h / H for f in s.faces), default=0) for s in shot.samples]
    multi = sum(sum(f.h / H > 0.12 for f in s.faces) >= 2 for s in shot.samples)
    text_boxes = sum(sum(r.label in ("Text", "Heading", "List Item", "Link") for r in s.regions) for s in shot.samples) / n
    face_any = sum(bool(s.faces) for s in shot.samples)
    if with_cam / n >= 0.5:
        conf = 0.5 + 0.4 * with_cam / n
        why.append(f"live face inside a picture box in {with_cam}/{n} samples")
        return "facecam_screen", round(min(conf, 0.95), 2), why
    if multi / n >= 0.5: return "podcast_multi", 0.7, [f"2+ large faces in {multi}/{n} samples"]
    if face_any / n >= 0.6 and sorted(big_faces)[len(big_faces) // 2] >= 0.18:
        return "talking_head", 0.7, ["one large face in most samples"]
    if face_any / n >= 0.5:
        # a small face with no picture box around it: still a cam over screen content, box not found
        why.append(f"small live face in {face_any}/{n} samples but no picture box around it")
        return "facecam_screen", 0.45, why
    if text_boxes >= 8: return "slides", 0.5, [f"~{text_boxes:.0f} text boxes per sample, no face"]
    if shot.hints.get("reelsaw_layout") == "center": return "irl", 0.4, ["reelsaw follows a moving subject"]
    return "unknown", 0.3, ["no rule matched"]
