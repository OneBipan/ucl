#!/usr/bin/env python3
"""Framing router on a bench run's outputs (runner: framing-trial.yml; needs Pillow for the stills, engine venv has it).
usage: python -m framing.run <trial_plan.json> <stills_dir> <screenparser_dir> <reelsaw_dir> <words.json> <out_dir>
Shots = clip split at reelsaw's scene cuts; samples = beat stills (ScreenParser regions + reelsaw live face nearest the beat).
Writes <out_dir>/<clip>.framing.json (per shot FramingResult), <out_dir>/handoff/<shot>.json for low confidence,
<out_dir>/<clip>_bNN.phone.jpg (1080x1920: cam panel top, native-scale window below, at the beat's path position)."""
import json, os, sys
from .interface import Box, Sample, Shot, OUT_W, OUT_H
from .registry import route


def window_at(path, t):
    if not path: return None
    if t <= path[0].t: return path[0].x, path[0].y
    for a, b in zip(path, path[1:]):
        if a.t <= t <= b.t:
            u = (t - a.t) / max(b.t - a.t, 1e-6); u = u * u * (3 - 2 * u)
            return round(a.x + (b.x - a.x) * u), round(a.y + (b.y - a.y) * u)
    return path[-1].x, path[-1].y


def main(plan_p, sd, spd, rsd, words_p, od):
    from PIL import Image
    os.makedirs(os.path.join(od, "handoff"), exist_ok=True)
    words_all = json.load(open(words_p)) if os.path.exists(words_p) else []
    summary = []
    for c in json.load(open(plan_p)):
        dp = os.path.join(rsd, c["clip"], "decision.json"); dec = json.load(open(dp)) if os.path.exists(dp) else {}
        W, H = dec.get("srcW", 1920), dec.get("srcH", 1080); dur = c["end"] - c["start"]
        edges = [0.0] + [x for x in dec.get("sceneCuts", []) if 0 < x < dur] + [dur]
        words = [{"w": w["w"], "s": w["s"] - c["src_start"], "e": w["e"] - c["src_start"]} for w in words_all
                 if c["src_start"] - 3 <= w["s"] <= c["src_end"] + 3]
        stills = {}
        for i, b in enumerate(c["beats"], 1):
            name = f'{c["clip"]}_b{i:02d}'
            regs = [Box(*d["px"], label=d["label"], conf=d["conf"]) for d in json.load(open(os.path.join(spd, name + ".boxes.json")))["detections"]]
            fbs = [f for f in dec.get("faceBoxes", []) if f["box"]]
            fb = min(fbs, key=lambda f: abs(f["t"] - b["mid_clip"]), default=None)
            faces = [Box(fb["box"]["x1"] * W, fb["box"]["y1"] * H, fb["box"]["x2"] * W, fb["box"]["y2"] * H, "face")] if fb and abs(fb["t"] - b["mid_clip"]) < 1.0 else []
            stills[name] = Sample(b["mid_clip"], regs, faces)
        out = []
        for k, (a, e) in enumerate(zip(edges, edges[1:])):
            smp = sorted([s for s in stills.values() if a <= s.t < e or (e == dur and s.t == e)], key=lambda s: s.t)
            if not smp: continue
            segs = [sg["decision"]["layout"] for sg in dec.get("segments", []) if sg["start"] <= (a + e) / 2 < sg["end"]]
            shot = Shot(f'{c["clip"]}_s{k + 1}', a, e, W, H, smp, [w for w in words if a - 3 <= w["s"] <= e + 3],
                        {"reelsaw_layout": segs[0]} if segs else {})
            res = route(shot); out.append(res.to_json())
            if res.handoff: json.dump(res.handoff, open(os.path.join(od, "handoff", shot.shot_id + ".json"), "w"), indent=1, default=str)
            for name, s in stills.items():
                if s not in smp: continue
                im = Image.open(os.path.join(sd, name + ".jpg")).convert("RGB")
                f = Image.new("RGB", (OUT_W, OUT_H), (16, 16, 16))
                if res.cam is not None and res.window:
                    cb = res.cam; f.paste(im.crop((int(cb.x1), int(cb.y1), int(cb.x2), int(cb.y2))).resize((OUT_W, res.cam_h), Image.LANCZOS), (0, 0))
                    x, y = window_at(res.path, s.t); ww, wh = res.window["w"], res.window["h"]
                    f.paste(im.crop((x, y, x + ww, y + wh)), ((OUT_W - ww) // 2, res.cam_h + (OUT_H - res.cam_h - wh) // 2))
                f.save(os.path.join(od, name + ".phone.jpg"), quality=88)
            summary.append(f'{shot.shot_id} {res.footage_type} {res.layout} conf={res.confidence} fallback={res.fallback} handoff={bool(res.handoff)}')
        json.dump(out, open(os.path.join(od, c["clip"] + ".framing.json"), "w"), indent=1, default=str)
    open(os.path.join(od, "summary.txt"), "w").write("\n".join(summary) + "\n"); print("\n".join(summary))


if __name__ == "__main__":
    main(*sys.argv[1:7])
