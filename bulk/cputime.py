#!/usr/bin/env python3
"""CPU use per workflow step (stdlib, standalone: python3 bulk/cputime.py ...). Numbers only, never text or urls.

In a bulk.yml step (one bash process): `times > F` in that shell writes the shell's and its waited-for children's user /
sys CPU (python, ffmpeg, ASR started by the step, at any depth, are waited for and counted); then
  python3 bulk/cputime.py add <cpu.txt> <step> <t0 epoch s> <F>
appends `<step> wall=<s> user=<s> sys=<s> cpu_pct=<(user+sys)/wall*100>` (400 % = all 4 runner cores busy for the step).
  python3 bulk/cputime.py json <cpu.txt> [<cpu.txt> ...] [--prefix-dirs]   -> {"steps": {step: {wall, user, sys, cpu_pct}}, "total": {...}}
Only lines that match the strict numeric format are read back, so a public copy can never carry anything else."""
import json, os, re, sys, time

LINE = re.compile(r"^([a-z0-9_]{1,40}) wall=(\d+(?:\.\d+)?) user=(\d+(?:\.\d+)?) sys=(\d+(?:\.\d+)?) cpu_pct=(\d+(?:\.\d+)?)$")
TIMES = re.compile(r"(\d+)m(\d+(?:\.\d+)?)s")


def parse_times(txt):
    """bash `times` output (shell user sys / children user sys) -> (user, sys) totals in seconds."""
    v = [int(m) * 60 + float(s) for m, s in TIMES.findall(txt or "")]
    if len(v) < 4: v += [0.0] * (4 - len(v))
    return round(v[0] + v[2], 2), round(v[1] + v[3], 2)


def row(step, t0, times_txt, now=None):
    if not re.fullmatch(r"[a-z0-9_]{1,40}", step): raise ValueError("bad step name")
    wall = max(0.0, (now if now is not None else time.time()) - float(t0)); u, s = parse_times(times_txt)
    pct = (u + s) / wall * 100 if wall > 0 else 0.0
    return f"{step} wall={wall:.1f} user={u:.1f} sys={s:.1f} cpu_pct={pct:.0f}"


def read(path):
    out = {}
    if not os.path.exists(path): return out
    with open(path) as f:
        for ln in f:
            m = LINE.match(ln.strip())
            if m: out[m.group(1)] = {"wall": float(m.group(2)), "user": float(m.group(3)), "sys": float(m.group(4)), "cpu_pct": float(m.group(5))}
    return out


def summary(paths, prefix_dirs=False):
    steps = {}
    for p in paths:
        pre = (re.sub(r"[^a-z0-9_]", "_", os.path.basename(os.path.dirname(os.path.abspath(p))).lower())[:20] + ".") if prefix_dirs else ""
        for k, v in read(p).items(): steps[pre + k] = v
    w = sum(v["wall"] for v in steps.values()); c = sum(v["user"] + v["sys"] for v in steps.values())
    return {"steps": steps, "total": {"wall": round(w, 1), "cpu": round(c, 1), "cpu_pct": round(c / w * 100) if w else 0}}


def main(a):
    if a[:1] == ["add"] and len(a) >= 5:
        try:
            with open(a[4]) as f: txt = f.read()
        except OSError: txt = ""
        r = row(a[2], a[3], txt)
        with open(a[1], "a") as f: f.write(r + "\n")
        print("cpu " + r); return 0
    if a[:1] == ["json"] and len(a) >= 2:
        print(json.dumps(summary([x for x in a[1:] if not x.startswith("--")], "--prefix-dirs" in a))); return 0
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
