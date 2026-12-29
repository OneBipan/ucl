"""Clip verdict, owner rule 2026-12-27 23:21 NPT: the owner picks the final clips; the checker never loops.

  hard_fail (the clip is not shown) ONLY for:
    broken_file       not decodable, no video stream, picture ending > 0.3 s before the audio, or the whole clip is one frozen picture
    black             >= 40 % of the clip near-black (mean luma < 0.06)
    silent            no audio stream, or max volume < -50 dB (unless the card's audio mode is mute_for_in_app_sound)
    wrong_size        not 1080 x 1920
    length            outside the card's window (length.min_s..max_s, or fixed_s +- 0.5 s)
    required_text     a required on-video text (hook when text.hook.required, fixed lines / CTA marked required) not
                      drawn by the renderer (checked against the EDL text the renderer drew, deterministic)
    banned_logo       a card brand.ban_logos word, or a foreign platform watermark (tiktok, capcut, ...), read by OCR on
                      >= 2 sampled frames (RapidOCR; our own drawn text is masked out); or a logo PICTURE from the card's
                      brand.ban_logo_files seen on >= 2 sampled frames (bulk/logo_match.py: ORB homography or template match,
                      colour-checked; our own drawn areas masked out)
  everything else -> rank_score (0..1) + notes: motion, sharpness, loudness vs target, face presence where the layout
  wants one, edge bands (old edge_band check, now a note), OCR of our own text, finder score, length sweet spot.

  verdict.json = {clip, hard_fail: [{id, why}], rank_score, notes: [...], metrics: {...}, qa_version}
CLI: python -m bulk.qa_card <clip.mp4> [--card card.json] [--edl clip.edl.json] [--out verdict.json]"""
import json, os, re, subprocess, sys

QA_VERSION = "qa_card 2026-12-29a (hard_fail per owner rule 2026-12-27; ranks the rest; visual banned-logo check)"
WATERMARKS = ["tiktok", "capcut", "kwai", "likee", "douyin", "snapchat", "instagram.com", "youtube.com/@", "reels"]
W, H = 1080, 1920


def _num(x, d=0.0):
    try: return float(x)
    except (TypeError, ValueError): return d


def probe(mp4):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,nb_frames,duration:format=duration", "-of", "json", mp4],
                       capture_output=True, text=True)
    if r.returncode: return None
    j = json.loads(r.stdout); v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"), None)
    return {"w": int((v or {}).get("width") or 0), "h": int((v or {}).get("height") or 0), "dur": _num((j.get("format") or {}).get("duration")),
            "vdur": _num((v or {}).get("duration")), "video": v is not None, "audio": any(s.get("codec_type") == "audio" for s in j.get("streams", []))}


def frames(mp4, fps=2.0, w=180):
    import numpy as np
    h = int(w * 16 / 9) // 2 * 2
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", mp4, "-vf", f"fps={fps},scale={w}:{h},format=gray", "-f", "rawvideo", "-"], capture_output=True, timeout=600)
    n = len(r.stdout) // (w * h)
    return np.frombuffer(r.stdout[:n * w * h], np.uint8).reshape(n, h, w).astype(np.float32) / 255.0


def volume(mp4):
    r = subprocess.run(["ffmpeg", "-v", "info", "-i", mp4, "-vn", "-af", "volumedetect,ebur128=framelog=quiet", "-f", "null", "-"], capture_output=True, text=True)
    m = re.search(r"max_volume: (-?[\d.]+|-inf) dB", r.stderr); mean = re.search(r"mean_volume: (-?[\d.]+|-inf) dB", r.stderr)
    i = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
    f = lambda v: -120.0 if (v is None or v.group(1) == "-inf") else float(v.group(1))
    return {"max_db": f(m), "mean_db": f(mean), "lufs": float(i[-1]) if i else None}


_OCR = None


def ocr_engine():
    global _OCR
    if _OCR is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
            _OCR = RapidOCR()
        except Exception: _OCR = False
    return _OCR or None


def ocr_frames(mp4, dur, n=8, mask=()):
    """-> [(t, [(text, conf, box)])] on n frames (full-res rgb), boxes inside `mask` rects (our own text) dropped."""
    import numpy as np
    eng = ocr_engine()
    if not eng: return None
    out = []
    for k in range(n):
        t = dur * (k + 0.5) / n
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", mp4, "-frames:v", "1", "-vf", "scale=720:1280", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                           capture_output=True, timeout=60)
        if len(r.stdout) < 720 * 1280 * 3: continue
        im = np.frombuffer(r.stdout[:720 * 1280 * 3], np.uint8).reshape(1280, 720, 3)
        res, _ = eng(im); L = []
        for box, txt, conf in res or []:
            xs = [p[0] * 1.5 for p in box]; ys = [p[1] * 1.5 for p in box]; b = [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]
            cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
            ours = any(m[0] <= cx <= m[0] + m[2] and m[1] <= cy <= m[1] + m[3] and (m[4] is None or m[4][0] - 0.2 <= t <= m[4][1] + 0.2) for m in mask)
            L.append((txt, float(conf), [int(v) for v in b], ours))
        out.append((round(t, 2), L))
    return out


