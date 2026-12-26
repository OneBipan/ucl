"""Picture-aware decisions of the repo renderer, made on a PROBE of the clip's own layout (the EDL video graph without text
or effects, rendered small): (1) text auto-avoid (spec title / captions / text item `auto_avoid`), (2) still spans for
render.static_motion. numpy is needed for the measurements (runner: engine venv); without it both are skipped and say so.

Probe (one ffmpeg pass): the layout output [st] at the canvas fps, scaled to a 1/8 grid (W/8 x H/8 grey, every frame: the
same grid and metric as the engine freeze rule, 135 x 240 on 9:16) and, from the same decode, `probe_frames` frames at
1/4 size for the busy map.

Auto-avoid (place_all): every element that asks for it keeps its requested centre when that band is CLEAR, else moves to
the nearest clear band (same x, inside the safe margins). Clear = no hard blocker under it (faces always; the focus target
with avoid_focus; text placed before it) and at most busy_max of it busy in the probe frames (gradient > BUSY_GRAD on the
1/4 frame) on at most busy_max of its rows, counted only over the SCREEN part of the picture (EDL text.screens: the
window panel of facecam_screen, the whole frame of a screen recording; a camera picture under the text is no page text):
a title may sit on the creator's shirt, never on a tweet line or a chart. No clear band -> the
least covered band (faces weigh most), reported with what it still covers ("over": face_cam / face_window / focus /
page_text), which QA text_placement reads.

Still spans (static_spans): per panel (facecam_screen: cam rows 0..seam and window rows seam..H; other layouts: the whole
frame) the runs of consecutive frame pairs whose mean abs grey difference on the grid is < diff_max for >= min_static_s
(the freeze rule REVIEWs from 1.0 s, FAILs from 2.5 s). Each run becomes an EDL effect {op: static_motion, t0, t1, region}
that bulk/render/fx.static_motion draws (slow drift inside a small zoom), so the picture genuinely moves; the freeze rule
itself is unchanged."""
import os, subprocess

BUSY_GRAD = 14.0          # grey levels between neighbours (1/4 frame) that make a pixel 'busy' (text strokes, lines, edges)
HARD_FACE = ("face_cam", "face_cam_assumed", "face_window")
FACE_PAD, PAD_WEIGHT = 24, 20.0
SHRINK = (0.85, 0.72)       # title / item card scales tried when no clear band holds the full card
WEIGHT = {"face_cam": 1000.0, "face_cam_assumed": 1000.0, "face_window": 1000.0, "focus": 60.0, "text": 300.0}


def have_numpy():
    try:
        import numpy  # noqa: F401
        return True
    except Exception: return False


