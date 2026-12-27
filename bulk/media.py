"""Media analysis for the card path (CPU only, free models): probe, faces (YuNet, OpenCV), smoothed subject path, word
timings (faster-whisper, MIT), beats (librosa, ISC), motion / brightness profile, loudness. Every heavy result is cached
by file + span (UCL_CACHE, default ~/.cache/ucl) so a re-render never re-analyses.

Licences: YuNet (MIT, opencv_zoo), faster-whisper (MIT) with Whisper weights (MIT), librosa (ISC). No AGPL / NC models."""
import hashlib, json, os, subprocess, urllib.request

CACHE = os.environ.get("UCL_CACHE") or os.path.expanduser("~/.cache/ucl")
YUNET_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
YUNET_SHA = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"


def _ck(*parts):
    h = hashlib.sha256()
    for p in parts:
        if isinstance(p, str) and os.path.exists(p):
            st = os.stat(p); h.update(f"{os.path.abspath(p)}|{st.st_size}|{int(st.st_mtime)}".encode())
        else: h.update(json.dumps(p, sort_keys=True, default=str).encode())
    return h.hexdigest()[:24]


def _cached(kind, key, fn):
    d = os.path.join(CACHE, kind); os.makedirs(d, exist_ok=True); p = os.path.join(d, key + ".json")
    if os.path.exists(p):
        with open(p) as f: return json.load(f)
    v = fn()
    with open(p + ".tmp", "w") as f: json.dump(v, f)
    os.replace(p + ".tmp", p)
    return v


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,avg_frame_rate:format=duration", "-of", "json", path],
                       capture_output=True, text=True)
    if r.returncode: raise RuntimeError(f"ffprobe failed on {path}: {r.stderr[-300:]}")
    j = json.loads(r.stdout); v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"), None)
    a = any(s.get("codec_type") == "audio" for s in j.get("streams", []))
    fr = (v or {}).get("avg_frame_rate") or "0/1"; n, d = (fr.split("/") + ["1"])[:2]
    fps = float(n) / float(d) if float(d or 0) else 0.0
    return {"w": int((v or {}).get("width") or 0), "h": int((v or {}).get("height") or 0), "fps": round(fps, 3),
            "dur": float((j.get("format") or {}).get("duration") or 0), "has_video": v is not None, "has_audio": a}


def gray_frames(path, a, b, fps=2.0, w=320):
    """-> (times, frames[n, h, w] uint8) decoded at fps (source clock seconds)."""
    import numpy as np
    pr = probe(path); h = max(2, int(round(pr["h"] * w / max(1, pr["w"]) / 2)) * 2)
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{a:.3f}", "-t", f"{max(0.1, b - a):.3f}", "-i", path, "-vf", f"fps={fps},scale={w}:{h},format=gray",
                        "-f", "rawvideo", "-"], capture_output=True, timeout=600)
    n = len(r.stdout) // (w * h)
    F = np.frombuffer(r.stdout[:n * w * h], np.uint8).reshape(n, h, w)
    return [round(a + i / fps, 3) for i in range(n)], F


def rgb_frames(path, ts, w=640):
    """-> list of (t, BGR frame at width w) for the given source times (one seek per time)."""
    import numpy as np
    pr = probe(path); h = max(2, int(round(pr["h"] * w / max(1, pr["w"]) / 2)) * 2); out = []
    for t in ts:
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0, t):.3f}", "-i", path, "-frames:v", "1", "-vf", f"scale={w}:{h}", "-f", "rawvideo",
                            "-pix_fmt", "bgr24", "-"], capture_output=True, timeout=120)
        if len(r.stdout) >= w * h * 3: out.append((t, np.frombuffer(r.stdout[:w * h * 3], np.uint8).reshape(h, w, 3)))
    return out


# ------------------------------------------------------------------ faces (YuNet)
def yunet_path():
    p = os.environ.get("UCL_YUNET") or os.path.join(os.path.expanduser("~/.cache/ucl_models"), "face_detection_yunet_2023mar.onnx")
    if not os.path.exists(p):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        data = urllib.request.urlopen(YUNET_URL, timeout=60).read()
        if hashlib.sha256(data).hexdigest() != YUNET_SHA: raise RuntimeError("YuNet model sha256 mismatch")
        with open(p, "wb") as f: f.write(data)
    return p


