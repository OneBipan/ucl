"""Edit decision list (EDL, version ucl-edl-1): one JSON file per clip that says exactly what its final video is made of.
Schema: bulk/edl_schema.json (JSON Schema draft-07, checked here with a stdlib subset validator). Docs: docs/EDL.md.

Built from what the run already has (no new analysis): the engine plan as rendered (bulk/render_bridge.py, after
spec_apply and the ending pass), the framing router record (framing.json) and the resolved spec.
  video.spans      source spans -> output clock (cuts), intentional freezes flagged
  layout           facecam_screen geometry (cam crop + per-beat position, seam, window / zoom-to-focus segments) or, for
                   the router's other layouts (full_frame, podcast_split, gaming_facecam, passthrough, sports_follow), one
                   output segment per shot with its crop / zoom keys on the output clock
  title            hook title text, span, card box (as placed by spec_apply / caption_styles)
  captions         style, exact cues (text + timing, as the caption layer pages them) and the plan's caption words
  graphics         plan graphics with who can draw them (repo | engine_only)
  effects          layer zoom / shake, render.fx ops (none placed by default: no trigger planner yet)
  audio            source spans, gain, mutes, bleeps, sfx cues, music, loudness target (two-pass), ending fades
  freezes          intentional freezes (output clock): output QA does not flag a freeze inside one
  intent           every op with the switch that caused it; unsupported = what the repo renderer cannot draw (the bridge
                   then keeps the engine for that clip and says so); unhonoured = switches on that nothing honours
CLI: python -m bulk.edl validate <clip.edl.json>   |   python -m bulk.edl build <plan.json> <framing.json> <spec.json> <out.json>"""
import hashlib, json, os, sys

VERSION = "ucl-edl-1"
HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA_PATH = os.path.join(HERE, "edl_schema.json")
REPO_GRAPHICS = ("progress_bar", "flash", "zoom_punch", "emoji_inline", "title_box", "quote_line", "number_pop", "headline", "text_item", "lyrics")
GEOMETRY_LAYOUTS = ("full_frame", "podcast_split", "gaming_facecam", "passthrough", "sports_follow")
FX_OPS = ("punch_in", "shake", "flash_fx", "grade")


def load_schema():
    with open(SCHEMA_PATH, encoding="utf-8") as f: return json.load(f)


_T = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _type_ok(v, t):
    ts = t if isinstance(t, list) else [t]
    for x in ts:
        if x == "number" and isinstance(v, (int, float)) and not isinstance(v, bool): return True
        if x == "integer" and isinstance(v, int) and not isinstance(v, bool): return True
        if x in _T and isinstance(v, _T[x]) and not (x in ("object", "array", "string") and isinstance(v, bool)): return True
    return False


def check(v, s, path="$", errs=None):
    """Subset of JSON Schema (type, required, properties, items, enum, minimum, maximum, minItems)."""
    errs = [] if errs is None else errs
    if "type" in s and not _type_ok(v, s["type"]): errs.append(f"{path}: type {type(v).__name__}, want {s['type']}"); return errs
    if "enum" in s and v not in s["enum"]: errs.append(f"{path}: {v!r} not in {s['enum']}")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if "minimum" in s and v < s["minimum"]: errs.append(f"{path}: {v} < {s['minimum']}")
        if "maximum" in s and v > s["maximum"]: errs.append(f"{path}: {v} > {s['maximum']}")
    if isinstance(v, dict):
        for k in s.get("required", []):
            if k not in v: errs.append(f"{path}: missing {k}")
        for k, sub in (s.get("properties") or {}).items():
            if k in v: check(v[k], sub, f"{path}.{k}", errs)
    if isinstance(v, list):
        if len(v) < s.get("minItems", 0): errs.append(f"{path}: fewer than {s['minItems']} items")
        if "items" in s:
            for i, x in enumerate(v): check(x, s["items"], f"{path}[{i}]", errs)
    return errs