def probe(edl, threads, timeout=900, frames=8, grid=True):
    """-> {"fps", "grid": array (n, H/8, W/8) or None, "busy_frames": [(t, array H/4 x W/4)], "secs"} or raises."""
    import numpy as np, time
    from . import graph as GR, layouts as LY
    t0 = time.time(); cv = edl["canvas"]; W, H, fps = cv["w"], cv["h"], cv["fps"]; D = float(edl["duration"])
    I = GR.Inputs(); f = []
    V = edl["video"]; src = edl["source"]["path"]
    for k, c in enumerate(V["spans"]):
        n = GR._len(c)
        if c.get("freeze"):
            i = I.span(src, float(c["in"]), n, still=True); nf = max(1, int(round(n * fps)))
            f.append(f"[{i}:v]trim=end_frame=1,setpts=PTS-STARTPTS,loop=loop={nf - 1}:size=1:start=0,setpts=N/({fps}*TB)[v{k}]")
        else: f.append(f"[{I.span(src, float(c['in']), n)}:v]setpts=PTS-STARTPTS[v{k}]")
    lc, ps = V.get("crop"), V.get("prescale")
    f.append("".join(f"[v{k}]" for k in range(len(V["spans"]))) + f"concat=n={len(V['spans'])}:v=1:a=0"
             + (f",crop={lc[2]}:{lc[3]}:{lc[0]}:{lc[1]}" if lc else "") + (f",scale={ps[0]}:{ps[1]}:flags=lanczos" if ps else "") + "[vc]")
    f += LY.build(edl["layout"], fps, "vc", "st", W, H)
    gw, gh = max(2, W // 8), max(2, H // 8); bw, bh = max(2, W // 4), max(2, H // 4)
    n_b = max(1, int(frames)); step = max(D / n_b, 1.0 / fps)
    f.append("[st]split[pa][pb]")
    f.append(f"[pa]scale={gw}:{gh},format=gray[ga]" if grid else "[pa]nullsink")
    f.append(f"[pb]fps={1.0 / step:.6f}:start_time={step / 2:.3f},scale={bw}:{bh}:flags=area,format=gray[gb]")
    d = os.environ.get("TMPDIR") or "/tmp"
    import tempfile
    td = tempfile.mkdtemp(prefix="ucl_probe_", dir=d); pa, pb = os.path.join(td, "grid.raw"), os.path.join(td, "busy.raw")
    cmd = ["ffmpeg", "-v", "error", "-y"] + I.args + ["-filter_complex", ";".join(f), "-filter_complex_threads", str(threads), "-threads", str(threads)]
    if grid: cmd += ["-map", "[ga]", "-t", f"{D:.3f}", "-f", "rawvideo", pa]
    cmd += ["-map", "[gb]", "-t", f"{D:.3f}", "-f", "rawvideo", pb]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode: raise RuntimeError(f"probe ffmpeg rc={r.returncode}: {r.stderr[-400:]}")
    out = {"fps": fps, "grid": None, "busy_frames": [], "grid_size": [gw, gh], "busy_size": [bw, bh]}
    if grid and os.path.exists(pa):
        raw = open(pa, "rb").read(); n = len(raw) // (gw * gh)
        out["grid"] = np.frombuffer(raw[:n * gw * gh], np.uint8).reshape(n, gh, gw).astype(np.float32)
    if os.path.exists(pb):
        raw = open(pb, "rb").read(); n = len(raw) // (bw * bh)
        a = np.frombuffer(raw[:n * bw * bh], np.uint8).reshape(n, bh, bw).astype(np.float32)
        out["busy_frames"] = [(round(step / 2 + k * step, 3), a[k]) for k in range(n)]
    for p in (pa, pb):
        try: os.remove(p)
        except OSError: pass
    try: os.rmdir(td)
    except OSError: pass
    out["secs"] = round(time.time() - t0, 2)
    return out


def busy_map(g):
    """1/4-size grey frame -> boolean map of busy pixels (gradient to the right / below > BUSY_GRAD)."""
    import numpy as np
    gx = np.zeros_like(g); gy = np.zeros_like(g)
    gx[:, :-1] = np.abs(np.diff(g, axis=1)); gy[:-1, :] = np.abs(np.diff(g, axis=0))
    return np.maximum(gx, gy) > BUSY_GRAD


def _overlap(a, b):
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


ROW_BUSY = 0.04          # a row of the screen under the text box with more busy pixels than this = a text / chart row


def band_cost(box, maps, blockers, cfg, scale=4, screens=None):
    """box [x0, y0, x1, y1] output px -> (busy share, hard kinds covered, weighted cost). Busy share = the share of the
    box's rows lying over a text / chart row of the SCREEN (rects in `screens`: the page / chart panel; a camera picture
    under the text is not page text), upper quartile over the probe frames."""
    import numpy as np
    x0, y0, x1, y1 = [int(round(v / scale)) for v in box]
    shares = []; rows = max(1, y1 - y0)
    for _, m in maps:
        n = 0
        for sx0, sy0, sx1, sy1 in (screens if screens is not None else [(0, 0, m.shape[1] * scale, m.shape[0] * scale)]):
            a, b = max(y0, int(sy0 / scale)), min(y1, int(sy1 / scale)); c0, c1 = max(x0, int(sx0 / scale)), min(x1, int(sx1 / scale))
            if b <= a or c1 <= c0: continue
            sub = m[max(0, a):max(0, b), max(0, c0):max(0, c1)]
            if sub.size: n += int((sub.mean(axis=1) > ROW_BUSY).sum())
        shares.append(n / float(rows))
    busy = float(np.percentile(shares, 75)) if shares else 0.0
    kinds, cost = [], 0.0
    area = max(1.0, (box[2] - box[0]) * (box[3] - box[1]))
    for b in blockers:
        k = b["kind"]
        if k in HARD_FACE and not cfg.get("avoid_faces", True): continue
        if k == "focus" and not cfg.get("avoid_focus", True): continue
        if k not in WEIGHT: continue
        bb = b["box"]
        if k in HARD_FACE:                            # face boxes carry a 24 px pad (bulk/placement.py FACE_PAD): touching
            inner = [bb[0] + FACE_PAD, bb[1] + FACE_PAD, bb[2] - FACE_PAD, bb[3] - FACE_PAD]   # the pad costs a little, the face is hard
            if inner[2] > inner[0] and inner[3] > inner[1]:
                cost += PAD_WEIGHT * max(0.0, _overlap(box, bb) - _overlap(box, inner)) / area; bb = inner
        ov = _overlap(box, bb)
        if ov > 0: kinds.append(k); cost += WEIGHT[k] * ov / area
    if cfg.get("avoid_page_text", True) and busy > float(cfg.get("busy_max", 0.02)): kinds.append("page_text")
    cost += 200.0 * busy if cfg.get("avoid_page_text", True) else 0.0
    return busy, sorted(set(kinds)), cost


def place(req, maps, blockers, cfg, W, H, margins, screens=None):
    """req {kind, cx, cy, w, h} -> {cy, band [y0, y1], moved_px, mode (kept | moved | least_covered), over, busy}."""
    bw, bh = float(req["w"]), float(req["h"]); cx = float(req["cx"])
    x0, x1 = max(0.0, cx - bw / 2), min(float(W), cx + bw / 2)
    lo = margins.get("top", 0) + bh / 2; hi = H - margins.get("bottom", 0) - bh / 2
    if hi < lo: hi = lo
    step = max(2, int(cfg.get("step_px", 8)))
    def at(cy):
        b = [x0, cy - bh / 2, x1, cy + bh / 2]; busy, kinds, cost = band_cost(b, maps, blockers, cfg, screens=screens)
        return {"cy": int(round(cy)), "band": [int(b[1]), int(b[3])], "busy": round(busy, 3), "over": kinds, "cost": cost}
    r0 = at(min(max(float(req["cy"]), lo), hi))
    if not r0["over"]: return dict(r0, mode="kept", moved_px=int(abs(r0["cy"] - req["cy"])), why="requested band is clear")
    cands = []; y = lo
    while y <= hi + 1e-6: cands.append(at(y)); y += step
    clear = [c for c in cands if not c["over"]]
    if clear:
        best = min(clear, key=lambda c: abs(c["cy"] - req["cy"]))
        return dict(best, mode="moved", moved_px=int(abs(best["cy"] - req["cy"])),
                    why=f"requested band covered {', '.join(r0['over'])} (busy {r0['busy']}); nearest clear band")
    for sc in (SHRINK if req.get("shrink") else ()):       # a title / owner item: a smaller card in a clear band beats covering
        sub = dict(req, w=req["w"] * sc, h=req["h"] * sc, shrink=False)
        r = place(sub, maps, blockers, cfg, W, H, margins, screens)
        if r["mode"] in ("kept", "moved"):
            return dict(r, mode="shrunk", scale=sc, why=f"no clear band at full size; card x{sc} fits a clear band")
    best = min(cands + [r0], key=lambda c: (round(c["cost"], 3), abs(c["cy"] - req["cy"])))
    return dict(best, mode="least_covered", moved_px=int(abs(best["cy"] - req["cy"])),
                why=f"no clear band (faces / focus / busy everywhere): least covered band, still over {', '.join(best['over']) or 'nothing'}")


def place_all(reqs, pr, blockers, cfg, W, H, margins, screens=None):
    """Elements in order (title, captions, items); each placed one becomes a 'text' blocker for the next. -> [result]."""
    maps = [(t, busy_map(g)) for t, g in (pr or {}).get("busy_frames") or []]
    B = list(blockers or []); out = []
    for r in reqs:
        t0, t1 = float(r.get("t0", 0)), float(r.get("t1", 1e9))
        mm = [(t, m) for t, m in maps if t0 - 0.5 <= t <= t1 + 0.5] or maps
        if not r.get("auto_avoid"):
            res = {"cy": int(r["cy"]), "band": [int(r["cy"] - r["h"] / 2), int(r["cy"] + r["h"] / 2)], "mode": "fixed", "moved_px": 0, "why": "auto_avoid off"}
            busy, kinds, _ = band_cost([r["cx"] - r["w"] / 2, res["band"][0], r["cx"] + r["w"] / 2, res["band"][1]], mm, B, cfg, screens=screens)
            res.update(busy=round(busy, 3), over=kinds)
        else: res = place(r, mm, B, cfg, W, H, margins, screens)
        res.update(kind=r["kind"], ref=r.get("ref"), requested=int(r["cy"]), frames=len(mm))
        out.append(res)
        ww = r["w"] * float(res.get("scale") or 1.0)
        B.append({"box": [r["cx"] - ww / 2, res["band"][0], r["cx"] + ww / 2, res["band"][1]], "kind": "text"})
    return out


def panels(edl):
    """Panels the freeze rule looks at: [(name, y0, y1)] in output px."""
    H = edl["canvas"]["h"]; L = edl.get("layout") or {}
    seam = int(L.get("seam") or 0) if L.get("id") == "facecam_screen" else 0
    return [("cam", 0, seam), ("window", seam, H)] if seam else [("frame", 0, H)]


def still_runs(d, thr, mn, fps):
    """Per-pair diffs d (len n-1) -> [(i, j)] runs of pairs < thr lasting >= mn s (the freeze rule: run of j - i pairs
    = frames i..j, (j - i + 1) / fps s)."""
    out, i = [], 0; st = d < thr
    while i < len(st):
        if not st[i]: i += 1; continue
        j = i
        while j < len(st) and st[j]: j += 1
        if (j + 1 - i) / fps >= mn: out.append((i, j))
        i = j
    return out


def frame_diffs(G, a=None, b=None):
    """Grid frames (n, gh, gw) -> per-pair mean abs diff over rows a..b (default the whole frame, the engine freeze rule's
    'frame' panel: its manifest has no panels, so the whole 135 x 240 grid)."""
    import numpy as np
    R = G if a is None else G[:, a:b]
    return np.abs(np.diff(R, axis=0)).mean((1, 2))


def static_spans(edl, pr, cfg):
    """Probe grid -> [{panel, t0, t1, region [x, y, w, h], mean_diff, why}] runs of still frames >= min_static_s (output
    clock), outside the freezes the EDL declares. Measured per panel AND on the whole frame (cfg whole_frame, default on;
    run 51925749778 c2: the engine freeze rule measures the whole frame, where a still page + an almost still creator stay
    under the threshold while the cam panel alone moved enough to break its own runs; such a span drifts every panel)."""
    import numpy as np
    G = (pr or {}).get("grid")
    if G is None or len(G) < 3: return []
    fps = float(pr["fps"]); W, H = edl["canvas"]["w"], edl["canvas"]["h"]; gh = G.shape[1]
    thr = float(cfg.get("diff_max", 0.25)); mn = float(cfg.get("min_static_s", 1.0)); D = float(edl["duration"])
    fz = [(float(f["t0"]) - 0.1, float(f["t1"]) + 0.1) for f in edl.get("freezes") or []]
    pans = panels(edl); out = []
    def add(name, y0, y1, t0, t1, md, why):
        if t1 - t0 < mn or any(p <= t0 and t1 <= q for p, q in fz): return
        out.append({"panel": name, "t0": round(max(0.0, t0 - 0.05), 3), "t1": round(min(D, t1 + 0.05), 3),
                    "region": [0, int(y0), int(W), int(y1 - y0)], "mean_diff": round(float(md), 3), "why": why})
    for name, y0, y1 in pans:
        a, b = int(round(y0 * gh / H)), int(round(y1 * gh / H))
        if b - a < 2: continue
        d = frame_diffs(G, a, b)
        for i, j in still_runs(d, thr, mn, fps): add(name, y0, y1, i / fps, (j + 1) / fps, d[i:j].mean(), f"{name} panel still")
    if cfg.get("whole_frame", True) and len(pans) > 1:
        d = frame_diffs(G)
        for i, j in still_runs(d, thr, mn, fps):
            for name, y0, y1 in pans: add(name, y0, y1, i / fps, (j + 1) / fps, d[i:j].mean(), "whole frame still (engine freeze rule)")
    merged = []                                       # same panel, overlapping or closer than 0.3 s: one span (one drift, no restart)
    for sp in sorted(out, key=lambda x: (x["panel"], x["t0"])):
        if merged and merged[-1]["panel"] == sp["panel"] and sp["t0"] - merged[-1]["t1"] < 0.3:
            m = merged[-1]; m["t1"] = max(m["t1"], sp["t1"]); m["mean_diff"] = max(m["mean_diff"], sp["mean_diff"])
            if sp["why"] not in m["why"]: m["why"] += "; " + sp["why"]
        else: merged.append(dict(sp))
    return sorted(merged, key=lambda x: (x["t0"], x["region"][1]))


def shift_diff(G, i0, i1, y0, y1, k_out, H):
    """Expected whole-frame grid diff when the output rows y0..y1 move by k_out px (grid = 1/8 size; linear
    interpolation of a fractional row shift), median over the frames i0..i1 of the probe. Only the region's own cells
    change; the mean is over the WHOLE grid (the freeze rule's frame panel)."""
    import numpy as np
    gh = G.shape[1]; a, b = int(round(y0 * gh / H)), int(round(y1 * gh / H))
    if b - a < 3 or i1 <= i0: return 0.0
    f = k_out * gh / float(H)                          # grid rows
    n = int(np.floor(f)); fr = f - n
    vals = []
    for i in range(i0, i1 + 1, max(1, (i1 - i0) // 6 or 1)):
        R = G[i, a:b]; m = R.shape[0]; v = m - n - 1
        if v < 2: continue
        sh = (1 - fr) * R[n:n + v] + fr * R[n + 1:n + 1 + v]
        vals.append(float(np.abs(sh - R[:v]).sum()) / float(G.shape[1] * G.shape[2]))
    return float(np.median(vals)) if vals else 0.0


def calibrate_step(G, fps, span_t0, span_t1, regions, H, thr, max_step=8, margin=1.6):
    """Smallest whole-pixel drift step (output px) whose single step moves the whole frame's grid mean by >= margin x thr
    in this span (all regions step together). -> (step, expected diff) or (None, best diff) when max_step is not enough."""
    i0, i1 = int(span_t0 * fps), min(len(G) - 1, int(span_t1 * fps))
    best = 0.0
    for k in range(1, int(max_step) + 1):
        dsum = sum(shift_diff(G, i0, i1, y, y + h, k, H) for _, y, _, h in regions)
        best = dsum
        if dsum >= margin * thr: return k, round(dsum, 3)
    return None, round(best, 3)


def whole_after(edl, grid, spans, cfg):
    """The drawn clip's whole-frame still runs (the engine freeze rule: 135 x 240 grey, every frame, mean abs diff <
    diff_max, REVIEW >= 1.0 s, FAIL >= 2.5 s) -> {"runs": [{t0, t1, s, in_span}], "longest_s", "per_span": [...]}."""
    G = (grid or {}).get("grid")
    if G is None: return None
    fps = float(grid["fps"]); thr = float(cfg.get("diff_max", 0.25)); d = frame_diffs(G)
    runs = [{"t0": round(i / fps, 3), "t1": round((j + 1) / fps, 3), "s": round((j + 1 - i) / fps, 3)} for i, j in still_runs(d, thr, 1.0, fps)]
    for r in runs: r["in_span"] = any(sp["t0"] - 0.1 <= r["t0"] and r["t1"] <= sp["t1"] + 0.1 for sp in spans)
    per = []
    import numpy as np
    for sp in {(o["t0"], o["t1"]) for o in spans}:
        i0, i1 = int(sp[0] * fps), min(len(d), int(sp[1] * fps))
        if i1 - i0 < 2: continue
        dd = d[i0:i1]; best = run = 0
        for x in dd < thr:
            run = run + 1 if x else 0; best = max(best, run)
        per.append({"t0": sp[0], "t1": sp[1], "longest_still_s": round(best / fps, 3), "median_diff": round(float(np.median(dd)), 3),
                    "step_pairs_over": int((dd >= thr).sum())})
    return {"runs": runs, "longest_s": max([r["s"] for r in runs] or [0.0]), "per_span": sorted(per, key=lambda x: x["t0"])}


def static_after(edl, pr_after, spans, cfg):
    """Re-measure a probe of the drawn picture: the longest still run (s) left inside each span (evidence for the EDL)."""
    import numpy as np
    G = (pr_after or {}).get("grid")
    if G is None: return None
    fps = float(pr_after["fps"]); H = edl["canvas"]["h"]; gh = G.shape[1]; thr = float(cfg.get("diff_max", 0.25)); res = []
    for s in spans:
        a, b = int(round(s["region"][1] * gh / H)), int(round((s["region"][1] + s["region"][3]) * gh / H))
        i0, i1 = int(s["t0"] * fps), min(len(G) - 1, int(s["t1"] * fps))
        if i1 - i0 < 2: continue
        d = np.abs(np.diff(G[i0:i1 + 1, a:b], axis=0)).mean((1, 2)); best = run = 0
        for x in d < thr:
            run = run + 1 if x else 0; best = max(best, run)
        res.append({"t0": s["t0"], "t1": s["t1"], "longest_still_s": round(best / fps, 3), "median_diff": round(float(np.median(d)), 3)})
    return res
