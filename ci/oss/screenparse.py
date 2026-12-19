#!/usr/bin/env python3
"""UCL framing trial: docling-project/ScreenParser (Apache-2.0, YOLO11-L via ultralytics) on stills, CPU only.
usage: screenparse.py <best.pt> <out_dir> <still.jpg>...
-> <out_dir>/<still>.boxes.json (every detection, source pixels + normalised) and <out_dir>/<still>.sp.jpg (annotated).
Settings from the model card: imgsz=1280, conf=0.10, iou=0.10."""
import json, os, sys, time
import cv2
from ultralytics import YOLO

KEY = {"Side Bar": (0, 0, 255), "Navigation Bar": (255, 0, 255), "Video": (0, 255, 0), "Image": (0, 200, 255),
       "Text": (255, 200, 0), "Heading": (255, 255, 0), "Avatar": (200, 100, 255), "Column/Browser": (128, 128, 255),
       "Window": (255, 128, 0), "List": (180, 180, 180), "Logo": (100, 255, 100)}
pt, od, imgs = sys.argv[1], sys.argv[2], sys.argv[3:]
os.makedirs(od, exist_ok=True)
m = YOLO(pt)
t0 = time.time()
for p in imgs:
    t1 = time.time()
    r = m.predict(p, imgsz=1280, conf=0.10, iou=0.10, device="cpu", verbose=False)[0]
    im = cv2.imread(p); H, W = im.shape[:2]
    dets = []
    for box, c, s in zip(r.boxes.xyxy.tolist(), r.boxes.cls.tolist(), r.boxes.conf.tolist()):
        x1, y1, x2, y2 = box; lab = m.names[int(c)]
        dets.append({"label": lab, "conf": round(s, 3), "px": [round(x1), round(y1), round(x2), round(y2)],
                     "norm": [round(x1 / W, 4), round(y1 / H, 4), round(x2 / W, 4), round(y2 / H, 4)]})
    dets.sort(key=lambda d: -d["conf"])
    for d in sorted(dets, key=lambda d: d["label"] in ("Side Bar", "Navigation Bar", "Video", "Image")):
        col = KEY.get(d["label"], (120, 120, 120)); x1, y1, x2, y2 = d["px"]
        big = d["label"] in ("Side Bar", "Navigation Bar", "Video", "Image", "Column/Browser", "Window")
        if not big and d["conf"] < 0.25: continue
        cv2.rectangle(im, (x1, y1), (x2, y2), col, 4 if big else 1)
        if big or d["label"] in ("Heading", "Avatar"):
            cv2.putText(im, f'{d["label"]} {d["conf"]:.2f}', (x1 + 4, max(18, y1 + 22)), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 4)
            cv2.putText(im, f'{d["label"]} {d["conf"]:.2f}', (x1 + 4, max(18, y1 + 22)), cv2.FONT_HERSHEY_SIMPLEX, 0.7, col, 2)
    b = os.path.splitext(os.path.basename(p))[0]
    cv2.imwrite(os.path.join(od, b + ".sp.jpg"), im, [cv2.IMWRITE_JPEG_QUALITY, 85])
    json.dump({"image": os.path.basename(p), "w": W, "h": H, "secs": round(time.time() - t1, 2), "detections": dets},
              open(os.path.join(od, b + ".boxes.json"), "w"), indent=1)
    print(b, len(dets), "dets", f"{time.time() - t1:.1f}s", sorted({d['label'] for d in dets}))
print(f"total {time.time() - t0:.1f}s for {len(imgs)} stills")