def faces(path, a, b, fps=3.0, w=640, min_score=0.7):
    """-> [{t, faces: [[x, y, w, h, score], ...] in SOURCE px}] sampled at fps over [a, b] (cached)."""
    def run():
        import cv2, numpy as np
        pr = probe(path); sc = pr["w"] / float(w); h = max(2, int(round(pr["h"] / sc / 2)) * 2)
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{a:.3f}", "-t", f"{max(0.1, b - a):.3f}", "-i", path, "-vf", f"fps={fps},scale={w}:{h}",
                            "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True, timeout=900)
        n = len(r.stdout) // (w * h * 3); det = cv2.FaceDetectorYN.create(yunet_path(), "", (w, h), min_score, 0.3, 50); out = []
        for i in range(n):
            im = np.frombuffer(r.stdout[i * w * h * 3:(i + 1) * w * h * 3], np.uint8).reshape(h, w, 3)
            _, fs = det.detect(im); L = []
            for f in (fs if fs is not None else []):
                L.append([round(float(f[0]) * sc, 1), round(float(f[1]) * sc, 1), round(float(f[2]) * sc, 1), round(float(f[3]) * sc, 1), round(float(f[14]), 3)])
            out.append({"t": round(a + i / fps, 3), "faces": L})
        return out
    return _cached("faces", _ck(path, a, b, fps, w, min_score, "v1"), run)


def scene_cuts(path, a, b, thr=0.35):
    """Hard cuts (source clock) by grey-frame difference at 6 fps."""
    import numpy as np
    def run():
        ts, F = gray_frames(path, a, b, fps=6.0, w=160)
        if len(F) < 3: return []
        d = np.abs(np.diff(F.astype(np.int16), axis=0)).mean(axis=(1, 2)) / 255.0
        return [ts[i + 1] for i in range(len(d)) if d[i] > thr and d[i] > 3 * (np.median(d) + 1e-3)]
    return _cached("cuts", _ck(path, a, b, thr, "v1"), run)


def subject_path(path, a, b, crop_w, src_w, rate=4.0, dead=0.12, max_speed=0.25, pick="largest"):
    """Smoothed crop x path for subject_track: faces at 3 fps -> largest (or most central) face centre -> per shot
    (reset at hard cuts): hold still while the subject stays inside the inner 70 % of the window (dead zone), else
    move towards it at <= max_speed crop-widths / s; frames without a face keep the last good x (never jump to centre).
    -> (keys [(t_out, x, 0)] at `rate`/s on the span's own clock, report)."""
    import numpy as np
    fs = faces(path, a, b)
    cuts = [c - a for c in scene_cuts(path, a, b)]
    raw = []
    for s in fs:
        if not s["faces"]: raw.append((s["t"] - a, None)); continue
        f = max(s["faces"], key=lambda q: q[2] * q[3]) if pick == "largest" else min(s["faces"], key=lambda q: abs(q[0] + q[2] / 2 - src_w / 2))
        raw.append((s["t"] - a, f[0] + f[2] / 2))
    seen = [c for _, c in raw if c is not None]
    if not seen: return [(0.0, int((src_w - crop_w) / 2), 0)], {"faces_seen": 0, "fallback": "centre (no face found)"}
    # median smooth over 5 samples
    xs, last = [], seen[0]
    for i, (t, c) in enumerate(raw):
        win = [cc for _, cc in raw[max(0, i - 2): i + 3] if cc is not None]
        if win: last = float(np.median(win))
        xs.append((t, last))
    D = b - a; n = max(1, int(D * rate)); out = []; cx = None; vmax = max_speed * crop_w / rate
    shots = [0.0] + [c for c in cuts if 0 < c < D] + [D + 1]
    for q in range(n + 1):
        t = min(D, q / rate)
        tgt = np.interp(t, [p[0] for p in xs], [p[1] for p in xs])
        new_shot = any(abs(t - c) < 0.5 / rate for c in shots[1:-1])
        if cx is None or new_shot: cx = tgt
        elif abs(tgt - cx) > dead * crop_w * 0.5 / 0.35:      # subject left the inner 70 % band of the window
            cx += max(-vmax, min(vmax, tgt - cx))
        x = int(max(0, min(src_w - crop_w, cx - crop_w / 2))) // 2 * 2
        if not out or out[-1][1] != x or new_shot: out.append((round(t, 3), x, 0))
    if len(out) > 1 and out[-1][0] < D: out.append((round(D, 3), out[-1][1], 0))
    return out, {"faces_seen": len(seen), "samples": len(raw), "cuts": [round(c, 2) for c in cuts], "keys": len(out)}