def _norm(s): return re.sub(r"[^a-z0-9#@]", "", (s or "").lower())


def drawn_texts(edl):
    """-> [(id, text, box or None, (t0, t1))] the EDL tells the renderer to draw."""
    out = []
    for g in (edl or {}).get("graphics") or []:
        if g.get("id") in ("title_box", "text_item"): out.append((g.get("item") or g["id"], g.get("text", ""), g.get("yc"), (g.get("t0", 0), g.get("t1", 0))))
        if g.get("id") == "lyrics": out.append(("lyrics", " ".join(l["text"] for l in g.get("lines") or []), g.get("yc"), (0, 0)))
    return out


def check(mp4, card=None, edl=None):
    card = card or {}; hard, notes, M = [], [], {}
    def fail(i, why): hard.append({"id": i, "why": why})
    pr = probe(mp4) if os.path.exists(mp4) else None
    if not pr or not pr["video"] or pr["dur"] <= 0.2:
        fail("broken_file", "not decodable / no video stream"); return {"clip": os.path.basename(mp4), "hard_fail": hard, "rank_score": 0.0, "notes": notes, "metrics": M, "qa_version": QA_VERSION}
    M.update(size=[pr["w"], pr["h"]], duration=round(pr["dur"], 3), has_audio=pr["audio"])
    if pr.get("vdur") and pr["dur"] - pr["vdur"] > 0.3:
        fail("broken_file", f"video stream {pr['vdur']:.2f} s but the clip runs {pr['dur']:.2f} s (picture ends early)")
    if (pr["w"], pr["h"]) != (W, H): fail("wrong_size", f"{pr['w']}x{pr['h']} != {W}x{H}")
    from .card import length_window
    lo, hi = length_window(card) if card else (1, 600)
    if not (lo - 0.05 <= pr["dur"] <= hi + 0.05): fail("length", f"{pr['dur']:.2f} s outside the card window {lo:g}-{hi:g} s")
    import numpy as np
    F = frames(mp4)
    if len(F) < 2: fail("broken_file", "fewer than 2 frames decoded")
    else:
        luma = F.mean(axis=(1, 2)); black = float((luma < 0.06).mean()); M["black_share"] = round(black, 3)
        if black >= 0.4: fail("black", f"{black:.0%} of the clip near-black")
        diff = np.abs(np.diff(F, axis=0)).mean(axis=(1, 2)); M["motion_mean"] = round(float(diff.mean()), 4)
        if float(diff.max()) < 0.002: fail("broken_file", "the whole clip is one frozen picture")
        still = float((diff < 0.003).mean()); M["still_share"] = round(still, 3)
        if still > 0.3: notes.append(f"{still:.0%} of samples nearly still (rank -)")
        lap = [float(np.abs(np.diff(f, 2, axis=0)).mean() + np.abs(np.diff(f, 2, axis=1)).mean()) for f in F[:: max(1, len(F) // 12)]]
        M["detail"] = round(float(np.median(lap)), 4)
    mode = ((card.get("audio") or {}).get("mode")) or ((edl or {}).get("audio") or {}).get("mode") or "original"
    if not pr["audio"]: fail("silent", "no audio stream")
    else:
        v = volume(mp4); M.update(audio=v)
        if mode not in ("mute_for_in_app_sound", "mute") and v["max_db"] < -50: fail("silent", f"max volume {v['max_db']} dB")
        tgt = _num((card.get("audio") or {}).get("lufs"), -14)
        if mode not in ("mute_for_in_app_sound", "mute") and v.get("lufs") is not None and abs(v["lufs"] - tgt) > 3: notes.append(f"loudness {v['lufs']} LUFS vs target {tgt} (rank -)")
    # required text: drawn by the renderer (EDL) -- deterministic
    tx = card.get("text") or {}; dt = drawn_texts(edl); drawn = " ".join(_norm(t) for _, t, _, _ in dt)
    req = []
    if (tx.get("hook") or {}).get("required"): req.append(("hook", None))
    for k, it in enumerate(tx.get("fixed_lines") or []):
        if it.get("required", True): req.append((f"line{k}", it["text"]))
    if (tx.get("cta") or {}).get("required") and (tx.get("cta") or {}).get("text"): req.append(("cta", tx["cta"]["text"]))
    for rid, rt in req:
        if edl is None: notes.append(f"required text {rid}: no EDL to confirm it was drawn"); continue
        if rid == "hook":
            if not any(i == "title_box" and t.strip() for i, t, _, _ in dt): fail("required_text", "hook required by the card but none drawn")
        elif _norm(rt) not in drawn: fail("required_text", f"required line not drawn: {rt!r}")
    # OCR: banned logos / foreign watermarks (hard, on >= 2 frames); our own text read back (rank)
    banned = [b.lower() for b in ((card.get("brand") or {}).get("ban_logos") or []) + ((card.get("qa") or {}).get("extra_banned_text") or [])]
    if (card.get("brand") or {}).get("ban_watermarks", True): banned += WATERMARKS
    mask = []
    for g in (edl or {}).get("graphics") or []:
        if g.get("yc") is not None: mask.append((0, int(g["yc"]) - 170, W, 340, (g.get("t0", 0), g.get("t1", 1e9))))
    cy = ((edl or {}).get("captions") or {}).get("y")
    if cy: mask.append((0, int(cy) - 130, W, 260, None))
    o = ocr_frames(mp4, pr["dur"], 8, mask)
    if o is None: notes.append("OCR unavailable (rapidocr not installed): banned logo / watermark check NOT run")
    else:
        hits = {}
        for t, L in o:
            for txt, conf, box, ours in L:
                if ours or conf < 0.6: continue
                n = _norm(txt)
                for b in banned:
                    bn = _norm(b)
                    if bn and len(bn) >= 3 and bn in n: hits.setdefault(b, []).append({"t": t, "text": txt, "conf": round(conf, 2), "box": box})
        M["ocr_frames"] = len(o)
        for b, hs in hits.items():
            if len({h["t"] for h in hs}) >= 2: fail("banned_logo", f"'{b}' read on {len({h['t'] for h in hs})} frames, e.g. {hs[0]}")
            else: notes.append(f"'{b}' read once at {hs[0]['t']} s (one frame only, not failed; check by eye)")
        ours_txt = " ".join(_norm(x[0]) for _, L in o for x in L if x[3])
        if dt and edl:
            for i, t, _, _ in dt:
                words = [w for w in re.findall(r"[a-z0-9]{4,}", (t or "").lower())][:6]
                if words and not any(w in ours_txt for w in words): notes.append(f"OCR did not read back drawn text {i!r} (font / contrast? rank -)")
    # visual: banned logo PICTURES (card brand.ban_logo_files; bulk/logo_match.py: ORB + template, colour-checked), same >= 2 frames rule
    lf = [x for x in ((card.get("brand") or {}).get("ban_logo_files") or []) if x]
    if lf:
        try:
            from . import logo_match as LM
            from .card import resolve_path
            vh, vn = LM.scan(mp4, pr["dur"], [resolve_path(x, card) for x in lf], 8, mask)
            notes += vn; M["logo_visual"] = {k: len(v) for k, v in vh.items()}
            for name, hs in vh.items():
                if len({h["t"] for h in hs}) >= 2: fail("banned_logo", f"logo picture '{name}' seen on {len({h['t'] for h in hs})} frames ({hs[0]['method']}), e.g. {hs[0]}")
                else: notes.append(f"logo picture '{name}' seen once at {hs[0]['t']} s ({hs[0]['method']}; one frame only, not failed; check by eye)")
        except ImportError as ex: notes.append(f"visual logo check unavailable ({ex.name} not installed): banned logo pictures NOT checked")
    # edge bands: old edge_band check as a note only
    try:
        from . import qa_output as QO
        import numpy as np
        Fr = QO.frames(mp4, n=6)[0]
        seam = int(((edl or {}).get("layout") or {}).get("seam") or 0)
        eb = QO.edge_band(Fr, seam, None) if Fr else None
        if eb and eb["status"] != "PASS": notes.append(f"edge_band: {len(eb['evidence'].get('bands') or [])} flat band(s) at panel edges (note only)"); M["edge_band"] = eb["evidence"].get("bands", [])[:4]
    except Exception as ex: notes.append(f"edge_band note skipped: {type(ex).__name__}")
    # rank score
    wts = dict({"motion": 0.25, "detail": 0.15, "loud": 0.15, "length": 0.15, "finder": 0.3}, **((card.get("qa") or {}).get("rank_weights") or {}))
    mot = min(1.0, _num(M.get("motion_mean")) / 0.04); det = min(1.0, _num(M.get("detail")) / 0.05)
    lu = (M.get("audio") or {}).get("lufs"); loud = 1.0 if mode in ("mute", "mute_for_in_app_sound") else (max(0.0, 1 - abs(_num(lu, -30) + 14) / 8) if lu is not None else 0.3)
    d = pr["dur"]; ln = 1.0 if 15 <= d <= 45 else (0.7 if 10 <= d <= 60 else 0.4)
    fs = _num(((edl or {}).get("provenance") or {}).get("finder_score"), 0.5)
    score = (wts["motion"] * mot + wts["detail"] * det + wts["loud"] * loud + wts["length"] * ln + wts["finder"] * fs) / sum(wts.values())
    score -= 0.03 * len([n for n in notes if "rank -" in n])
    return {"clip": os.path.basename(mp4), "hard_fail": hard, "rank_score": round(max(0.0, min(1.0, score)), 3), "notes": notes, "metrics": M,
            "qa_version": QA_VERSION}


def main(a):
    if not a: print(__doc__); return 2
    card = None; edl = None
    if "--card" in a:
        from . import card as C
        card = C.resolve(C.load(a[a.index("--card") + 1]))
    if "--edl" in a:
        with open(a[a.index("--edl") + 1]) as f: edl = json.load(f)
    v = check(a[0], card, edl)
    js = json.dumps(v, indent=1, ensure_ascii=False, default=str)
    if "--out" in a:
        with open(a[a.index("--out") + 1], "w") as f: f.write(js)
    print(js); return 1 if v["hard_fail"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
