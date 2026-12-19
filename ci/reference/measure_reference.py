"""Measure a reference / finished short with tools already installed (ffmpeg, ffprobe, tesseract, numpy, PIL) and write a
reference_profile.json. Ground truth (the engine's own .ass + source parts) is compared when given, to show measurement error.
usage: python measure_reference.py <video.mp4> <out.json> [--ass clip.ass] [--parts '[[a,b],...]'] [--fps 1]"""
import argparse, json, os, re, subprocess, tempfile, time
import numpy as np
from PIL import Image

ap = argparse.ArgumentParser()
ap.add_argument("video"); ap.add_argument("out"); ap.add_argument("--ass"); ap.add_argument("--parts"); ap.add_argument("--fps", type=float, default=1.0)
a = ap.parse_args()
T0 = time.time(); timing = {}
sh = lambda cmd: subprocess.run(cmd, capture_output=True, text=True)

def tick(name, t):
    timing[name] = round(time.time() - t, 2)

# 1. container facts
t = time.time()
pr = json.loads(sh(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", a.video]).stdout)
v = next(s for s in pr["streams"] if s["codec_type"] == "video")
dur = float(pr["format"]["duration"]); W, H = int(v["width"]), int(v["height"])
num, den = map(int, v["r_frame_rate"].split("/")); fps = num / den
has_audio = any(s["codec_type"] == "audio" for s in pr["streams"])
tick("probe", t)

# 2. scene cuts (downscaled decode)
t = time.time()
r = sh(["ffmpeg", "-v", "error", "-i", a.video, "-vf", "scale=160:-2,select='gte(scene,0)',metadata=print:file=-", "-an", "-f", "null", "-"])
sc = [(float(t), float(v)) for t, v in re.findall(r"pts_time:([\d.]+)\s+lavfi.scene_score=([\d.]+)", r.stdout.replace("\n", " "))]
cuts = [round(t, 2) for t, v in sc if v > 0.30]
scores = np.array([v for _, v in sc]) if sc else np.zeros(1)
# adaptive: a frame whose scene score is > 6x the clip's median and > 0.04 (jump cuts inside the same layout score low)
med = float(np.median(scores)); cuts_adaptive = [round(t, 2) for t, v in sc if v > max(0.04, 6 * med)]
top_scores = sorted(sc, key=lambda x: -x[1])[:6]
tick("scene_detect", t)

# 3. loudness + silence
t = time.time()
r = sh(["ffmpeg", "-v", "info", "-i", a.video, "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"])
tail = r.stderr[r.stderr.rfind("Summary:"):]
I = re.search(r"I:\s+(-?[\d.]+) LUFS", tail); LRA = re.search(r"LRA:\s+([\d.]+) LU", tail); TP = re.search(r"Peak:\s+(-?[\d.]+) dBFS", tail)
r = sh(["ffmpeg", "-v", "info", "-i", a.video, "-vn", "-af", "silencedetect=n=-30dB:d=0.5", "-f", "null", "-"])
sil = [(float(s), float(e)) for s, e in zip(re.findall(r"silence_start: ([\d.]+)", r.stderr), re.findall(r"silence_end: ([\d.]+)", r.stderr))]
# 50 ms RMS envelope (for speech/non-speech audio share)
raw = subprocess.run(["ffmpeg", "-v", "error", "-i", a.video, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True).stdout
x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768; n = 800
env = 20 * np.log10(np.sqrt(np.mean(x[: len(x) // n * n].reshape(-1, n) ** 2, axis=1)) + 1e-6)
tick("audio", t)

# 4. frames -> OCR (tesseract TSV, sparse text) -> text boxes per frame
t = time.time()
tmp = tempfile.mkdtemp(prefix="refmeas_")
sh(["ffmpeg", "-v", "error", "-i", a.video, "-vf", f"fps={a.fps}", os.path.join(tmp, "f_%04d.png")])
frames = sorted(os.listdir(tmp)); rows = []
for i, fn in enumerate(frames):
    ts = (i + 0.5) / a.fps
    p = os.path.join(tmp, fn)
    tsv = sh(["tesseract", p, "-", "--psm", "11", "tsv"]).stdout.splitlines()[1:]
    im = np.asarray(Image.open(p).convert("RGB")).astype(int)
    for ln in tsv:
        c = ln.split("\t")
        if len(c) < 12 or not c[11].strip() or float(c[10]) < 60: continue
        txt = re.sub(r"[^A-Za-z0-9'$!?.,]", "", c[11])
        if len(re.sub(r"[^A-Za-z0-9]", "", txt)) < 2: continue
        l, tp, w, h = map(int, c[6:10])
        box = im[tp:tp + h, l:l + w].reshape(-1, 3)
        bright = box[box.sum(1) > 450]                       # glyph fill pixels (text is light on dark stroke)
        col = "none"
        if len(bright) > 20:
            m = bright.mean(0); col = "yellow" if m[2] < 0.75 * m[0] and m[1] > 150 else "red" if m[0] > 180 and m[1] < 120 else "white"
        rows.append({"t": round(ts, 2), "text": txt, "x": l, "y": tp, "w": w, "h": h, "cy": tp + h / 2, "color": col, "conf": float(c[10])})
for fn in frames: os.remove(os.path.join(tmp, fn))
os.rmdir(tmp)
tick("ocr", t)

# 5. group text into bands: top band (hook/title) vs lower band (captions)
def band(r): return "top" if r["cy"] < H * 0.35 else "captions" if r["cy"] > H * 0.45 else "middle"
for r in rows: r["band"] = band(r)
def stats(rs):
    if not rs: return None
    per_frame = {}
    for r in rs: per_frame.setdefault(r["t"], []).append(r)
    cols = {}
    for r in rs: cols[r["color"]] = cols.get(r["color"], 0) + 1
    return {"frames_with_text": len(per_frame), "words_per_frame_median": float(np.median([len(v) for v in per_frame.values()])),
            "glyph_height_px_median": float(np.median([r["h"] for r in rs])), "centre_y_px_median": float(np.median([r["cy"] for r in rs])),
            "centre_y_frac": round(float(np.median([r["cy"] for r in rs])) / H, 3),
            "x_span_px": [int(min(r["x"] for r in rs)), int(max(r["x"] + r["w"] for r in rs))], "color_counts": cols,
            "first_seen_s": min(per_frame), "last_seen_s": max(per_frame),
            "all_caps_share": round(sum(1 for r in rs if r["text"].upper() == r["text"]) / len(rs), 2)}
top, capb = [r for r in rows if r["band"] == "top"], [r for r in rows if r["band"] == "captions"]
# rows clustered by vertical position (40 px bins); per cluster: persistence and how often its text changes between frames
clusters = {}
for r in rows: clusters.setdefault(int(r["cy"] // 40) * 40, []).append(r)
cl_out = []
for y0, rs in sorted(clusters.items()):
    per = {}
    for r in rs: per.setdefault(r["t"], []).append(r["text"].upper())
    seq = [" ".join(sorted(v)) for _, v in sorted(per.items())]
    changes = sum(1 for p, q in zip(seq, seq[1:]) if p != q)
    if len(per) < 3: continue
    cl_out.append({"y_bin": y0, "frames": len(per), "change_rate": round(changes / max(1, len(seq) - 1), 2),
                   "glyph_h_median": float(np.median([r["h"] for r in rs])), "words_per_frame_median": float(np.median([len(v) for v in per.values()])),
                   "colors": {c: sum(1 for r in rs if r["color"] == c) for c in {r["color"] for r in rs}},
                   "sample": seq[:3], "first_s": min(per), "last_s": max(per)})
json.dump(rows, open(a.out.replace(".json", "_ocr_rows.json"), "w"))

# 6. speech coverage (from .ass word timings when given; a reference video would use ASR here)
speech = None; gt = {}
if a.ass:
    evs = []
    for ln in open(a.ass):
        if ln.startswith("Dialogue:"):
            f = ln.split(",", 9); s = f[1]; e = f[2]; style = f[3]; txt = f[9]
            tos = lambda z: sum(float(p) * m for p, m in zip(z.split(":"), (3600, 60, 1)))
            evs.append((tos(s), tos(e), style, txt))
    cap = [e for e in evs if e[2] == "Cap"]; hk = [e for e in evs if e[2] == "Hook"]
    fsz = re.search(r"Style: Cap,[^,]+,(\d+)", open(a.ass).read()); pos = re.search(r"\\pos\((\d+),(\d+)\)", cap[0][3]) if cap else None
    words_pages = [len(re.sub(r"\{[^}]*\}", "", e[3]).split()) for e in cap]
    gt = {"caption_font_size_ass": int(fsz.group(1)) if fsz else None, "caption_pos": [int(pos.group(1)), int(pos.group(2))] if pos else None,
          "words_per_page_ass_median": float(np.median(words_pages)) if words_pages else None,
          "hook_events": [(round(e[0], 2), round(e[1], 2), re.sub(r"\{[^}]*\}", "", e[3])) for e in hk]}
    covered = np.zeros(len(env), bool)
    for s, e, *_ in cap: covered[int(s / 0.05): int(e / 0.05) + 1] = True
    loud = env > -35
    speech = {"loud_share": round(float(loud.mean()), 3), "loud_not_covered_by_words_share": round(float((loud & ~covered).sum() / max(1, loud.sum())), 3)}
if a.parts:
    parts = json.loads(a.parts); acc = 0; joins = []
    for (s, e) in parts[:-1]: acc += e - s; joins.append(round(acc, 2))
    gt["true_cut_times_s"] = joins

prof = {"schema": "reference_profile/v0", "file": os.path.basename(a.video),
        "measured": {"duration_s": round(dur, 2), "size": f"{W}x{H}", "aspect": "9:16" if abs(W / H - 9 / 16) < 0.02 else f"{W}:{H}", "fps": round(fps, 2),
                     "has_audio": has_audio, "scene_cuts_s": cuts, "cuts_per_10s": round(10 * len(cuts) / dur, 2),
                     "scene_cuts_adaptive_s": cuts_adaptive, "scene_score_median": round(med, 4), "scene_top_scores": [(round(t, 2), round(v, 3)) for t, v in top_scores],
                     "mean_shot_s": round(dur / (len(cuts) + 1), 2),
                     "loudness": {"integrated_lufs": float(I.group(1)) if I else None, "lra_lu": float(LRA.group(1)) if LRA else None,
                                  "true_peak_dbfs": float(TP.group(1)) if TP else None},
                     "silences_over_0_5s": sil, "speech_vs_audio": speech,
                     "text_top_band": stats(top), "text_caption_band": stats(capb), "text_clusters": cl_out, "ocr_frames": len(frames), "ocr_fps": a.fps},
        "ground_truth": gt,
        "needs_interpretation": ["hook wording quality / curiosity", "emotional arc (setup -> payoff)", "whether music is licensed/trending",
                                 "font family name (OCR gives size/colour/case, not the family)", "caption animation style (needs >=10 fps frame strips)",
                                 "what the moment is about / why it works"],
        "timing_s": timing, "total_s": round(time.time() - T0, 2)}
json.dump(prof, open(a.out, "w"), indent=1)
print(json.dumps(prof, indent=1)[:4000])