def speaker_boxes(path, a, b, src_w, src_h):
    """Two speakers for the two_speaker stack: faces clustered by x into two groups -> two face centres [(cx, cy, fw)],
    left first; None when fewer than two stable people are seen (the caller falls back)."""
    import numpy as np
    fs = faces(path, a, b, fps=2.0)
    pts = [(f[0] + f[2] / 2, f[1] + f[3] / 2, f[2]) for s in fs for f in s["faces"] if f[2] > src_w * 0.03]
    if len(pts) < 4: return None
    xs = np.array([p[0] for p in pts]); c1, c2 = np.percentile(xs, 20), np.percentile(xs, 80)
    for _ in range(10):
        g = np.abs(xs - c1) <= np.abs(xs - c2); c1 = xs[g].mean() if g.any() else c1; c2 = xs[~g].mean() if (~g).any() else c2
    g = np.abs(xs - c1) <= np.abs(xs - c2)
    if g.sum() < 2 or (~g).sum() < 2 or abs(c2 - c1) < src_w * 0.12: return None
    P = np.array(pts)
    a_, b_ = P[g], P[~g]
    out = sorted([(float(np.median(q[:, 0])), float(np.median(q[:, 1])), float(np.median(q[:, 2]))) for q in (a_, b_)])
    return out


