"""Window framing on the real picture (repo renderer, spec render.window_frame; 2026-12-26 after run 51925749778):
the router chooses the window crop from ScreenParser boxes on a few stills; this pass re-reads the source picture at the
crops the EDL will draw (4 fps, the same decode as render.edge_text) with the SAME page-column measurement QA
content_centered makes on the rendered panel (bulk/pagecols.centre_frame, crosshair-aware), and moves / widens each
window segment so that

  - the page content is centred with equal margins (c3: chart column 94 / 15 px; c4: tweet 10 / 35 px),
  - a neighbour (sidebar, watchlist, divider line, the cam) never shows at a side: excluded, or replaced by the page
    colour (side_fill) when the crop is wider than the content (c5: watchlist cut at the right edge), and
  - a big text line cut by the window's LEFT / RIGHT edge (bulk/edgetext.side_cuts; c2 / c3: the creator's red banner)
    is wholly in view: the crop shifts sideways, or widens to hold it (zoom out; shown whole over the page colour when
    the wider crop would need more rows than the source has), never below min_scale.

A change is kept only when, re-measured on every sample of its segment the way QA reads the panel, it leaves fewer
issues (off-centre, touching an edge, divider / foreign at a side, side-cut text) and none new; otherwise the segment
stays as the router made it (QA then reports it: no silent pass). Content wider than min_scale allows (a whole-screen
chart running off both edges) is left as is. Mutates the EDL layout (segments; a single window becomes one segment);
-> report with numbers only (no picture content)."""
import subprocess

DEF = {"enabled": True, "min_scale": 0.8, "margin_pct": 0.03, "min_margin_out_px": 12, "max_spread_px": 24}
QA_TOL_PX, QA_TOL_FRAC, QA_TOUCH, QA_ZONE = 12, 0.02, 3, 0.12         # bulk/qa_output content_centered


def _PC():
    from . import pagecols as PC
    return PC


def _ET():
    from . import edgetext as ET
    return ET


def even(v): return int(round(v)) // 2 * 2


def _lin(keys, t):
    from .edgetext import _lin as L
    return L(keys, t)


def holders(L, D):
    """-> [segment dicts] (the layout's own segments; a single window as one synthetic segment, not yet written back)."""
    segs = L.get("segments") or []
    if segs: return segs, False
    win = L.get("window") or {}
    if not win.get("w") or win.get("pad"): return [], False
    keys = [list(k) for k in (L.get("keys") or [[0.0, int(win.get("x", 0)), int(win.get("y", 0))]])]
    return [{"t0": 0.0, "t1": float(D), "w": int(win["w"]), "h": int(win["h"]), "s": float(win.get("s") or 1080.0 / int(win["w"])),
             "fit": win.get("fit"), "side_fill": win.get("side_fill"), "keys": keys, "kind": "Window"}], True


def _scale(sg, pw):
    return float(sg["fit"]["s"]) if sg.get("fit") else pw / float(sg["w"])


def _qa_view(g, sg, t, pw, ph, src_w):
    """What QA content_centered measures in the panel for segment sg at time t, in SOURCE px of the crop columns:
    -> (grey band rows x crop-width with side_fill pads as the page colour, scale) or None."""
    import numpy as np
    x, y = _lin(sg["keys"], t); x, y = int(round(x)), int(round(y)); w, h = int(sg["w"]), int(sg["h"])
    Hf, Wf = g.shape
    rows = g[max(0, y):min(Hf, y + h)]
    band = np.full((rows.shape[0], w), np.nan, np.float32)
    a, b = max(0, x), min(Wf, x + w)
    if b > a: band[:, a - x:b - x] = rows[:, a:b]
    fl = sg.get("side_fill") or {}
    l, r = int(fl.get("l", 0)), int(fl.get("r", 0))
    PC = _PC()
    bgv = PC.bg_level(np.nan_to_num(band, nan=255.0))
    if l: band[:, :l] = bgv
    if r: band[:, w - r:] = bgv
    band = np.where(np.isnan(band), bgv, band)
    return band, _scale(sg, pw)


