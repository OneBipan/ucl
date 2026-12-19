#!/usr/bin/env python3
"""UCL framing trial: per clip, the source range and beat still times on the fetched section files.
usage: trial_plan.py <answer.json> <sections.json> <out.json>"""
import json, re, sys
SPAN = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)\s*$")
ans, sec = json.load(open(sys.argv[1])), json.load(open(sys.argv[2]))
out = []
for i, c in enumerate(ans["clips"]):
    w = sec["windows"][sec["clips"][i]]
    sp = [tuple(map(float, SPAN.match(b["span"]).groups())) for b in c["beats"] if SPAN.match(str(b.get("span") or ""))]
    a0, b0 = min(s for s, _ in sp), max(e for _, e in sp)
    out.append({"clip": f"c{i + 1}", "title": c.get("title"), "media": w["path"], "window_a": w["a"],
                "src_start": a0, "src_end": b0, "start": round(a0 - w["a"], 2), "end": round(b0 - w["a"], 2),
                "beats": [{"role": b.get("role"), "src": [s, e], "mid_clip": round((s + e) / 2 - a0, 2),
                           "mid_file": round((s + e) / 2 - w["a"], 2)} for b, (s, e) in zip([b for b in c["beats"] if SPAN.match(str(b.get("span") or ""))], sp)]})
json.dump(out, open(sys.argv[3], "w"), indent=1)
for o in out: print(o["clip"], o["start"], o["end"], len(o["beats"]), "beats")
with open(sys.argv[3].replace(".json", ".clips.txt"), "w") as f:
    for o in out: f.write(f'{o["clip"]} {o["media"]} {o["start"]} {o["end"]} {",".join(str(b["mid_clip"]) for b in o["beats"])}\n')