def cam_box(path, a, b, src_w, src_h):
    """Facecam overlay box for facecam_screen when the card gives none: the face seen in most samples at a near-constant
    place (a camera overlay does not move) -> a box around it, ~3.2 face widths wide, clamped to the frame. -> [x, y, w, h] or None."""
    import numpy as np
    fs = faces(path, a, b, fps=1.0)
    pts = [(f[0] + f[2] / 2, f[1] + f[3] / 2, f[2], f[3]) for s in fs for f in s["faces"]]
    if len(pts) < max(3, len(fs) // 3): return None
    P = np.array(pts); cx, cy = np.median(P[:, 0]), np.median(P[:, 1])
    near = P[(np.abs(P[:, 0] - cx) < src_w * 0.05) & (np.abs(P[:, 1] - cy) < src_h * 0.08)]
    if len(near) < max(3, len(fs) // 3): return None
    fw = float(np.median(near[:, 2])); fh = float(np.median(near[:, 3]))
    w = min(src_w * 0.45, fw * 4.2); h = min(src_h * 0.6, fh * 3.6)
    x = max(0, min(src_w - w, cx - w / 2)); y = max(0, min(src_h - h, cy - h * 0.42))
    return [int(x) // 2 * 2, int(y) // 2 * 2, int(w) // 2 * 2, int(h) // 2 * 2, int(cx), int(cy)]   # + the face centre


# ------------------------------------------------------------------ speech (faster-whisper)
def transcribe(path, a, b, model="base", lang=None):
    """Word timings on [a, b] -> [{w, s, e, p}] on the span clock (0 = a). Cached."""
    def run():
        import numpy as np
        from faster_whisper import WhisperModel
        # decoded by ffmpeg here (16 kHz mono float32), not by faster-whisper's PyAV path: PyAV 19 broke its open() call
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", path, "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                           capture_output=True, check=True, timeout=600)
        audio = np.frombuffer(r.stdout, np.float32).copy()
        if audio.size < 1600: return []
        m = WhisperModel(model, device="cpu", compute_type="int8", cpu_threads=max(1, (os.cpu_count() or 2)))
        segs, info = m.transcribe(audio, word_timestamps=True, vad_filter=True, language=lang, beam_size=1)
        out = []
        for sg in segs:
            for w in sg.words or []:
                t = w.word.strip()
                if t: out.append({"w": t, "s": round(w.start, 3), "e": round(w.end, 3), "p": round(w.probability, 3)})
        return out
    return _cached("asr", _ck(path, a, b, model, lang, "v1"), run)


# ------------------------------------------------------------------ music
def beats(song, offset=0.0, length=None):
    """-> {tempo, beats: [s], strong: [s] (every 4th from the strongest phase), drop: s, len} on the snippet clock. Cached."""
    def run():
        import librosa, numpy as np
        y, sr = librosa.load(song, sr=22050, mono=True, offset=float(offset), duration=length)
        env = librosa.onset.onset_strength(y=y, sr=sr)
        tempo, bt = librosa.beat.beat_track(onset_envelope=env, sr=sr, units="frames")
        T = librosa.frames_to_time(bt, sr=sr).tolist(); tempo = float(np.atleast_1d(tempo)[0])
        if tempo < 75 and len(T) > 2:                        # half tempo: add the off-beats
            T = sorted(T + [(x + y_) / 2 for x, y_ in zip(T, T[1:])]); tempo *= 2
        st = env[bt] if len(bt) else np.array([])
        phase = int(np.argmax([st[k::4].sum() for k in range(4)])) if len(st) >= 8 else 0
        strong = T[phase::4]
        rms = librosa.feature.rms(y=y)[0]; rt = librosa.frames_to_time(np.arange(len(rms)), sr=sr)
        sm = np.convolve(rms, np.ones(20) / 20, mode="same"); rise = np.diff(sm, prepend=sm[0])
        drop = float(rt[int(np.argmax(rise[10:]) + 10)]) if len(rise) > 20 else 0.0
        return {"tempo": round(tempo, 2), "beats": [round(x, 3) for x in T], "strong": [round(x, 3) for x in strong], "drop": round(drop, 3),
                "len": round(len(y) / sr, 3)}
    return _cached("beats", _ck(song, offset, length, "v2"), run)


def motion_profile(path, a, b, fps=2.0):
    """Per sample: mean abs frame difference (0..1), brightness (0..1), detail (edge energy) -> [{t, motion, bright, detail}]."""
    import numpy as np
    def run():
        ts, F = gray_frames(path, a, b, fps=fps, w=160)
        if len(F) < 2: return []
        Ff = F.astype(np.float32) / 255.0; out = []
        for i in range(len(F)):
            m = float(np.abs(Ff[i] - Ff[i - 1]).mean()) if i else 0.0
            gx = np.abs(np.diff(Ff[i], axis=1)).mean()
            out.append({"t": ts[i], "motion": round(m, 4), "bright": round(float(Ff[i].mean()), 4), "detail": round(float(gx), 4)})
        return out
    return _cached("motion", _ck(path, a, b, fps, "v1"), run)


def loudness(path):
    """-> {mean_db, max_db} of the whole file (volumedetect)."""
    import re
    r = subprocess.run(["ffmpeg", "-v", "info", "-i", path, "-vn", "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True)
    m = re.search(r"mean_volume: (-?[\d.]+|-inf) dB", r.stderr); x = re.search(r"max_volume: (-?[\d.]+|-inf) dB", r.stderr)
    f = lambda v: -120.0 if (v is None or v.group(1) == "-inf") else float(v.group(1))
    return {"mean_db": f(m), "max_db": f(x), "has_audio": bool(m)}


def burned_text(path, a, b, n=3, band=(0.62, 0.97)):
    """Burned-in subtitle / caption lines of the source: RapidOCR on n frames, lines whose centre sits in the bottom band
    (share of the height). -> [{t, box: [x, y, w, h] source px, text}] (cached); None when OCR is unavailable."""
    def run():
        try:
            from rapidocr_onnxruntime import RapidOCR
        except Exception: return None
        eng = RapidOCR(); pr = probe(path); out = []
        for t, im in rgb_frames(path, [a + (b - a) * (k + 0.5) / n for k in range(n)], w=960):
            sc = pr["w"] / 960.0; h = im.shape[0]; y0 = int(h * band[0]); res, _ = eng(im[y0:int(h * band[1])])
            for box, txt, conf in res or []:
                if float(conf) < 0.6 or len(txt.strip()) < 4: continue
                xs = [p[0] for p in box]; ys = [p[1] + y0 for p in box]
                out.append({"t": round(t, 2), "box": [int(min(xs) * sc), int(min(ys) * sc), int((max(xs) - min(xs)) * sc), int((max(ys) - min(ys)) * sc)], "text": txt})
        return out
    return _cached("burned", _ck(path, a, b, n, band, "v1"), run)
