"""Text lines cut by a panel's crop edge (2026-12-26, repo renderer + QA). Found in the local render-job simulation of the
TJR facecam_screen clip: the cam crop (446 x 332 source px at y 738) ends at source row 1070, 4 rows into the creator's
own burned-in caption ("SOME CHEEKS", rows 1066-1077): the top quarter of a yellow word showed at the bottom of the cam
panel, just above the seam. The engine path hid it under its larger title card; the repo renderer's smaller title left it
in view.

Measured on the source picture at the crop rects the EDL draws (the layout's own coordinates, [vc] = source after the
EDL crop / prescale), so the reading is not disturbed by the title / captions drawn over the panel and can see the part of
the line the crop leaves out:

  text row      a source row whose part inside the crop's columns holds >= max(STROKE_MIN, STROKE_FRAC * w) sharp
                grey steps (|dx| > STROKE_DX): glyph strokes. A camera picture reaches ~0.03 steps / px on its busiest
                rows (TJR cam: <= 13 on 446 px); a caption / page line 0.09 (40 on 446 px).
  cut line      at a crop edge with source rows on both sides: the row just inside AND one of the STRADDLE rows just
                outside are text rows (the line runs across the edge), and going inward the text rows (gaps <= 1 row)
                end within LINE_MAX px followed by >= GAP_MIN quiet rows (one line, not a textured picture).
                The line's extent (inside and outside) follows rows with >= LOOSE of that count (the middle rows of
                bold letters hold fewer steps: TJR overlay 'I BEEN DOIN' 31-35 steps on 672 px vs 34 needed).
                -> {edge, inside_px (rows of the line in view), outside_px (None: it runs off the frame), line}. An edge on the source frame
                border is never "cut" here (nothing outside it to show).

Used by bulk/render (spec render.edge_text, render.engine=repo): the cam crop is trimmed (same aspect, centred) so the
cut line leaves the panel; a line cut at the window's top / bottom edge moves the window (y only, eased, only while the
line is there) so the line is wholly in view or wholly out, whichever move is smaller and leaves no other line cut;
and by bulk/qa_output check edge_text (conditional, repo renderer EDL): REVIEW when a cut line is still at a panel edge. numpy only (no OCR: rapidocr's detector missed the 4-row word slice)."""
import os, subprocess, tempfile

STROKE_DX = 60.0          # grey step between neighbouring source px that counts as a glyph edge
STROKE_FRAC, STROKE_MIN = 0.05, 10
LINE_MAX = 80             # px: a text line's part inside the crop at most this tall (more = texture, not one line)
GAP_MIN = 2               # quiet rows that close the line going inward
STRADDLE = 3              # rows just outside the edge looked at
LOOSE = 0.5               # a found line's extent follows rows with >= half the text-row step count (bold glyph middles)


def strokes(g, x0, x1):
    """g: 2-D grey float array -> per-row count of sharp horizontal steps inside columns x0..x1."""
    import numpy as np
    x0, x1 = max(0, int(x0)), min(g.shape[1], int(x1))
    if x1 - x0 < 4: return np.zeros(g.shape[0], dtype=np.int32)
    return (np.abs(np.diff(g[:, x0:x1], axis=1)) > STROKE_DX).sum(axis=1)


def _is_text(cnt, w):
    return cnt >= max(STROKE_MIN, STROKE_FRAC * w)