def validate(edl):
    """-> list of schema errors + contract errors (spans back to back, spans inside duration, cues inside duration)."""
    errs = check(edl, load_schema())
    if errs: return errs
    t = 0.0
    for c in edl["video"]["spans"]:
        if abs(float(c["at"]) - t) > 0.002: errs.append(f"video.spans: span at {c['at']} not back to back (expected {round(t, 3)})")
        if float(c["out"]) <= float(c["in"]): errs.append(f"video.spans: out <= in ({c})")
        t += float(c["out"]) - float(c["in"])
    if t < float(edl["duration"]) - 0.06: errs.append(f"video.spans cover {round(t, 3)} s < duration {edl['duration']}")
    for q in edl["captions"]["cues"]:
        if q["e"] < q["s"] - 1e-3 or q["s"] > float(edl["duration"]) + 0.05: errs.append(f"captions.cues: bad cue {q}")
    A = edl.get("audio") or {}; mode = A.get("mode") or "original"
    if mode not in AUDIO_MODES: errs.append(f"audio.mode {mode!r} not in {AUDIO_MODES}")
    if mode in ("original", "music_bed") and not A.get("spans"): errs.append(f"audio.mode {mode}: no source audio spans")
    if mode in ("song_replace", "music_bed") and not (A.get("song") or {}).get("file"): errs.append(f"audio.mode {mode}: no audio.song.file")
    segs = edl["layout"].get("segments") or []
    for a, b in zip(segs, segs[1:]):
        if abs(float(b["t0"]) - float(a["t1"])) > 0.06: errs.append("layout.segments: not contiguous")
    return errs


WHOLE_LAYOUTS = ("full_source", "face_crop", "blur_fit")     # drawn by bulk/render/layouts.py without router segments
CARD_LAYOUTS = ("card_facecam", "center_crop", "subject_track", "blur_fill", "bars", "square_box", "two_speaker", "filler_split", "as_is")
AUDIO_MODES = ("original", "song_replace", "music_bed", "mute")


def unsupported(edl):
    out = list(edl.get("unsupported") or [])
    lid = (edl.get("layout") or {}).get("id")
    if lid not in ("facecam_screen", "segments") + WHOLE_LAYOUTS + CARD_LAYOUTS: out.append(f"layout {lid}: not drawn by the repo renderer")
    if lid == "segments":
        out += [f"layout segment {s.get('layout')}: not drawn by the repo renderer" for s in edl["layout"].get("segments") or []
                if s.get("layout") not in ("facecam_screen",) + GEOMETRY_LAYOUTS]
    return sorted(set(out))


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def _get(d, *ks, default=None):
    for k in ks:
        if not isinstance(d, dict): return default
        d = d.get(k)
    return default if d is None else d


def _ease_at(path, t):
    """Router path (list of {t, x, y}) at shot time t: smoothstep between keys (framing/run.py window_at)."""
    if not path: return 0, 0
    P = [(float(k["t"]), int(k["x"]), int(k["y"])) if isinstance(k, dict) else (float(k[0]), int(k[1]), int(k[2])) for k in path]
    if t <= P[0][0]: return P[0][1], P[0][2]
    for (ta, xa, ya), (tb, xb, yb) in zip(P, P[1:]):
        if ta <= t <= tb:
            u = (t - ta) / max(tb - ta, 1e-6); u = u * u * (3 - 2 * u)
            return round(xa + (xb - xa) * u), round(ya + (yb - ya) * u)
    return P[-1][1], P[-1][2]


def _step_at(path, t):
    P = [(float(k["t"]), int(k["x"]), int(k["y"])) if isinstance(k, dict) else (float(k[0]), int(k[1]), int(k[2])) for k in path]
    cur = P[0]
    for k in P:
        if k[0] <= t + 1e-6: cur = k
    return cur[1], cur[2]


def _even(v): return int(v) // 2 * 2


