"""python -m bulk.render <clip.edl.json> <out.mp4> [--threads N] [--report report.json]   (see bulk/render/__init__.py)"""
import json, sys

from . import render


def main(a):
    if len(a) < 2: print(__doc__); return 2
    th = int(a[a.index("--threads") + 1]) if "--threads" in a else None
    rp = a[a.index("--report") + 1] if "--report" in a else None
    with open(a[0], encoding="utf-8") as f: edl = json.load(f)
    rep = render(edl, a[1], threads=th)
    if rp:
        with open(rp, "w") as f: json.dump(rep, f, indent=1)
    print(json.dumps({k: rep[k] for k in ("renderer", "threads", "secs")})); return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