def cut_lines(g, rect, edges=("top", "bottom")):
    """g grey frame (layout coords), rect (x, y, w, h) -> [{edge, inside_px, line: [y0, y1], strokes}] text lines the
    crop's top / bottom edge cuts through."""
    x, y, w, h = [int(round(float(v))) for v in rect]
    Hf = g.shape[0]; s = strokes(g, x, x + w); txt0 = lambda r: 0 <= r < Hf and _is_text(int(s[r]), w)
    loose = max(STROKE_MIN / 2.0, LOOSE * max(STROKE_MIN, STROKE_FRAC * w))
    txt = lambda r: 0 <= r < Hf and s[r] >= loose            # a line's own rows once it is found (thick glyph middles)
    out = []
    for edge in edges:
        if edge == "bottom":
            e = y + h                                    # first row outside
            if e >= Hf or e <= 0: continue
            inside = lambda k: e - 1 - k; outside = lambda k: e + k
        else:
            e = y - 1                                    # first row outside (above)
            if e < 0 or y >= Hf: continue
            inside = lambda k: y + k; outside = lambda k: e - k
        if not txt0(inside(0)) or not any(txt0(outside(k)) for k in range(STRADDLE)): continue
        k, last, quiet = 0, 0, 0
        while k < min(h, LINE_MAX + GAP_MIN + 2):
            if txt(inside(k)): last, quiet = k, 0
            else:
                quiet += 1
                if quiet >= GAP_MIN: break
            k += 1
        if quiet < GAP_MIN or last + 1 > LINE_MAX: continue          # texture running inward, not one line
        n = last + 1
        k, olast, oq = 0, 0, 0                           # the line's part outside the crop (None: it runs off the frame)
        while k < LINE_MAX + GAP_MIN + 2:
            r = outside(k)
            if not (0 <= r < Hf): olast = None; break
            if txt(r): olast, oq = k, 0
            else:
                oq += 1
                if oq >= GAP_MIN: break
            k += 1
        o = None if (olast is None or oq < GAP_MIN) else olast + 1
        line = [inside(last), inside(0)] if edge == "bottom" else [inside(0), inside(last)]
        out.append({"edge": edge, "inside_px": n, "outside_px": o, "line": [min(line), max(line)], "strokes": int(max(s[min(line):max(line) + 1]))})
    return out