def geometry_segments(shots, spans, src_w, src_h, rate=4, min_s=1.0):
    """Router shots (framing.json rec['shots']: FramingResult json + shot/start/end on the section-file clock) + video spans
    -> output-clock layout segments for the repo renderer. A span piece takes the shot that holds its middle; pieces of
    one shot that touch are joined; a piece shorter than min_s joins its neighbour. Keys sampled at `rate`/s on the
    shot's own path (eased; podcast active_speaker cuts hard), clamped inside the frame."""
    if not shots: return []
    def shot_at(t):
        best = min(shots, key=lambda s: 0 if float(s["start"]) - 0.05 <= t <= float(s["end"]) + 0.05 else min(abs(t - float(s["start"])), abs(t - float(s["end"]))))
        return shots.index(best)
    pieces = []
    for c in spans:
        a, e, at = float(c["in"]), float(c["out"]), float(c["at"])
        cuts = sorted({a, e, *[float(s["start"]) for s in shots if a < float(s["start"]) < e]})
        for x, y in zip(cuts, cuts[1:]):
            if y - x < 1e-3: continue
            k = shot_at((x + y) / 2); o0, o1 = at + x - a, at + y - a
            if pieces and pieces[-1]["k"] == k and abs(pieces[-1]["t1"] - o0) < 0.06: pieces[-1]["t1"] = o1; pieces[-1]["map"].append((o0, o1, x))
            else: pieces.append({"k": k, "t0": o0, "t1": o1, "map": [(o0, o1, x)]})
    while len(pieces) > 1:
        i = next((i for i, p in enumerate(pieces) if p["t1"] - p["t0"] < min_s), None)
        if i is None: break
        j = i - 1 if i > 0 else i + 1; lo, hi = min(i, j), max(i, j)
        pieces[lo:hi + 1] = [{"k": pieces[j]["k"], "t0": pieces[lo]["t0"], "t1": pieces[hi]["t1"], "map": pieces[lo]["map"] + pieces[hi]["map"]}]
    out = []
    for p in pieces:
        if out and out[-1]["k"] == p["k"]: out[-1]["t1"] = p["t1"]; out[-1]["map"] += p["map"]
        else: out.append(p)
    segs = []
    for p in out:
        s = shots[p["k"]]; w = s.get("window") or {}; meth = s.get("method"); hard = w.get("cut") == "hard"
        seg = {"t0": round(p["t0"], 3), "t1": round(p["t1"], 3), "layout": meth, "shot": s.get("shot"), "src_w": src_w, "src_h": src_h,
               "confidence": s.get("confidence")}
        ww, wh = _even(w.get("w") or src_w), _even(w.get("h") or src_h)
        keys = []
        for o0, o1, a0 in p["map"]:
            n = max(1, int((o1 - o0) * rate))
            for q in range(n + 1):
                to = o0 + (o1 - o0) * q / n; ts = a0 + (to - o0)
                x, y = (_step_at if hard else _ease_at)(s.get("path") or [], ts)
                x = _even(max(0, min(src_w - ww, x))); y = _even(max(0, min(src_h - wh, y)))
                if not keys or to > keys[-1][0] + 1e-3: keys.append((round(to, 3), x, y))
        if keys: keys[0] = (seg["t0"], keys[0][1], keys[0][2])
        if meth == "podcast_split":
            if w.get("panels"): seg.update(mode="split", panels=w["panels"]); keys = []
            else: seg.update(mode="active_speaker")
        if meth == "gaming_facecam":
            c = s.get("cam"); seg.update(cam=[c["x1"], c["y1"], c["x2"], c["y2"]] if c else None, cam_h=int(s.get("cam_h") or 0),
                                         cam_position=w.get("cam_position", "top"))
        if meth == "passthrough": seg.update(fit=w.get("fit"), y=(keys[0][2] if keys else 0)); keys = keys[:1]
        seg.update(w=ww, h=wh, keys=keys)
        segs.append(seg)
    return segs


def _facecam_layout(lay):
    cam = lay.get("cam") or {}; pn = lay.get("panel") or {}; win = dict(pn.get("win") or {})
    segs = win.pop("segs_out", None); win.pop("segs", None)
    ck = cam.get("cam_keys") or [(0.0, cam.get("x", 0), cam.get("y", 0))]
    return {"id": "facecam_screen", "seam": int(cam["seam"]), "cam": {"w": int(cam["w"]), "h": int(cam["h"]), "keys": [list(k) for k in ck]},
            "window": win, "keys": pn.get("keys"), "segments": segs, "source": "plan (render_bridge router)"}


def _layout(plan, rec, renderer):
    """-> (layout dict, unsupported reasons, framing note)."""
    L0 = (plan.get("video") or [{}])[0]; lay = L0.get("layout") or {}
    if lay.get("id") == "split" and (lay.get("cam") or {}).get("router") and lay.get("panel"):
        return _facecam_layout(lay), [], "router facecam_screen"
    shots = [s for s in ((rec or {}).get("shots") or []) if s.get("method") in GEOMETRY_LAYOUTS and s.get("window")]
    if shots:
        src = ((lay.get("panel") or {}).get("src")) or [None, None]
        W = int((rec or {}).get("src_w") or src[0] or 1920); H = int((rec or {}).get("src_h") or src[1] or 1080)
        segs = geometry_segments(shots, L0.get("clips") or [], W, H)
        return {"id": "segments", "segments": segs, "source": "framing.json router geometry"}, [], "router " + ",".join(sorted({s["layout"] for s in segs}))
    return {"id": f"engine:{lay.get('id')}"}, [f"layout {lay.get('id')!r} (engine framing): no router geometry to draw"], "engine"


