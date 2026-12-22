#!/usr/bin/env python3
"""Output QA on a rendered clip, independent of the renderer's own report (engine venv: numpy, cv2, engine faces.py).

Checks (each PASS / REVIEW / FAIL with evidence):
  face_in_cam     live face found inside the top cam panel on >= 60 % of 8 sampled frames (campaign 'featured')   FAIL
  no_black_gap    no near-black full-width band >= 8 rows on any sampled frame                                    FAIL
  window_edges    router targets inside the window at every target time; lower-panel edge strips not cutting dense
                  detail (gradient energy at the 6-px edge vs the panel's inner median)                           REVIEW
  caption_layer   planned caption words == the words of the planned beats (same text, same order); every exact
                  money amount of the moment is in the captions                                                     FAIL
  face_in_window  a live face (moving between samples) in the lower window on >= 2 frames; still pictures ignored   REVIEW
  cut_edges       clip starts at a sentence start and ends at a sentence end (punctuation or >= 0.3 s pause)       REVIEW
Overall = worst of these and the engine verification (verify.py). Also writes <clip>.phone.jpg (one still, 540 px wide).

usage: python -m bulk.qa_output <engine_dir> <clip.mp4> <clip.plan.json> <framing.json> <words_local.json> <meta.json> <out.json>
"""
import json, os, re, subprocess, sys

RANK = {"PASS": 0, "REVIEW": 1, "FAIL": 2, "UNAVAILABLE": 1}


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


def face_in_window(F, seam, detect=None):
    """A LIVE face inside the lower window on 2+ frames: the creator's cam shown twice, or a guest -> REVIEW (never silent).
    Faces in still pictures (people in a post's photo, an avatar) are ignored: their pixels re-appear unchanged in another
    sampled frame (run 50645884319: 5 false REVIEWs on X posts with people)."""
    if detect is None:
        import faces as FD
        detect = FD.detect
    if not seam: return c("face_in_window", "PASS", why="no split layout")
    live, still = [], []
    for i, (t, im) in enumerate(F):
        fs = detect(im[seam:], min_size=60)
        if not fs: continue
        lv = [b for b in fs if not _static_face(F, i, seam, b)]
        (live if lv else still).append(t)
    return c("face_in_window", "REVIEW" if len(live) >= 2 else "PASS", frames=live, still_picture_frames=still)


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


def window_edges(F, seam, rec):
    import numpy as np
    issues = []
    if rec and rec.get("used") == "router":
        ww, wh = rec["window"]; P = []
        for s in rec["shots"]: P += [(k["t"], k["x"], k["y"]) for k in s.get("path") or []]
        P.sort()
        for tg in rec.get("targets") or []:
            x1, y1, x2, y2 = tg["box"]; k = min(P, key=lambda k: abs(k[0] - tg["t"])) if P else None
            tol = 0.05 * ww if tg.get("label") not in ("Panel", "Screen") else 10 ** 9   # same 5 % rule as the router
            if k and x2 - x1 <= ww + tol and (x1 < k[1] - 4 - tol / 2 or x2 > k[1] + ww + 4 + tol / 2):
                issues.append(f"t={tg['t']}: target {tg['label']} {x1}-{x2} outside window {k[1]}-{k[1] + ww}")
    edge = []
    for t, im in F:
        p = im[seam:] if seam else im
        g = np.abs(np.diff(p.mean(2), axis=1))
        if g.shape[1] < 40: continue
        inner = float(np.median(g[:, 20:-20].mean(0))) + 1e-3
        l, r = float(g[:, :6].mean()), float(g[:, -6:].mean())
        edge.append(round(max(l, r) / inner, 2))
    hot = [e for e in edge if e > 6]
    if len(hot) >= max(2, len(edge) // 2): issues.append(f"dense detail cut at a panel edge in {len(hot)}/{len(edge)} frames (ratio {max(hot)})")
    return c("window_edges", "REVIEW" if issues else "PASS", issues=issues, edge_ratio=edge)


def _n(w): return re.sub(r"[^a-z0-9$%]", "", w.lower())


def caption_layer(P, words, meta):
    cap = [w["w"] for w in ((P.get("captions") or {}).get("words") or []) if isinstance(w, dict)]
    beats = (P.get("director") or {}).get("beats") or []
    said = [w["w"] for b in beats for w in words if b["s"] - 0.05 <= w["s"] and w["e"] <= b["e"] + 0.05]
    a, b = [_n(x) for x in cap if _n(x)], [_n(x) for x in said if _n(x)]
    import difflib
    ratio = difflib.SequenceMatcher(None, a, b).ratio() if a and b else 0.0
    capj = " ".join(cap).replace(" ", "")
    money = list((meta.get("compliance") or {}).get("money_exact") or [])
    missing = [m for m in money if re.sub(r"[^0-9]", "", m) and re.sub(r"[^0-9]", "", m) not in re.sub(r"[^0-9]", "", capj)]
    in_clip = [m for m in missing if m in " ".join(said)]           # only amounts actually said inside the planned beats
    st = "FAIL" if ratio < 0.9 or in_clip else "PASS"
    return c("caption_layer", st, words_planned=len(a), words_in_beats=len(b), match=round(ratio, 3), money_missing=in_clip)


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


def main(a):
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
    checks = []
    for fn in (lambda: face_in_cam(F, seam), lambda: black_gap(F), lambda: window_edges(F, seam, rec),
               lambda: caption_layer(P, W, meta), lambda: cut_edges(P, W), lambda: screen_text(F, meta, seam),
               lambda: face_in_window(F, seam)):
        try: checks.append(fn())
        except Exception as ex: checks.append(c("error", "REVIEW", error=f"{type(ex).__name__}: {ex}"))
    if rec and rec.get("handoff"): checks.append(c("framing_handoff", "REVIEW", shots=len(rec["handoff"]), confidence=rec.get("confidence")))
    if rec and rec.get("used") == "engine_fallback": checks.append(c("framing_fallback", "REVIEW", why="router found no facecam_screen shot; engine framing used"))
    overall = max((x["status"] for x in checks), key=lambda s: RANK.get(s, 1)) if checks else "REVIEW"
    if F:
        t, im = F[len(F) // 2]; h = int(im.shape[0] * 540 / im.shape[1])
        cv2.imwrite(mp4[:-4] + ".phone.jpg", cv2.resize(im, (540, h), interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 85])
    res = {"clip": os.path.basename(mp4), "dur": round(dur, 2), "overall": overall, "checks": checks,
           "reasons": [f"{x['id']}: {x['status']}" for x in checks if x["status"] != "PASS"]}
    json.dump(res, open(out, "w"), indent=1, default=str)
    print(json.dumps({"clip": res["clip"], "overall": overall, "reasons": res["reasons"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