def rect_at(L, panel, t, fit_ok=False):
    """facecam_screen layout L, panel 'cam' | 'window', output time t -> source rect (x, y, w, h) drawn then, or None.
    A fit-inside window (shown whole, padded) has no panel edge at its crop top / bottom; fit_ok=True still returns its
    crop (its left / right crop edges cut the page like any other: run 51925749778 c5 banner)."""
    if panel == "cam":
        cam = L.get("cam") or {}
        if not cam.get("w") or not cam.get("h"): return None
        ck = cam.get("keys") or [(0, cam.get("x", 0), cam.get("y", 0))]
        k = [kk for kk in ck if float(kk[0]) <= t + 1e-6] or ck[:1]
        return (int(k[-1][1]), int(k[-1][2]), int(cam["w"]), int(cam["h"]))
    def lin(keys):
        keys = sorted((float(a), float(b), float(c)) for a, b, c in keys)
        if t <= keys[0][0]: return keys[0][1], keys[0][2]
        for (t0, x0, y0), (t1, x1, y1) in zip(keys, keys[1:]):
            if t0 <= t < t1:
                f = (t - t0) / max(1e-3, t1 - t0); return x0 + (x1 - x0) * f, y0 + (y1 - y0) * f
        return keys[-1][1], keys[-1][2]
    segs = L.get("segments") or []
    if segs:
        sg = next((s for s in segs if float(s["t0"]) <= t < float(s["t1"])), segs[-1])
        if sg.get("fit") and not fit_ok: return None                     # shown whole inside the panel: its edges are not panel edges
        k = sg.get("keys") or [(sg["t0"], 0, 0)]; x, y = lin(k)
        return (int(x), int(y), int(sg["w"]) // 2 * 2, int(sg["h"]) // 2 * 2)
    win = L.get("window") or {}
    if win.get("pad") or (win.get("fit") and not fit_ok): return None
    x, y = lin(L["keys"]) if L.get("keys") else (win.get("x", 0), win.get("y", 0))
    return (int(x), int(y), int(win["w"]), int(win["h"]))


def window_scale(L, t):
    """Output px per source px of the window at output time t (fit: its fit scale)."""
    segs = L.get("segments") or []
    if segs:
        sg = next((s for s in segs if float(s["t0"]) <= t < float(s["t1"])), segs[-1])
        if sg.get("fit"): return float(sg["fit"].get("s") or 1.0)
        return 1080.0 / max(1.0, float(sg["w"]))
    win = L.get("window") or {}
    if win.get("fit"): return float(win["fit"].get("s") or 1.0)
    return float(win.get("dw") or 1080) / max(1.0, float(win.get("w") or 1080))


SIDE_MIN_OUT_H = 24       # output px: a line this tall on screen (big overlay / headline text) counts; UI text (toolbars, axis labels) does not
SIDE_MIN_IN_OUT = 8       # output px of the line inside the crop at least (a 1-px nick is no cut word)


def side_cuts(g, rect, scale=1.0, edges=("left", "right")):
    """Text lines the crop's LEFT / RIGHT edge cuts (2026-12-26, run 51925749778 c2 / c3: the creator's red 'NOT FINANCIAL
    ADVICE' banner cut at both window sides). A line = a run of text rows (as cut_lines: glyph-step rows, <= LINE_MAX
    tall, quiet rows above and below, wholly inside the crop's rows), at least SIDE_MIN_OUT_H output px tall at the
    window's scale. Its x-extent = its ink columns (sharp steps in its rows) joined across gaps <= max(16, 1.2 x its height)
    (word spaces), followed outside the crop. Cut = the extent runs across the edge with >= SIDE_MIN_IN_OUT output px of it
    inside. -> [{edge, line [y0, y1], extent [x0, x1] (None at a side where it runs off the frame), inside_px, outside_px}]."""
    import numpy as np
    x, y, w, h = [int(round(float(v))) for v in rect]
    Hf, Wf = g.shape
    y0c, y1c = max(0, y), min(Hf, y + h)
    if y1c - y0c < 8 or w < 8: return []
    s = strokes(g, max(0, x), min(Wf, x + w)); w_in = min(Wf, x + w) - max(0, x)
    is_t = lambda r: _is_text(int(s[r]), w_in)
    loose = max(STROKE_MIN / 2.0, LOOSE * max(STROKE_MIN, STROKE_FRAC * w_in))
    rows = [r for r in range(y0c, y1c) if is_t(r)]
    lines, cur = [], None
    for r in rows:
        if cur and r - cur[1] <= 2: cur[1] = r
        else:
            if cur: lines.append(cur)
            cur = [r, r]
    if cur: lines.append(cur)
    out = []; seen = set()
    dx = np.abs(np.diff(g, axis=1)) > STROKE_DX
    for a, b in lines:
        while a - 1 >= y0c and s[a - 1] >= loose: a -= 1              # the line's own rows (glyph middles)
        while b + 1 < y1c and s[b + 1] >= loose: b += 1
        if (a, b) in seen: continue                                    # two text-row groups of one line: one line
        seen.add((a, b))
        hh = b - a + 1
        if hh > LINE_MAX or hh * scale < SIDE_MIN_OUT_H: continue
        if a - GAP_MIN < y0c or b + GAP_MIN >= y1c: continue            # touching the crop top / bottom: cut_lines' business
        if any(s[r] >= loose for r in range(a - GAP_MIN, a)) or any(s[r] >= loose for r in range(b + 1, b + 1 + GAP_MIN)): continue
        ink = dx[a:b + 1].any(axis=0)
        gap = max(16, int(1.2 * hh))
        segs = []
        for p, q in _ink_runs(ink):
            if segs and p - segs[-1][1] <= gap: segs[-1][1] = q
            else: segs.append([p, q])
        for p, q in segs:
            lo, hi = p, q + 1                                          # ink columns [lo, hi) (diff index ~ column)
            for edge in edges:
                e = x if edge == "left" else x + w
                if not (lo < e - 1 and hi > e + 1): continue
                inside = (min(hi, x + w) - e) if edge == "left" else (e - max(lo, x))
                if inside * scale < SIDE_MIN_IN_OUT: continue
                outside = (e - lo) if edge == "left" else (hi - e)
                ext = [None if lo <= gap else int(lo), None if hi >= Wf - 1 - gap else int(hi)]   # within a word gap of the frame edge: may go on
                out.append({"edge": edge, "line": [int(a), int(b)], "extent": ext, "inside_px": int(inside), "outside_px": int(outside),
                            "strokes": int(max(s[a:b + 1]))})
    return out


def _ink_runs(mask):
    out, i, n = [], 0, len(mask)
    while i < n:
        if mask[i]:
            j = i
            while j < n and mask[j]: j += 1
            out.append((i, j - 1)); i = j
        else: i += 1
    return out


def source_frames(edl, times, timeout=600):
    """The layout's input picture ([vc]: source spans concatenated on the output clock, EDL crop / prescale applied) at
    each output time -> [(t, grey float array)]. One ffmpeg call per time (input seek), no text drawn."""
    import numpy as np
    V = edl["video"]; src = edl["source"]["path"]; lc, ps = V.get("crop"), V.get("prescale")
    out = []
    for t in times:
        sp = next((c for c in V["spans"] if float(c["at"]) <= t < float(c["at"]) + float(c["out"]) - float(c["in"])), V["spans"][-1])
        st = float(sp["in"]) if sp.get("freeze") else float(sp["in"]) + max(0.0, t - float(sp["at"]))
        vf = (f"crop={lc[2]}:{lc[3]}:{lc[0]}:{lc[1]}," if lc else "") + (f"scale={ps[0]}:{ps[1]}:flags=lanczos," if ps else "") + "format=gray"
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{st:.3f}", "-i", src, "-frames:v", "1", "-vf", vf, "-f", "rawvideo", "-"],
                           capture_output=True, timeout=timeout)
        sw = int(ps[0]) if ps else int(lc[2]) if lc else int(edl["source"]["w"])
        sh = int(ps[1]) if ps else int(lc[3]) if lc else int(edl["source"]["h"])
        if r.returncode or len(r.stdout) < sw * sh: continue
        out.append((round(t, 3), np.frombuffer(r.stdout[:sw * sh], np.uint8).reshape(sh, sw).astype(np.float32)))
    return out


