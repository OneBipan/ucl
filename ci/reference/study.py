#!/usr/bin/env python3
"""Reference study of one finished short (any creator). Runs on the Actions runner only.
usage: study.py <video.mp4> <outdir> <label>
Writes <outdir>/study.json, measure.json (+_ocr_rows), sheet_1fps.jpg, start_4fps.jpg, end_4fps.jpg, captions_4fps.jpg,
caption_anim_10fps.jpg. Measures: probe, cuts, zoom/punch (ORB similarity scale between 4 fps frames), layout (horizontal seams +
Haar faces), caption change times + style (from measure_reference OCR rows at 2 fps), transcript (Parakeet via sherpa-onnx)."""
import json, os, subprocess, sys, glob, time, signal
import numpy as np, cv2
from PIL import Image, ImageDraw
V, OUT, LABEL = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(OUT, exist_ok=True)
TM = {}; T0 = time.time()
def tick(k): TM[k] = round(time.time() - T0, 1); print(LABEL, k, TM[k], flush=True)
def sh(c, timeout=None):
    try: return subprocess.run(c, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired: TM.setdefault("timeouts", []).append(c[1][-24:]); return subprocess.CompletedProcess(c, 1, "", "")
pr = json.loads(sh(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", V]).stdout)
vs = next(s for s in pr["streams"] if s["codec_type"] == "video"); W, H = int(vs["width"]), int(vs["height"])
dur = float(pr["format"]["duration"])
# 2. 4 fps frames at 360 w
fd = f"{OUT}/_f"; os.makedirs(fd, exist_ok=True)
sh(["ffmpeg", "-v", "error", "-i", V, "-vf", "fps=4,scale=360:-2", f"{fd}/%05d.jpg"])
tick("frames"); F = sorted(glob.glob(f"{fd}/*.jpg")); ts = [(i + 0.5) / 4 for i in range(len(F))]
def sheet(idx, path, cols=8, title=""):
    idx = [i for i in idx if 0 <= i < len(F)]
    if not idx: return None
    ims = [Image.open(F[i]) for i in idx]; w, h = ims[0].size; rws = (len(ims) + cols - 1) // cols
    S = Image.new("RGB", (cols * w, rws * (h + 18) + 20), "black"); d = ImageDraw.Draw(S); d.text((4, 4), title, fill="yellow")
    for k, (i, im) in enumerate(zip(idx, ims)):
        x, y = (k % cols) * w, 20 + (k // cols) * (h + 18); S.paste(im, (x, y)); d.text((x + 4, y + h + 2), f"{ts[i]:.2f}s", fill="white")
    S.save(path, quality=82); return os.path.basename(path)
sheets = {"sheet_1fps": sheet(list(range(2, len(F), 4)), f"{OUT}/sheet_1fps.jpg", 10, f"{LABEL} 1 fps"),
          "start_4fps": sheet(list(range(0, 12)), f"{OUT}/start_4fps.jpg", 6, f"{LABEL} first 3 s @4fps"),
          "end_4fps": sheet(list(range(len(F) - 8, len(F))), f"{OUT}/end_4fps.jpg", 8, f"{LABEL} last 2 s @4fps")}
# 3. zoom / punch: similarity transform between consecutive 4 fps frames
orb = cv2.ORB_create(800); bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True); scale = [1.0]; prev = None
for p in F:
    g = cv2.cvtColor(cv2.imread(p), cv2.COLOR_BGR2GRAY); kp, de = orb.detectAndCompute(g, None); s = 1.0
    if prev is not None and de is not None and prev[1] is not None and len(kp) > 20:
        m = bf.match(prev[1], de)
        if len(m) > 20:
            A, inl = cv2.estimateAffinePartial2D(np.float32([prev[0][x.queryIdx].pt for x in m]), np.float32([kp[x.trainIdx].pt for x in m]))
            if A is not None and inl is not None and inl.sum() > 15: s = float(np.hypot(A[0, 0], A[1, 0]))
    if prev is not None: scale.append(round(s, 4))
    prev = (kp, de)
# 1. engine measurement tool (cuts, loudness, OCR bands at 2 fps)
sh([sys.executable, os.path.join(os.path.dirname(__file__), "measure_reference.py"), V, f"{OUT}/measure.json", "--fps", "2"], timeout=300)
tick("measure")
M = json.load(open(f"{OUT}/measure.json"))["measured"] if os.path.exists(f"{OUT}/measure.json") else {}
rows = json.load(open(f"{OUT}/measure_ocr_rows.json")) if os.path.exists(f"{OUT}/measure_ocr_rows.json") else []
tick("zoom"); cuts = M.get("scene_cuts_adaptive_s", [])
near_cut = lambda t: any(abs(t - c) < 0.4 for c in cuts)
zoom_events = [{"t": ts[i], "scale_step": scale[i]} for i in range(1, len(scale)) if abs(scale[i] - 1) > 0.025 and not near_cut(ts[i])]
cum = np.cumprod(scale); slow = float(cum.max() / max(cum.min(), 1e-6))
# 4. layout: strong full-width horizontal seams (split screen) + faces (1 fps)
HC = os.environ.get("HAAR") or (getattr(cv2, "data", None) and cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
haar = cv2.CascadeClassifier(HC) if hasattr(cv2, "CascadeClassifier") and HC else None; seams, faces = [], []
for i in range(2, len(F), 4):
    im = cv2.imread(F[i]); g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).astype(float); h = g.shape[0]
    rd = np.abs(np.diff(g, axis=0)).mean(1); band = rd[int(h * .2):int(h * .8)]
    j = int(band.argmax()); 
    if band[j] > 4 * np.median(rd) + 8: seams.append(round((j + int(h * .2)) / h, 3))
    fs = haar.detectMultiScale(g.astype(np.uint8), 1.1, 5, minSize=(24, 24)) if haar is not None else []
    for (x, y, w_, h_) in fs: faces.append({"t": ts[i], "cy": round((y + h_ / 2) / h, 3), "cx": round((x + w_ / 2) / im.shape[1], 3), "w_share": round(w_ / im.shape[1], 3)})
nsamp = len(range(2, len(F), 4)) or 1
seam_med = float(np.median(seams)) if seams else None
layout_guess = ("split" if len(seams) > 0.5 * nsamp else "full") + ("+face" if len({f['t'] for f in faces}) > 0.3 * nsamp else "")
tick("layout")
# 5. captions: caption-band text changes from OCR rows (2 fps)
per = {}
for r in rows:
    if r.get("band") == "captions" or r.get("band") == "middle": per.setdefault(r["t"], []).append(r)
seq = sorted(per.items()); changes = []
for (t0, a), (t1, b) in zip(seq, seq[1:]):
    if " ".join(x["text"].upper() for x in a) != " ".join(x["text"].upper() for x in b): changes.append(t1)
words_pp = [len(v) for _, v in seq]; glyph = [x["h"] for _, v in seq for x in v]; cy = [x["cy"] / H for _, v in seq for x in v]
cols = {}
for _, v in seq:
    for x in v: cols[x["color"]] = cols.get(x["color"], 0) + 1
cap = {"frames_with_text": len(seq), "change_times_s": changes[:80], "pages_per_s": round(len(changes) / dur, 2),
       "words_per_frame_median": float(np.median(words_pp)) if words_pp else None, "glyph_h_share_median": round(float(np.median(glyph)) / H, 4) if glyph else None,
       "centre_y_frac_median": round(float(np.median(cy)), 3) if cy else None, "colors": cols,
       "all_caps_share": round(sum(1 for _, v in seq for x in v if x["text"].upper() == x["text"]) / max(1, len(glyph)), 2),
       "sample_pages": [" ".join(x["text"] for x in v) for _, v in seq[:12]]}
idx = []
for c in changes[:6]:
    k = int(c * 4); idx += [k - 2, k - 1, k, k + 1]
sheets["captions_4fps"] = sheet(sorted(set(idx)), f"{OUT}/captions_4fps.jpg", 8, f"{LABEL} around caption changes @4fps")
# 10 fps strip around first 3 changes (animation), 540 w
anim = []
for n, c in enumerate(changes[:3]):
    d2 = f"{OUT}/_a{n}"; os.makedirs(d2, exist_ok=True)
    sh(["ffmpeg", "-v", "error", "-ss", f"{max(0, c - 0.6):.2f}", "-t", "1.0", "-i", V, "-vf", "fps=10,scale=270:-2", f"{d2}/%03d.jpg"])
    anim += [(max(0, c - 0.6) + (i + 0.5) / 10, p) for i, p in enumerate(sorted(glob.glob(f"{d2}/*.jpg")))]
if anim:
    w, h = Image.open(anim[0][1]).size; S = Image.new("RGB", (10 * w, ((len(anim) + 9) // 10) * (h + 18)), "black"); d = ImageDraw.Draw(S)
    for k, (t, p) in enumerate(anim):
        x, y = (k % 10) * w, (k // 10) * (h + 18); S.paste(Image.open(p), (x, y)); d.text((x + 4, y + h + 2), f"{t:.2f}s", fill="white")
    S.save(f"{OUT}/caption_anim_10fps.jpg", quality=82); sheets["caption_anim_10fps"] = "caption_anim_10fps.jpg"
# 6. transcript (Parakeet TDT int8, sherpa-onnx), 25 s chunks
tick("captions"); tx = {"text": "", "words": []}
def _al(*_): raise TimeoutError("asr > 300 s")
signal.signal(signal.SIGALRM, _al); signal.alarm(200)
try:
    import sherpa_onnx
    md = os.environ["ASR_DIR"]; f = lambda p: os.path.join(md, p)
    rec = sherpa_onnx.OfflineRecognizer.from_transducer(encoder=f("encoder.int8.onnx"), decoder=f("decoder.int8.onnx"), joiner=f("joiner.int8.onnx"),
          tokens=f("tokens.txt"), num_threads=2, sample_rate=16000, feature_dim=80, decoding_method="greedy_search", model_type="nemo_transducer")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", V, "-ac", "1", "-ar", "16000", "-f", "f32le", "-"], capture_output=True).stdout
    x = np.frombuffer(raw, np.float32); parts = []
    for o in range(0, len(x), 16000 * 25):
        st = rec.create_stream(); st.accept_waveform(16000, x[o:o + 16000 * 25]); rec.decode_stream(st); r = st.result
        parts.append(r.text.strip()); tx["words"] += [[round(o / 16000 + t, 2), tok] for tok, t in zip(r.tokens, r.timestamps)]
    tx["text"] = " ".join(parts)
except Exception as e:
    tx["error"] = repr(e)[:300]
signal.alarm(0); tick("asr")
for p in glob.glob(f"{OUT}/_*/*.jpg"): os.remove(p)
for d in glob.glob(f"{OUT}/_*"): os.rmdir(d)
json.dump({"schema": "reference_study/v1", "label": LABEL, "duration_s": round(dur, 2), "size": f"{W}x{H}", "fps": vs.get("r_frame_rate"),
           "cuts_s": cuts, "cuts_hard_s": M.get("scene_cuts_s"), "cuts_per_10s": round(10 * len(cuts) / dur, 2), "mean_shot_s": round(dur / (len(cuts) + 1), 2),
           "loudness": M.get("loudness"), "zoom": {"events": zoom_events[:60], "cum_range": round(slow, 3), "scale_steps": scale},
           "layout": {"guess": layout_guess, "seam_y_frac_median": seam_med, "seam_frames": len(seams), "samples": nsamp, "face_detector": haar is not None, "faces": faces[:80]},
           "captions": cap, "text_top_band": M.get("text_top_band"), "text_clusters": M.get("text_clusters"), "transcript": tx, "sheets": sheets, "timing_s": TM},
          open(f"{OUT}/study.json", "w"), indent=1)
print(LABEL, dur, W, H, layout_guess, len(cuts), len(changes), len(zoom_events))