def qa_issues(band, s, fit=None, pw=1080):
    """QA content_centered issues for one panel band (source px of the crop, scale s output / source). A fit-inside crop
    is shown centred inside the panel with equal page-colour pads: its margins add the pad on both sides. -> (list, m)."""
    PC = _PC()
    m = PC.centre_frame(band, bridge_px=max(4, int(round(24 / s))), max_line_w=max(2, int(round(6 / s))),
                        side=(max(1, int(round(3 / s))), max(3, int(round(12 / s)))))
    if m is None or PC.is_chart(band): return None, m
    Ww = band.shape[1]; pad = ((pw - Ww * s) / 2.0) if fit else 0.0
    L, R = m["left"] * s + pad, m["right"] * s + pad; Wo = pw
    tol = max(QA_TOL_PX, QA_TOL_FRAC * Wo); zone = QA_ZONE * Ww
    iss = []
    if abs(L - R) > tol: iss.append("off-centre")
    if L <= QA_TOUCH: iss.append("touch_left")
    if R <= QA_TOUCH: iss.append("touch_right")
    for x, y in m["lines"]:
        side = "left" if y <= m["content"][0] else "right"
        if (side == "left" and x < zone) or (side == "right" and Ww - y < zone): iss.append(f"line_{side}")
    for x, y in m["foreign"]:
        side = "left" if y <= m["content"][0] else "right"
        if (side == "left" and x < zone) or (side == "right" and Ww - y < zone): iss.append(f"foreign_{side}")
    return iss, m


def _cam_rect(L, t):
    from .edgetext import rect_at
    return rect_at(L, "cam", t)