def stream_frames(edl, fps=4.0, timeout=900):
    """One decode of the layout's input picture ([vc], as bulk/render/graph builds it: spans on the output clock, EDL crop /
    prescale) at `fps`, grey, full size -> [(t, array)] (sample k at t = (k + 0.5) / fps)."""
    import numpy as np
    from .render import graph as GR
    V = edl["video"]; src = edl["source"]["path"]; D = float(edl["duration"]); cfps = edl["canvas"]["fps"]
    I = GR.Inputs(); f = []
    for k, c in enumerate(V["spans"]):
        n = GR._len(c)
        if c.get("freeze"):
            i = I.span(src, float(c["in"]), n, still=True); nf = max(1, int(round(n * cfps)))
            f.append(f"[{i}:v]trim=end_frame=1,setpts=PTS-STARTPTS,loop=loop={nf - 1}:size=1:start=0,setpts=N/({cfps}*TB)[v{k}]")
        else: f.append(f"[{I.span(src, float(c['in']), n)}:v]setpts=PTS-STARTPTS[v{k}]")
    lc, ps = V.get("crop"), V.get("prescale")
    f.append("".join(f"[v{k}]" for k in range(len(V["spans"]))) + f"concat=n={len(V['spans'])}:v=1:a=0"
             + (f",crop={lc[2]}:{lc[3]}:{lc[0]}:{lc[1]}" if lc else "") + (f",scale={ps[0]}:{ps[1]}:flags=lanczos" if ps else "")
             + f",fps={float(fps):.6f}:start_time={0.5 / float(fps):.4f},format=gray[g]")
    sw = int(ps[0]) if ps else int(lc[2]) if lc else int(edl["source"]["w"])
    sh = int(ps[1]) if ps else int(lc[3]) if lc else int(edl["source"]["h"])
    td = tempfile.mkdtemp(prefix="ucl_edge_", dir=os.environ.get("TMPDIR") or "/tmp"); pa = os.path.join(td, "g.raw")
    try:
        r = subprocess.run(["ffmpeg", "-v", "error", "-y"] + I.args + ["-filter_complex", ";".join(f), "-map", "[g]", "-t", f"{D:.3f}",
                            "-f", "rawvideo", pa], capture_output=True, text=True, timeout=timeout)
        if r.returncode: raise RuntimeError(f"edge_text decode rc={r.returncode}: {r.stderr[-300:]}")
        with open(pa, "rb") as fh: raw = fh.read()
        n = len(raw) // (sw * sh)
        return [(round((k + 0.5) / float(fps), 3), np.frombuffer(raw[k * sw * sh:(k + 1) * sw * sh], np.uint8).reshape(sh, sw).astype(np.float32))
                for k in range(n)]
    finally:
        try: os.remove(pa)
        except OSError: pass
        try: os.rmdir(td)
        except OSError: pass


def sample_times(D, n, phase=0.5):
    n = max(1, int(n)); return [round(D * (i + phase) / n, 3) for i in range(n)]