def _src_dims(plan, rec, path=None):
    """Source picture size the layout works on: prescale, else layout crop, else the framing record / panel src, else ffprobe."""
    L0 = (plan.get("video") or [{}])[0]; ps = L0.get("prescale"); lc = (L0.get("layout") or {}).get("crop")
    if ps: return int(ps[0]), int(ps[1])
    if lc: return int(lc[2]), int(lc[3])
    if rec and rec.get("src_w"): return int(rec["src_w"]), int(rec["src_h"])
    src = ((L0.get("layout") or {}).get("panel") or {}).get("src")
    if src and src[0]: return int(src[0]), int(src[1])
    if path and os.path.exists(path):
        import subprocess
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", path],
                           capture_output=True, text=True)
        try:
            w, h = r.stdout.strip().split(",")[:2]; return int(w), int(h)
        except ValueError: pass
    return 1920, 1080


def repo_layout(layout, plan, rec, S, fmt, W, H, path=None):
    """Repo renderer geometry for its canvas: engine layouts it can draw itself (face_crop, blur_fit; the measured source
    border cut off), the router's 9:16 geometry adapted to 16:9 / 1:1 / 4:5 (facecam_screen stack or full_source per
    spec output.facecam_screen_by_format). -> (layout, notes)."""
    from .render import layouts as LY
    L0 = (plan.get("video") or [{}])[0]; lay = L0.get("layout") or {}; notes = []
    border = (rec or {}).get("src_border") or None
    lid = layout.get("id", "")
    if lid.startswith("engine:") and lid[7:] in ("face_crop", "blur_fit") and not (lid == "engine:face_crop" and lay.get("faces_cx") is None):
        sw, sh = _src_dims(plan, rec, path)
        layout = {"id": lid[7:], "src_w": sw, "src_h": sh, "faces_cx": lay.get("faces_cx"), "border": border,
                  "source": "plan (engine layout choice, drawn by bulk/render)"}
        notes.append(f"engine layout {lid[7:]} drawn by the repo renderer" + (f" (source border cut: {border})" if border else ""))
        return layout, notes
    if lid == "facecam_screen" and fmt != "9:16":
        sw, sh = _src_dims(plan, rec, path)
        mode = (((S or {}).get("output") or {}).get("facecam_screen_by_format") or {}).get(fmt, "stack")
        if mode == "full_source":
            notes.append(f"facecam_screen at {fmt}: full_source (whole frame)"); return {"id": "full_source", "src_w": sw, "src_h": sh, "border": border}, notes
        share = float((((S or {}).get("output") or {}).get("cam_max_share")) or 0.42)
        layout = LY.adapt_facecam(layout, W, H, sw, sh, share); layout["adapted"]["from_seam"] = int(((lay.get("cam") or {}).get("seam")) or 0)
        notes.append(f"facecam_screen stacked for {fmt} (cam panel {layout['seam']} px)"); return layout, notes
    if lid == "segments" and (fmt != "9:16" or border):
        segs = []
        for sg in layout.get("segments") or []:
            sw, sh = int(sg.get("src_w") or 1920), int(sg.get("src_h") or 1080)
            b = border or {}
            rect = (int(b.get("left", 0)) + 1) // 2 * 2, (int(b.get("top", 0)) + 1) // 2 * 2
            rect = rect + (sw - rect[0] - (int(b.get("right", 0)) + 1) // 2 * 2, sh - rect[1] - (int(b.get("bottom", 0)) + 1) // 2 * 2)
            segs.append(LY.adapt_segment(sg, W, H, rect) if sg.get("layout") != "passthrough" else sg)
        layout = dict(layout, segments=segs); notes.append(f"router geometry adapted to {fmt}" + (f", source border cut {border}" if border else ""))
    return layout, notes


def _screens_faces(layout, rec, W, H):
    """-> (screen rects where page text / charts live, face blockers in output px) for the layout as drawn."""
    lid = layout.get("id"); faces = []
    if lid == "facecam_screen": return [[0, int(layout["seam"]), W, H]], faces
    if lid in ("full_source", "blur_fit"): scr = [[0, 0, W, H]]
    elif lid == "segments":
        kinds = {sg.get("layout") for sg in layout.get("segments") or []}
        scr = [[0, 0, W, H]] if kinds & {"passthrough"} else ([[0, int(next(sg.get("cam_h") or 0 for sg in layout["segments"])), W, H]]
                                                            if kinds == {"gaming_facecam"} else [])
    else: scr = []
    if lid == "face_crop" and rec and rec.get("faces"):        # the creator's face through the crop (title never on it)
        bx, by, bw, bh = (0, 0, int(layout["src_w"]), int(layout["src_h"]))
        b = layout.get("border") or {}
        bx, by = int(b.get("left", 0)), int(b.get("top", 0)); bw -= bx + int(b.get("right", 0)); bh -= by + int(b.get("bottom", 0))
        cw = int(round(bh * W / float(H))); fc = layout.get("faces_cx")
        cxs = [float(c) for _, c in fc] if isinstance(fc, (list, tuple)) and fc and isinstance(fc[0], (list, tuple)) else [float(fc or bx + bw / 2)]
        x = max(bx, min(bx + bw - cw, sorted(cxs)[len(cxs) // 2] - cw / 2)); sc = W / float(cw)
        for f in rec["faces"]:
            if f.get("picture"): continue                     # a face in a still picture / page media (QA face_in_window rule)
            x1, y1, x2, y2 = f["box"]
            faces.append({"box": [int((x1 - x) * sc) - 24, int((y1 - by) * sc) - 24, int((x2 - x) * sc) + 24, int((y2 - by) * sc) + 24], "kind": "face_window"})
    return scr, faces


def _text_layer(plan, graphics, captions, S, fmt, W, H, M, rec=None, renderer="engine", layout=None):
    """EDL `text`: every text element with its requested box (output px) and whether it may move (auto_avoid), the
    face / focus blockers (9:16 facecam geometry), the margins. Outside 9:16 the title / captions / items get their
    positions for that format here (from the `place` record spec_apply wrote)."""
    from . import textspec as TS, placement as PL
    from . import caption_styles as CS
    if renderer != "repo": return None
    pm = PL.safe_margins((S or {}).get("platform"), 1080, 1920) if fmt == "9:16" else None
    mg = TS.margins(S, fmt, W, H, pm)
    els = []
    def sec_of(place):
        p = place or {}
        return {"position": p.get("position", "auto"), "position_by_format": p.get("by_format") or {}, "x_pct": p.get("x_pct", 50), "y_pct": p.get("y_pct", 50)}
    for g in graphics:
        if g.get("id") not in ("title_box", "text_item"): continue
        pl = g.get("place") or {}
        if fmt != "9:16":
            xy = TS.resolve_xy(S, fmt, sec_of(pl), W, H, default="top" if g["id"] == "title_box" else "bottom")
            g["yc"] = xy["y"]; g.pop("y", None)
            if xy["x"] != W // 2: g["xc"] = xy["x"]
            else: g.pop("xc", None)
        CS._G_OVERRIDE.append(M)
        try: geo = CS.title_geometry(g, M, W)
        finally: CS._G_OVERRIDE.pop()
        x0, y0, bw, bh = geo["box"]
        if fmt != "9:16": g["yc"] = TS.clamp_y(g["yc"], bh, H, mg)
        els.append({"kind": "title" if g["id"] == "title_box" else "item", "ref": g.get("item") or g["id"], "cx": int(geo["cx"]), "cy": int(g.get("yc", geo["cy"])),
                    "w": int(bw), "h": int(bh), "t0": float(g.get("t0", 0)), "t1": float(g.get("t1", plan.get("duration") or 0)),
                    "auto_avoid": bool(pl.get("auto_avoid")), "position": pl.get("position", "auto")})
    cap = (captions or {}).get("plan")
    if captions.get("enabled") and cap:
        pl = cap.get("place") or {}
        st = (((S or {}).get("_registry") or {}).get("caption_styles") or {}).get(cap.get("ucl_style") or "seam_highlight") or {"size": 96}
        ch = (int(min(130, st.get("size", 96)) * 1.35) + 24) * int(((cap.get("ucl") or {}).get("max_lines")) or 1)
        if fmt != "9:16":
            xy = TS.resolve_xy(S, fmt, sec_of(pl), W, H, default="bottom")
            cap["y"] = TS.clamp_y(xy["y"], ch, H, mg); captions["y"] = cap["y"]
            if xy["x"] != W // 2: cap["xc"] = xy["x"]
        els.append({"kind": "captions", "ref": "captions", "cx": int(cap.get("xc") or W // 2), "cy": int(cap.get("y") or 760), "w": int(min(W - 80, 1000)),
                    "h": int(ch), "t0": 0.0, "t1": float(plan.get("duration") or 0), "auto_avoid": bool(pl.get("auto_avoid")),
                    "position": pl.get("position", "auto")})
    order = {"title": 0, "captions": 1, "item": 2}; els.sort(key=lambda e: order[e["kind"]])
    blockers = []
    seam = int(((((plan.get("video") or [{}])[0].get("layout") or {}).get("cam") or {}).get("seam")) or 0)
    if fmt == "9:16" and seam and rec:
        try: blockers = [b for b in PL.geometry(rec, seam, W, H)["blockers"] if b["kind"] in ("face_cam", "face_cam_assumed", "face_window", "focus")]
        except Exception: blockers = []
    scr, fcs = _screens_faces(layout or {}, rec, W, H)
    blockers += fcs
    av = dict((((S or {}).get("text") or {}).get("avoid")) or {})
    return {"format": fmt, "canvas": [W, H], "margins": mg, "avoid": av, "elements": els, "blockers": blockers, "screens": scr, "resolved": None}


def build(plan, clip, rec=None, spec=None, ending=None, renderer="engine", fonts_dir=None, metrics=None):
    """Plan as rendered (+ framing record, spec, ending report) -> EDL dict (see the module doc)."""
    from .render import text as TX
    S = spec or {}; un = []; intent = []
    o = plan.get("output") or {}; D = float(plan.get("duration") or 0)
    V = plan.get("video") or []; L0 = V[0] if V else {}
    if not D: D = round(max([float(c["at"]) + float(c["out"]) - float(c["in"]) for c in L0.get("clips") or []] or [0]), 3)
    if L0.get("mode") != "layout": un.append(f"video layer mode {L0.get('mode')!r}: only a layout layer is drawn")
    if len(V) > 1: un.append(f"{len(V) - 1} extra video layer(s) (region overlays): engine only")
    for k in ("gradient", "eq", "css_filter"):
        if L0.get(k): un.append(f"layer {k}: engine only")
    layout, lu, fnote = _layout(plan, rec, renderer)
    from . import textspec as TS
    fmt = TS.aspect(S) if renderer == "repo" else "9:16"
    W, H = TS.FORMATS[fmt] if renderer == "repo" else (int(o.get("w", 1080)), int(o.get("h", 1920)))
    if renderer == "repo":
        src0 = ((plan.get("sources") or {}).get("main") or {}).get("path", "")
        layout, ln = repo_layout(layout, plan, rec, S, fmt, W, H, src0)
        if ln: fnote += "; " + "; ".join(ln)
        if layout.get("id") in WHOLE_LAYOUTS: lu = [u for u in lu if not u.startswith("layout ")]
    un += lu
    intent.append({"op": "layout", "switch": "framing.layout_for", "on": True, "why": fnote})
    if fmt != "9:16": intent.append({"op": "format", "switch": "output.aspect", "on": True, "why": f"canvas {W}x{H}"})
    spans = [{"in": round(float(c["in"]), 3), "out": round(float(c["out"]), 3), "at": round(float(c["at"]), 3),
              **({"freeze": True} if c.get("freeze") else {})} for c in L0.get("clips") or []]
    freezes = [{"t0": c["at"], "t1": round(c["at"] + c["out"] - c["in"], 3), "why": "plan freeze clip"} for c in spans if c.get("freeze")]
    effects = []
    if L0.get("zoom") or L0.get("shake"):
        effects.append({"op": "layer_zoom", "zoom": L0.get("zoom"), "shake": L0.get("shake"), "region": L0.get("region")})
        intent.append({"op": "layer_zoom", "switch": "zoom_punch.enabled", "on": True, "why": "planner layer zoom / shake"})
    R = _get(S, "render", default={}) or {}; FXs = R.get("fx") or {}; unh = []
    for op in FX_OPS:
        on = bool(FXs.get("enabled")) and bool((FXs.get(op) or {}).get("enabled"))
        intent.append({"op": op, "switch": f"render.fx.{op}.enabled", "on": on, "why": "edit effect (repo renderer)"})
        if on and op == "grade": effects.append(dict(FXs.get(op) or {}, op="grade", t0=0.0, t1=D))
        elif on: unh.append(f"render.fx.{op}: renderer op built, no trigger planner yet (nothing placed)")
    smo = R.get("static_motion") or {}
    intent.append({"op": "static_motion", "switch": "render.static_motion.enabled", "on": bool(smo.get("enabled")) and renderer == "repo",
                   "why": "slow drift where a panel stands still (spans measured on a probe of the layout by bulk/render)"})
    edt = R.get("edge_text") or {}
    intent.append({"op": "edge_text", "switch": "render.edge_text.enabled", "on": bool(edt.get("enabled")) and renderer == "repo",
                   "why": "a text line cut by a panel's crop edge: cam crop trimmed past it, window moved while it is there (bulk/edgetext.py)"})
    wfr = R.get("window_frame") or {}
    intent.append({"op": "window_frame", "switch": "render.window_frame.enabled", "on": bool(wfr.get("enabled")) and renderer == "repo",
                   "why": "window re-framed on the source picture: content centred, neighbours out, side-cut text wholly in (bulk/winframe.py)"})
    cbo = R.get("crop_border") or {}
    intent.append({"op": "crop_border", "switch": "render.crop_border.enabled", "on": bool(cbo.get("enabled")) and renderer == "repo",
                   "why": "flat source band inside the shown columns cut off (bulk/render/border.py)"})
    sx = R.get("sfx") or {}
    if sx.get("enabled"): unh.append("render.sfx: mixing built, no sound library in the repo yet (nothing placed)")
    graphics = []
    for g in plan.get("graphics") or []:
        d = dict(g, drawn_by="repo" if g.get("id") in REPO_GRAPHICS else "engine_only")
        if d["drawn_by"] == "engine_only": un.append(f"graphic {g.get('id')}: engine only")
        graphics.append(d); intent.append({"op": f"graphic:{g.get('id')}", "switch": f"{g.get('id')}.enabled", "on": True, "why": str(g.get("why") or "")[:120]})
    M = metrics or TX.TextMetrics(fonts_dir)
    import copy
    cap0 = copy.deepcopy(plan.get("captions")) or None      # the EDL's own copy: the text layer may move it (never the plan)
    text = _text_layer(plan, graphics, {"enabled": bool(cap0 and cap0.get("words")), "plan": cap0}, S, fmt, W, H, M, rec, renderer, layout)
    if text and any(e["auto_avoid"] for e in text["elements"]):
        intent.append({"op": "text_auto_avoid", "switch": "title/captions.auto_avoid", "on": True,
                       "why": ", ".join(e["kind"] for e in text["elements"] if e["auto_avoid"])})
    tb = next((g for g in graphics if g.get("id") == "title_box"), None); title = None
    if tb:
        box = None
        try:
            from . import caption_styles as CS
            CS._G_OVERRIDE.append(M)
            try: box = CS.title_geometry(tb, M, W)["box"]
            finally: CS._G_OVERRIDE.pop()
        except Exception: box = None
        title = {"text": tb.get("text", ""), "t0": float(tb.get("t0", 0)), "t1": float(tb.get("t1", D)), "box": box, "yc": tb.get("yc"),
                 "y": tb.get("y"), "style": tb.get("style")}
    intent.append({"op": "title", "switch": "title.enabled", "on": bool(tb), "why": "hook title" if tb else "no title graphic in the plan"})
    cap = cap0
    if cap and cap.get("ass"): un.append("captions from a prebuilt ASS file: engine only")
    hide = [(g["t0"], g["t1"]) for g in graphics if g.get("id") == "end_card"]
    on = bool(cap and cap.get("words"))
    try: cq = TX.cues(cap, D, M, hide) if on else []
    except Exception as ex: cq = []; un.append(f"caption cues: {type(ex).__name__}")
    captions = {"enabled": on, "style": (cap or {}).get("ucl_style") or (cap or {}).get("style"), "y": (cap or {}).get("y"),
                "cues": cq, "plan": cap if on else None}
    intent.append({"op": "captions", "switch": "captions.enabled", "on": on, "why": captions["style"] or "off"})
    au = plan.get("audio") or {}; layers = au.get("layers") or []
    if len(layers) != 1: un.append(f"{len(layers)} audio layers: the repo renderer mixes exactly one source layer")
    ms = au.get("master") or {}
    target = {"lufs": float(ms.get("lufs", -14)), "tp": float(ms.get("tp", -1.5)), "limit": float(ms.get("limit", 0.75)),
              "two_pass": bool(R.get("two_pass_loudness", True))}
    if ms.get("post_gain_db"): target["post_gain_db"] = float(ms["post_gain_db"])
    en = ending or {}
    fade = {"audio_s": float(en.get("audio_fade_s") or 0) if en.get("enabled") else 0.0, "video_s": float(en.get("video_fade_s") or 0) if en.get("enabled") else 0.0}
    audio = {"spans": [{"in": round(float(c["in"]), 3), "out": round(float(c["out"]), 3), "at": round(float(c["at"]), 3)} for c in (layers[0]["clips"] if layers else [])],
             "gain_db": layers[0].get("gain_db") if layers else None, "mutes": au.get("mutes") or [], "bleeps": au.get("bleeps") or [],
             "sfx": au.get("sfx") or [], "music": au.get("music"), "target": target, "fade": fade}
    for s in audio["sfx"]: intent.append({"op": "sfx_cue", "switch": "(planner)", "on": True, "why": str(s.get("why") or "")[:120]})
    src = ((plan.get("sources") or {}).get("main") or {}).get("path", "")
    psrc = ((L0.get("layout") or {}).get("panel") or {}).get("src") or [None, None]
    edl = {"version": VERSION, "clip": clip, "renderer": renderer,
           "canvas": {"w": int(W), "h": int(H), "fps": o.get("fps", 60), **({"format": fmt} if renderer == "repo" else {})}, "duration": round(D, 3),
           "source": {"path": src, "w": psrc[0], "h": psrc[1]}, "fonts_dir": fonts_dir,
           "video": {"spans": spans, "crop": (L0.get("layout") or {}).get("crop"), "prescale": L0.get("prescale")},
           "layout": layout, "title": title, "captions": captions, "graphics": graphics, "overlays": [], "effects": effects, "text": text,
           "audio": audio, "freezes": freezes, "intent": intent,
           "render": {"threads": int(R.get("threads") or 0),
                      **({"static_motion": {k: v for k, v in smo.items() if not str(k).startswith("_")}} if smo.get("enabled") and renderer == "repo" else {}),
                      **({"edge_text": {k: v for k, v in edt.items() if not str(k).startswith("_")}} if edt.get("enabled") and renderer == "repo" else {}),
                      **({"window_frame": dict({k: v for k, v in wfr.items() if not str(k).startswith("_")},
                                               max_scale=min(float(wfr.get("max_scale", 2.5)), float(_get(S, "framing", "zoom", "max", default=2.5) or 2.5)))}
                         if wfr.get("enabled") and renderer == "repo" else {}),
                      **({"crop_border": {k: v for k, v in cbo.items() if not str(k).startswith("_")}} if cbo.get("enabled") and renderer == "repo" else {})},
           "unsupported": sorted(set(un)), "unhonoured": unh,
           "provenance": {"plan_sha256": _sha({k: v for k, v in plan.items() if not str(k).startswith("_")}),
                          "spec_sha256": _get(S, "_meta", "sha256"), "framing": fnote, "font_engine": M.engine_font}}
    return edl


def write(edl, path):
    with open(path, "w", encoding="utf-8") as f: json.dump(edl, f, indent=1, default=str, ensure_ascii=False)
    return path


def load_for(mp4):
    """<clip>.edl.json next to a rendered clip, or None."""
    p = mp4[:-4] + ".edl.json"
    if not os.path.exists(p): return None
    with open(p, encoding="utf-8") as f: return json.load(f)


def main(a):
    if a[:1] == ["validate"] and len(a) >= 2:
        with open(a[1], encoding="utf-8") as f: e = json.load(f)
        errs = validate(e); un = unsupported(e)
        print(json.dumps({"valid": not errs, "errors": errs[:20], "unsupported": un})); return 1 if errs else 0
    if a[:1] == ["build"] and len(a) >= 5:
        P = json.load(open(a[1])); fr = json.load(open(a[2])) if os.path.exists(a[2]) else {}; S = json.load(open(a[3])) if os.path.exists(a[3]) else {}
        src = os.path.basename(((P.get("sources") or {}).get("main") or {}).get("path", ""))
        rec = next((r for r in reversed(fr.get("framing") or []) if r.get("path") == src), None)
        eng = (_get(S, "render", "engine") or "engine")
        e = build(P, os.path.basename(a[4]).replace(".edl.json", ".mp4"), rec, S, None, eng)
        write(e, a[4]); print(json.dumps({"errors": validate(e), "unsupported": unsupported(e)})); return 0
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
