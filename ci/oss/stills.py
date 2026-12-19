#!/usr/bin/env python3
"""UCL framing trial: one full-resolution still per beat (beat midpoint). usage: stills.py <trial_plan.json> <out_dir>"""
import json, os, subprocess, sys
plan, od = json.load(open(sys.argv[1])), sys.argv[2]
os.makedirs(od, exist_ok=True)
for c in plan:
    for i, b in enumerate(c["beats"], 1):
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f'{b["mid_file"]:.3f}', "-i", c["media"],
                        "-frames:v", "1", "-q:v", "2", os.path.join(od, f'{c["clip"]}_b{i:02d}.jpg')], check=True)
print(len(os.listdir(od)), "stills")