def moving(L, panel, t, eps=0.06):
    """True while the panel's crop is moving vertically (a scroll / an eased move): an edge sweeping across a line is motion,
    not a held cut."""
    a, b = rect_at(L, panel, max(0.0, t - eps)), rect_at(L, panel, t + eps)
    return bool(a and b and abs(a[1] - b[1]) >= 1)


def moving_x(L, t, eps=0.06):
    a, b = rect_at(L, "window", max(0.0, t - eps), True), rect_at(L, "window", t + eps, True)
    return bool(a and b and (abs(a[0] - b[0]) >= 1 or a[2] != b[2]))


def scan(edl, times=None, panels=("cam", "window"), frames=None, held_only=True, sides=True):
    """facecam_screen EDL -> [{t, panel, rect, edge, inside_px, outside_px, line, strokes}] for every cut line at the
    sampled times (held_only: not while that crop is moving). sides: the window's left / right edges too (side_cuts;
    the cam panel is a camera picture: top / bottom only)."""
    L = edl.get("layout") or {}
    if L.get("id") != "facecam_screen": return []
    F = frames if frames is not None else source_frames(edl, times)
    found = []
    for t, g in F:
        for p in panels:
            r = rect_at(L, p, t)
            if r is not None and not (held_only and moving(L, p, t)):
                for c in cut_lines(g, r): found.append(dict(c, t=t, panel=p, rect=list(r)))
            if sides and p == "window":
                r2 = rect_at(L, p, t, fit_ok=True)
                if r2 is None or (held_only and moving_x(L, t)): continue
                for c in side_cuts(g, r2, window_scale(L, t)): found.append(dict(c, t=t, panel=p, rect=list(r2)))
    return found