def measure(g, sg, t, L, pw, ph):
    """One sample -> {x, a, b, nb_l, nb_r, cuts, need: [extents]} in absolute source px, or None (no page here)."""
    import numpy as np
    PC = _PC(); ET = _ET()
    x, y = _lin(sg["keys"], t); x, y = int(round(x)), int(round(y)); w, h = int(sg["w"]), int(sg["h"])
    Hf, Wf = g.shape; s = _scale(sg, pw)
    y0, y1 = max(0, y), min(Hf, y + h)
    if y1 - y0 < 60: return None
    ext = int(0.35 * w); X0, X1 = max(0, x - ext), min(Wf, x + w + ext)
    walls = []
    fl = sg.get("side_fill") or {}                             # the router's own walls (its page-colour pads): not column
    if int(fl.get("l", 0)) > 0: X0 = max(X0, x + int(fl["l"])); walls.append(X0)
    if int(fl.get("r", 0)) > 0: X1 = min(X1, x + w - int(fl["r"])); walls.append(X1)
    q = g[y0:y1, X0:X1]; Xq = X0
    if q.shape[1] < 40: return None
    qbg = PC.bg_level(q[:, max(0, x - Xq):max(1, min(q.shape[1], x + w - Xq))])
    fs = (np.abs(q - qbg) <= 6).mean(axis=0)                   # page-background share per column: a dark desktop / blur /
    mid = int(np.clip(x + w // 2 - Xq, 0, q.shape[1] - 1))     # another app beside the page column is no page (a wall)
    nonpage = np.where(fs < 0.15)[0]
    lw = nonpage[nonpage < mid]; rw = nonpage[nonpage > mid]
    if lw.size: X0 = Xq + int(lw.max()) + 1; walls.append(X0)
    if rw.size: X1 = Xq + int(rw.min()); walls.append(X1)
    if X1 - X0 < 40: return None
    p = g[y0:y1, X0:X1]
    cam = _cam_rect(L, t)
    m = PC.centre_frame(p, bridge_px=max(4, int(round(24 / s))), max_line_w=max(2, int(round(6 / s))),
                        side=(max(1, int(round(3 / s))), max(3, int(round(12 / s)))), detail=True)
    if m is None: return None
    q0, q1 = max(0, x - X0), min(X1 - X0, x + w - X0)
    if q1 - q0 < 40 or PC.is_chart(p[:, q0:q1]): return None
    best, bm = None, -1.0
    for a, b, mass in m["runs"]:
        ov = max(0, min(b, q1) - max(a, q0)) / float(max(1, b - a))
        if ov * mass > bm: best, bm = (a, b), ov * mass
    if best is None or bm <= 0: return None
    a, b = X0 + best[0], X0 + best[1]
    lefts = [X0 + y_ for x_, y_ in m["all_lines"] if X0 + y_ <= a] + [X0 + rb_ for ra_, rb_, _ in m["runs"] if X0 + rb_ <= a]
    rights = [X0 + x_ for x_, y_ in m["all_lines"] if X0 + x_ >= b] + [X0 + ra_ for ra_, rb_, _ in m["runs"] if X0 + ra_ >= b]
    lefts += [wv for wv in walls if wv <= a]; rights += [wv for wv in walls if wv >= b]
    nb_l = max(lefts) if lefts else None; nb_r = min(rights) if rights else None
    if cam is not None and min(cam[1] + cam[3], y1) - max(cam[1], y0) > 0:           # the cam beside the page: a wall
        if cam[0] + cam[2] <= a: nb_l = max(nb_l if nb_l is not None else -1, cam[0] + cam[2])
        elif cam[0] >= b: nb_r = min(nb_r if nb_r is not None else 10 ** 9, cam[0])
    cuts = ET.side_cuts(g, (x, y, w, h), s)
    need, open_cuts = [], []
    for c in cuts:
        e0, e1 = c["extent"]
        if e0 is None or e1 is None: open_cuts.append(c); continue
        if (nb_l is not None and e0 <= nb_l) or (nb_r is not None and e1 >= nb_r): open_cuts.append(c); continue
        need.append((e0, e1))
    a0, b0 = a, b
    for e0, e1 in need: a, b = min(a, e0), max(b, e1)
    return {"t": t, "x": x, "a": int(a), "b": int(b), "a0": int(a0), "b0": int(b0), "nb_l": nb_l, "nb_r": nb_r, "cuts": len(cuts), "open_cuts": len(open_cuts),
            "need": [list(n) for n in need], "bg": m["bg"]}


def _agg(rows, k, fn, spread):
    vals = [r[k] - r["x"] for r in rows if r.get(k) is not None]
    if not vals: return None
    if max(vals) - min(vals) <= spread: return fn(vals)
    return sorted(vals)[len(vals) // 2]


def plan_segment(sg, rows, cfg, pw, ph, src_w, src_h, zmax):
    """Samples of one segment -> proposed new segment (dict) or (None, why)."""
    if not rows: return None, "no page measured"
    s = _scale(sg, pw); w, h = int(sg["w"]), int(sg["h"]); spread = float(cfg["max_spread_px"]) / s * 1.0
    ra = _agg(rows, "a", min, spread); rb = _agg(rows, "b", max, spread)
    rl = _agg(rows, "nb_l", max, spread); rr = _agg(rows, "nb_r", min, spread)
    xs = [int(k[1]) for k in sg["keys"]]
    cw = rb - ra
    m = max(float(cfg["min_margin_out_px"]) / s, float(cfg["margin_pct"]) * cw / max(1e-6, 1 - 2 * float(cfg["margin_pct"])))
    room_l = (ra - rl - 2) if rl is not None else 10 ** 6; room_r = (rr - rb - 2) if rr is not None else 10 ** 6
    new = dict(sg); new["keys"] = [list(k) for k in sg["keys"]]
    fill_col = None
    if not sg.get("fit") and cw + 2 * m <= w:                    # fits: centre it, neighbours inside -> page colour
        dx = even((ra + rb) / 2.0 - w / 2.0)
        l = max(0, (rl - dx) if rl is not None else 0, max(-(x + dx) for x in xs))       # neighbour columns end at rl / start at rr
        r = max(0, (dx + w - rr) if rr is not None else 0, max(x + dx + w - src_w for x in xs))
        l, r = -(-int(l) // 2) * 2, -(-int(r) // 2) * 2
        if l > ra - dx or r > dx + w - rb: return None, "a neighbour sits inside the content margin"
        for k in new["keys"]: k[1] = int(k[1]) + dx
        new["side_fill"] = {"l": l, "r": r, "color": None} if (l or r) else None
        how = "centred" + (f", neighbours padded l{l} r{r}" if (l or r) else "")
        return new, how
    me = min(m, room_l, room_r)
    if me < 3.0 / max(s, 1e-6): return None, "content wider than the crop and a neighbour right beside it"
    w2 = -(-int(round(cw + 2 * me)) // 2) * 2
    s2 = min(pw / float(w2), ph / float(h), zmax) if sg.get("fit") else pw / float(w2)
    if s2 < float(cfg["min_scale"]) - 1e-6: return None, f"holding the content needs scale {s2:.2f} < min_scale {cfg['min_scale']}"
    dx = even(ra - me)
    if sg.get("fit"):
        new["w"] = w2
        for k in new["keys"]: k[1] = int(k[1]) + dx
        new["fit"] = dict(sg["fit"], s=round(s2, 4), ox=int(round((pw - w2 * s2) / 2)), oy=int(round((ph - h * s2) / 2)))
        new["s"] = round(s2, 4); new["side_fill"] = None
        return new, f"fit crop {w}->{w2} px (scale {s2:.3f})"
    if w2 <= w: w2 = w
    h2 = even(w2 * h / float(w))
    if h2 <= src_h:
        new.update(w=w2, h=h2, s=round(pw / float(w2), 4))
        for k in new["keys"]: k[1] = int(k[1]) + dx; k[2] = max(0, min(src_h - h2, int(k[2]))) // 2 * 2
        new["side_fill"] = None
        return new, f"widened {w}->{w2} px (zoom {s:.3f}->{pw / float(w2):.3f})"
    s3 = min(pw / float(w2), ph / float(h))
    if s3 < float(cfg["min_scale"]) - 1e-6: return None, f"fit would need scale {s3:.2f} < min_scale"
    new.update(w=w2, s=round(s3, 4), side_fill=None)
    for k in new["keys"]: k[1] = int(k[1]) + dx
    new["fit"] = {"s": round(s3, 4), "ox": int(round((pw - w2 * s3) / 2)), "oy": int(round((ph - h * s3) / 2)), "fill": "page", "color": fill_col}
    return new, f"shown whole: crop {w2}x{h} at scale {s3:.3f} over the page colour"


def score(sg, frames, L, pw, ph, src_w):
    """QA-style issues of a segment on its samples -> (count, per-sample lists)."""
    ET = _ET(); tot, per = 0, []
    for t, g in frames:
        band, s = _qa_view(g, sg, t, pw, ph, src_w)
        iss, _ = qa_issues(band, s, sg.get("fit"), pw)
        x, y = _lin(sg["keys"], t)
        cuts = ET.side_cuts(g, (int(round(x)), int(round(y)), int(sg["w"]), int(sg["h"])), s)
        n = (len(iss) if iss else 0) + len(cuts)
        tot += n; per.append({"t": t, "issues": sorted(set(iss or [])), "side_cuts": len(cuts)})
    return tot, per


def bg_rgb(edl, t, rect, grey):
    """Page colour [b, g, r] (cv2 order, render_bridge._fill_hex) near the crop at output time t, from one decoded frame."""
    import numpy as np
    V = edl["video"]; src = edl["source"]["path"]; lc, ps = V.get("crop"), V.get("prescale")
    sp = next((c for c in V["spans"] if float(c["at"]) <= t < float(c["at"]) + float(c["out"]) - float(c["in"])), V["spans"][-1])
    st = float(sp["in"]) + (0 if sp.get("freeze") else max(0.0, t - float(sp["at"])))
    vf = (f"crop={lc[2]}:{lc[3]}:{lc[0]}:{lc[1]}," if lc else "") + (f"scale={ps[0]}:{ps[1]}:flags=lanczos," if ps else "") + "format=bgr24"
    sw = int(ps[0]) if ps else int(lc[2]) if lc else int(edl["source"]["w"]); sh = int(ps[1]) if ps else int(lc[3]) if lc else int(edl["source"]["h"])
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{st:.3f}", "-i", src, "-frames:v", "1", "-vf", vf, "-f", "rawvideo", "-"], capture_output=True, timeout=120)
    if r.returncode or len(r.stdout) < sw * sh * 3: return [int(grey)] * 3
    im = np.frombuffer(r.stdout[:sw * sh * 3], np.uint8).reshape(sh, sw, 3).astype(np.float32)
    x, y, w, h = [int(v) for v in rect]
    c = im[max(0, y):max(0, y + h), max(0, x):max(0, x + w)].reshape(-1, 3)
    if not c.size: return [int(grey)] * 3
    gr = c.mean(axis=1); sel = np.abs(gr - grey) <= 3
    return [int(v) for v in np.median(c[sel], axis=0)] if sel.any() else [int(grey)] * 3


def apply(edl, cfg, frames, src_w, src_h, zmax=2.5):
    """render.window_frame on a facecam_screen EDL with the decoded frames [(t, grey)] -> report. Mutates the layout."""
    cfg = dict(DEF, **{k: v for k, v in (cfg or {}).items() if not str(k).startswith("_")})
    L = edl.get("layout") or {}
    if L.get("id") != "facecam_screen": return {"skipped": f"layout {L.get('id')}: only facecam_screen windows are framed"}
    W, H = edl["canvas"]["w"], edl["canvas"]["h"]; seam = int(L["seam"]); pw, ph = W, H - seam
    D = float(edl["duration"])
    segs, synthetic = holders(L, D)
    if not segs: return {"skipped": "no window crop (padded native window)"}
    rep = {"segments": []}; changed = False; out = []
    for i, sg in enumerate(segs):
        F = [(t, g) for t, g in frames if float(sg["t0"]) <= t < float(sg["t1"])]
        row = {"seg": i, "t0": sg["t0"], "t1": sg["t1"], "samples": len(F), "applied": False}
        if sg.get("fit") and (sg["fit"].get("fill") or "blur") != "page":
            row["why"] = "a video / media shown whole (blur fill): not a page"; rep["segments"].append(row); out.append(sg); continue
        rows = [r for r in (measure(g, sg, t, L, pw, ph) for t, g in F) if r]
        row["page_samples"] = len(rows)
        if len(rows) < max(1, len(F) // 2):
            row["why"] = "no page in most samples (video / chart with axis / no page background)"; rep["segments"].append(row); out.append(sg); continue
        tries = [("content + side-cut text", rows)]
        if any(r["need"] for r in rows):                       # a side-cut line that cannot be taken in: centre the content alone
            tries.append(("content only", [dict(r, a=r["a0"], b=r["b0"]) for r in rows]))
        b0 = per0 = None; kept = False; notes = []
        for label, rws in tries:
            new, why = plan_segment(sg, rws, cfg, pw, ph, src_w, src_h, zmax)
            if new is None: notes.append(f"{label}: kept: {why}"); continue
            if new.get("side_fill") and new["side_fill"].get("color") is None:
                x0, y0 = new["keys"][0][1], new["keys"][0][2]
                new["side_fill"]["color"] = bg_rgb(edl, F[len(F) // 2][0], (x0, y0, new["w"], new["h"]), rws[0]["bg"])
            if new.get("fit") and new["fit"].get("fill") == "page" and not new["fit"].get("color"):
                x0, y0 = new["keys"][0][1], new["keys"][0][2]
                new["fit"]["color"] = bg_rgb(edl, F[len(F) // 2][0], (x0, y0, new["w"], new["h"]), rws[0]["bg"])
            if b0 is None: b0, per0 = score(sg, F, L, pw, ph, src_w)
            b1, per1 = score(new, F, L, pw, ph, src_w)
            new_kinds = {k for p in per1 for k in p["issues"]} - {k for p in per0 for k in p["issues"]}
            row.update(issues_before=b0, issues_after=b1, how=f"{why} ({label})", w=[int(sg["w"]), int(new["w"])],
                       scale=[round(_scale(sg, pw), 4), round(_scale(new, pw), 4)], dx=int(new["keys"][0][1]) - int(sg["keys"][0][1]))
            if b1 < b0 and not new_kinds:
                row["applied"] = True; out.append(new); changed = kept = True; break
            notes.append(f"{label}: not kept: QA view {b0} -> {b1} issue(s)" + (f", new: {sorted(new_kinds)}" if new_kinds else ""))
        if not kept:
            out.append(sg); row["why"] = "; ".join(notes)
        elif notes: row["tried"] = notes
        rep["segments"].append(row)
    rep["changed"] = changed
    if changed:
        L["segments"] = out
        if synthetic: L["window_frame_from_window"] = True
    L["window_frame"] = rep                                   # numbers only (QA verdict edl.window_frame)
    return rep