def trim_cam(L, found, max_frac=0.2):
    """Cam cuts -> the cam crop trimmed (same aspect, centred sideways; one size for every beat, as the layout draws it) so
    no cut line stays inside. Mutates L['cam']; -> report {applied, top, bottom, from, to, zoom, why}."""
    cam = L["cam"]; w, h = int(cam["w"]), int(cam["h"])
    cuts = [f for f in found if f["panel"] == "cam"]
    if not cuts: return {"applied": False, "why": "no text line cut at a cam crop edge"}
    top = max([f["inside_px"] + GAP_MIN for f in cuts if f["edge"] == "top"] or [0])
    bot = max([f["inside_px"] + GAP_MIN for f in cuts if f["edge"] == "bottom"] or [0])
    top, bot = -(-top // 2) * 2, -(-bot // 2) * 2
    nh = h - top - bot
    if nh < h * (1 - max_frac):
        return {"applied": False, "top": top, "bottom": bot, "why": f"trim {top + bot} px > {max_frac:.0%} of the cam crop height {h}: left as is (QA edge_text reports it)"}
    nw = max(2, int(round(w * nh / float(h))) // 2 * 2); dx = (w - nw) // 2 // 2 * 2
    ck = cam.get("keys") or [(0, cam.get("x", 0), cam.get("y", 0))]
    cam["keys"] = [[k[0], int(k[1]) + dx, int(k[2]) + top] for k in ck]
    if "x" in cam: cam["x"] = int(cam["x"]) + dx
    if "y" in cam: cam["y"] = int(cam["y"]) + top
    cam["w"], cam["h"] = nw, nh
    rep = {"applied": True, "top": top, "bottom": bot, "from": [w, h], "to": [nw, nh], "zoom": round(h / float(nh), 4),
           "frames": len({f["t"] for f in cuts}),
           "why": f"text line cut at the cam crop edge ({', '.join(sorted({f['edge'] for f in cuts}))}) on {len({f['t'] for f in cuts})} sampled frame(s): crop trimmed past it, same aspect"}
    cam["edge_trim"] = rep
    return rep


MIN_HOLD_N = 2            # samples a window cut must be seen on (consecutive) before the window is moved for it
RAMP_S = 0.25            # s: the window eases to / from its shifted position outside the time the cut line is there


def _lin(keys, t):
    keys = sorted((float(a), float(b), float(c)) for a, b, c in keys)
    if t <= keys[0][0]: return keys[0][1], keys[0][2]
    for (t0, x0, y0), (t1, x1, y1) in zip(keys, keys[1:]):
        if t0 <= t < t1:
            f = (t - t0) / max(1e-3, t1 - t0); return x0 + (x1 - x0) * f, y0 + (y1 - y0) * f
    return keys[-1][1], keys[-1][2]


def _shift_keys(keys, t_lo, t_hi, a, b, dy, D, y_max):
    """keys [(t, x, y)] (linear on the clip clock) + dy for t in [a, b], eased in over [a - RAMP_S, a] and out over
    [b, b + RAMP_S]; only times in [t_lo, t_hi] (the keys' own segment). -> new keys (y clamped to 0..y_max, even)."""
    def sh(t):
        if a - RAMP_S <= t < a: return dy * (t - (a - RAMP_S)) / RAMP_S if a > 1e-6 else dy
        if a <= t <= b: return dy
        if b < t <= b + RAMP_S: return dy * (1 - (t - b) / RAMP_S) if b < D - 1e-6 else dy
        return 0.0
    ts = sorted({float(k[0]) for k in keys} | {t for t in (a - RAMP_S, a, b, b + RAMP_S) if t_lo <= t <= t_hi} | {t_lo})
    out = []
    for t in ts:
        x, y = _lin(keys, t)
        out.append([round(t, 3), int(round(x)), int(max(0, min(y_max, round(y + sh(t))))) // 2 * 2])
    return out


def _window_keys(L):
    """[(holder, key name, t_lo, t_hi)] of every key list that positions the window (segments or the layout's keys)."""
    segs = L.get("segments") or []
    if segs: return [(sg, "keys", float(sg["t0"]), float(sg["t1"])) for sg in segs if not sg.get("fit")]
    win = L.get("window") or {}
    if win.get("fit") or win.get("pad"): return []
    if not L.get("keys"): L["keys"] = [[0.0, int(win.get("x", 0)), int(win.get("y", 0))]]
    return [(L, "keys", 0.0, 1e9)]


def window_shift(L, found, frames, fps, D, src_h, max_frac=0.08):
    """Window cuts -> the window moved (y only) so each cut line is wholly in view (include) or wholly out (exclude), the
    smaller move first, while the line is there (consecutive samples joined, eased in / out over RAMP_S outside that
    time). A move is kept only when, re-measured on every sample of its time, no line is cut at either window edge and no line
    is newly cut at its left / right edge (side_cuts that were there before the move are window_frame's / QA's business).
    Mutates the window keys; -> [report per group]."""
    import copy
    dt = 1.0 / float(fps); reps = []; side0 = None
    for edge in ("top", "bottom"):
        cs = sorted((f for f in found if f["panel"] == "window" and f["edge"] == edge), key=lambda f: f["t"])
        groups, grp = [], []
        for f in cs:
            if grp and f["t"] - grp[-1]["t"] > 1.6 * dt: groups.append(grp); grp = []
            grp.append(f)
        if grp: groups.append(grp)
        gmap = dict(frames)
        for g in groups:
            a, b = max(0.0, g[0]["t"] - dt / 2), min(D, g[-1]["t"] + dt / 2)
            still = [f for f in scan({"layout": L}, frames=[(f["t"], gmap[f["t"]]) for f in g if f["t"] in gmap], panels=("window",), sides=False) if f["edge"] == edge]
            if not still:                                # an earlier move already took this line out of the edge
                reps.append({"edge": edge, "t0": round(a, 3), "t1": round(b, 3), "samples": len(g), "applied": False, "why": "cleared by an earlier move"}); continue
            h = int(g[0]["rect"][3]); lim = max_frac * h
            inc = None if any(f["outside_px"] is None for f in g) else max(f["outside_px"] for f in g) + GAP_MIN
            exc = max(f["inside_px"] for f in g) + GAP_MIN
            sgn_inc = -1 if edge == "top" else 1                 # include: move toward the line
            cands = sorted([(v, sgn_inc * v, "include") for v in ([inc] if inc else [])] + [(exc, -sgn_inc * exc, "exclude")])
            row = {"edge": edge, "t0": round(a, 3), "t1": round(b, 3), "samples": len(g), "inside_px": max(f["inside_px"] for f in g),
                   "outside_px": inc - GAP_MIN if inc else None, "applied": False}
            if len(g) < MIN_HOLD_N:                      # a cut seen on one sample: a move would be a sweep longer than the cut
                row["why"] = f"seen on {len(g)} sample (< {MIN_HOLD_N}): not moved (a move would last longer than the cut)"
                reps.append(row); continue
            for v, dy, how in cands:
                if v > lim: row.setdefault("rejected", []).append(f"{how} {dy:+d} px > {max_frac:.0%} of the window height"); continue
                dy = int(-(-dy // 2) * 2) if dy > 0 else -int(-(-(-dy) // 2) * 2)
                saved = [(hd, kn, copy.deepcopy(hd.get(kn))) for hd, kn, _, _ in _window_keys(L)]
                if side0 is None:                        # side cuts before any move (window_frame's business, not this pass's)
                    side0 = {(f["t"], f["edge"]) for f in scan({"layout": L}, frames=frames, panels=("window",)) if f["edge"] in ("left", "right")}
                a1, b1 = a, b
                for _ in range(6):                       # a line still cut while easing in / out: hold the move longer
                    for (hd, kn, _o), (_h, _k, lo, hi) in zip(saved, _window_keys(L)):
                        if not _o: continue
                        hh = int(hd.get("h") or (L.get("window") or {}).get("h") or h)
                        hd[kn] = _shift_keys(_o, lo, min(hi, D), a1, b1, dy, D, max(0, src_h - hh))
                    win_fr = [(t, gr) for t, gr in frames if a1 - RAMP_S - dt <= t <= b1 + RAMP_S + dt]
                    # a move must not bring a line into view that the window's left / right edge cuts (sim 2026-12-26: an
                    # 'include' move took a wide overlay line wholly in at the top and left it cut at the right side)
                    left = [f for f in scan({"layout": L}, frames=win_fr, panels=("window",))
                            if f["edge"] in ("top", "bottom") or (f["t"], f["edge"]) not in side0]
                    late = [f["t"] for f in left if f["t"] > b1]; early = [f["t"] for f in left if f["t"] < a1]
                    if not left or len(late) + len(early) < len(left): break
                    if late: b1 = min(D, max(late) + dt / 2)
                    if early: a1 = max(0.0, min(early) - dt / 2)
                if not left:
                    row.update(applied=True, how=how, dy=dy, t0=round(a1, 3), t1=round(b1, 3),
                               why=f"text line cut at the window {edge} edge: window moved {dy:+d} source px ({how}: line wholly {'in' if how == 'include' else 'out of'} view)")
                    break
                for hd, kn, old in saved: hd[kn] = old
                row.setdefault("rejected", []).append(f"{how} {dy:+d} px: {len(left)} cut line(s) left at the window edges")
            if not row["applied"]: row["why"] = "no window move clears it (QA edge_text reports it): " + "; ".join(row.get("rejected") or [])
            reps.append(row)
    return reps


def apply(edl, cfg, timeout=900, frames=None):
    """bulk/render, spec render.edge_text (render.engine=repo, facecam_screen): cam crop trimmed past a cut line, window
    window moved so a cut line is wholly in or out of view. Mutates the EDL (layout.cam, window keys, layout.edge_moves) -> report."""
    L = edl.get("layout") or {}
    if L.get("id") != "facecam_screen": return {"skipped": f"layout {L.get('id')}: only facecam_screen panels are checked"}
    import time
    t0 = time.time(); fps = float(cfg.get("fps", 4))
    F = frames if frames is not None else stream_frames(edl, fps, timeout)
    found = scan(edl, frames=F, sides=False)                  # left / right cuts: bulk/winframe.py (run before this pass)
    rep = {"frames": len(F), "fps": fps, "found": {"cam": sum(f["panel"] == "cam" for f in found), "window": sum(f["panel"] == "window" for f in found)}}
    rep["cam"] = trim_cam(L, found, float(cfg.get("max_trim_frac", 0.2)))
    if rep["cam"].get("applied"):
        left = [f for f in scan(edl, frames=F, panels=("cam",), sides=False)]
        rep["cam"]["left_after"] = len(left)
    if cfg.get("window_move", True) and F:
        rep["window"] = window_shift(L, found, F, fps, float(edl["duration"]), int(F[0][1].shape[0]), float(cfg.get("max_move_frac", 0.08)))
        if rep["window"]: L["edge_moves"] = rep["window"]
    rep["secs"] = round(time.time() - t0, 2)
    return rep
