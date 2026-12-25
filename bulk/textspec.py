"""Text layer settings (title, captions, extra owner text) per campaign, campaign type, output format and clip. Stdlib only.
Docs: docs/TEXT.md (plain-language examples). Used by bulk/spec_apply.py (both renderers: text, positions, items) and by
bulk/edl.py / bulk/render (repo renderer: other output formats, auto-avoid).

Where a setting comes from (later wins):
  presets/_default/campaign.json  title.* / captions.* / text.*      generic: no items, no per-clip text, auto positions
  presets/_types/<type>/          same keys                           e.g. react_facecam_screen: title auto_avoid on
  presets/<campaign>/campaign.json same keys
  presets/<campaign>/texts.json   {"clips": {"c3": {...}, "*": {...}}, "items": [...]}   per-clip / campaign text (owner file)
  run overrides                   text.clips.c3.title.text=My own words  |  JSON {"text": {"clips": {"c3": {...}}}}
A clip block: {"title": {"enabled", "text", "position", "x_pct", "y_pct", "style", "size", "auto_avoid"},
               "captions": {"enabled", "position", "x_pct", "y_pct", "mode", "words": [...]?}, "items": [...]}
Clip keys: "c3" or "3" (clip number of the run: <fid>_c3.mp4), "*" = every clip. A given title.text means a fixed title.

Positions: auto | top | upper_third | center | lower_third | bottom (text.positions.<format>: y % of the frame) | custom
(x_pct / y_pct). position_by_format.<format> wins for that format when it is set. Output formats: FORMATS."""
import copy, json, os, re

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "presets")
FORMATS = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "4:5": (1080, 1350)}
PRESETS = ("top", "upper_third", "center", "lower_third", "bottom")
POSITIONS = ("auto",) + PRESETS + ("custom",)
CAP_POSITIONS = ("auto", "seam") + PRESETS + ("custom",)
DEFAULT_PCT = {"9:16": {"top": 14, "upper_third": 30, "center": 50, "lower_third": 66, "bottom": 74},
               "16:9": {"top": 11, "upper_third": 28, "center": 50, "lower_third": 72, "bottom": 88},
               "1:1": {"top": 11, "upper_third": 28, "center": 50, "lower_third": 72, "bottom": 88},
               "4:5": {"top": 11, "upper_third": 28, "center": 50, "lower_third": 70, "bottom": 86}}
TITLE_KEYS = ("enabled", "text", "position", "x_pct", "y_pct", "style", "size", "auto_avoid", "colour", "case", "max_lines")
CAP_KEYS = ("enabled", "position", "x_pct", "y_pct", "mode", "auto_avoid", "style", "max_lines", "max_words")
ITEM_KEYS = ("text", "t0", "t1", "position", "x_pct", "y_pct", "style", "size", "colour", "auto_avoid", "max_lines", "id")
CAPTION_MODES = {                          # captions.mode -> style overrides (cap['ucl'])
    "style": {},
    "word_highlight": {"highlight_mode": "word", "words_per_page": 3},
    "phrase": {"highlight_mode": "none", "words_per_page": 7, "max_lines": 2},
    "plain": {"highlight_mode": "none", "animation": "none", "words_per_page": 4}}


def aspect(S):
    a = ((S or {}).get("output") or {}).get("aspect") or "9:16"
    return a if a in FORMATS else "9:16"


def canvas(S, renderer="repo"):
    """(W, H) the video is made at: the spec format on the repo renderer, 1080 x 1920 on the engine."""
    return FORMATS[aspect(S)] if renderer == "repo" else FORMATS["9:16"]


def _unquote(v):
    if isinstance(v, str) and len(v) >= 2 and v[0] == v[-1] == '"': return v[1:-1]
    return v


def load_file(S, root=ROOT):
    """presets/<campaign>/texts.json (spec text.file) -> dict or {}; a broken file raises ValueError (validate reports it)."""
    camp = (S or {}).get("campaign") or "_default"; fn = (((S or {}).get("text") or {}).get("file")) or "texts.json"
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.json", fn) or not re.fullmatch(r"[A-Za-z0-9_-]+", camp): return {}
    p = os.path.join(root, camp, fn)
    if not os.path.exists(p): return {}
    with open(p, encoding="utf-8") as f:
        try: d = json.load(f)
        except json.JSONDecodeError as ex: raise ValueError(f"presets/{camp}/{fn}: not valid JSON ({ex})")
    return d if isinstance(d, dict) else {}


def _merge(a, b):
    out = copy.deepcopy(a or {})
    for k, v in (b or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def clip_keys(clip):
    """'tjr_c3.mp4' -> ('*', '3', 'c3') (most general first; the more specific key wins)."""
    m = re.search(r"_c(\d+)(?:\.mp4)?$", str(clip or "")) or re.fullmatch(r"c?(\d+)", str(clip or ""))
    return ("*",) + ((m.group(1), "c" + m.group(1)) if m else ())


def clip_block(S, clip, root=ROOT, file_data=None):
    """Merged per-clip block (file then spec text.clips; '*' then '3' then 'c3') + the file / campaign items."""
    fd = load_file(S, root) if file_data is None else file_data
    sp = ((S or {}).get("text") or {}).get("clips") or {}
    out = {}
    for src in ((fd.get("clips") or {}), sp):
        for k in clip_keys(clip):
            if isinstance(src.get(k), dict): out = _merge(out, src[k])
    items = list((((S or {}).get("text") or {}).get("items")) or []) + list(fd.get("items") or []) + list(out.get("items") or [])
    out["items"] = items
    for sec in ("title", "captions"):
        if isinstance(out.get(sec), dict) and "text" in out[sec]: out[sec]["text"] = _unquote(out[sec]["text"])
    for it in out["items"]:
        if isinstance(it, dict) and "text" in it: it["text"] = _unquote(it["text"])
    return out


def element(S, what, clip=None, block=None):
    """Resolved title / captions settings for one clip: spec section + the clip block's section."""
    sec = copy.deepcopy((S or {}).get(what) or {})
    if "text" in sec: sec["text"] = _unquote(sec["text"])
    b = (block or {}).get(what) or {}
    for k, v in b.items():
        if what == "title" and k == "text" and v not in (None, ""): sec["text_source"] = "fixed"
        if k == "colour" and isinstance(v, str): sec["colour"] = dict(sec.get("colour") or {}, text=v); continue
        sec[k] = v
    return sec


def position(sec, fmt):
    """-> position name for this format (position_by_format.<fmt> wins when set)."""
    p = ((sec.get("position_by_format") or {}).get(fmt) or "").strip()
    return p or (sec.get("position") or "auto")


def pct(S, fmt, name):
    tab = (((S or {}).get("text") or {}).get("positions") or {}).get(fmt) or {}
    return float(tab.get(name, DEFAULT_PCT[fmt].get(name, 50)))


def resolve_xy(S, fmt, sec, W, H, default="top"):
    """Position of an element's centre (x, y px) on a W x H canvas, or None for 'auto' / 'seam' on 9:16 (the placement
    rule decides there). Outside 9:16 'auto' / 'seam' use the format default (`default`)."""
    name = position(sec, fmt)
    if name in ("auto", "seam"):
        if fmt == "9:16": return None
        name = default
    if name == "custom": xp, yp = float(sec.get("x_pct", 50)), float(sec.get("y_pct", 50))
    else: xp, yp = 50.0, pct(S, fmt, name)
    return {"name": name, "x": int(round(W * xp / 100.0)), "y": int(round(H * yp / 100.0)), "x_pct": xp, "y_pct": yp}


def margins(S, fmt, W, H, platform_margins=None):
    """Text safe margins: the platform safe zones on 9:16, text.margin_pct of the frame elsewhere."""
    if fmt == "9:16" and platform_margins is not None: return dict(platform_margins)
    m = float(((S or {}).get("text") or {}).get("margin_pct", 4)) / 100.0
    return {"top": int(H * m), "bottom": int(H * m), "left": int(W * m), "right": int(W * m)}


def clamp_y(y, box_h, H, mg):
    lo = mg.get("top", 0) + box_h / 2.0; hi = H - mg.get("bottom", 0) - box_h / 2.0
    return int(round(min(max(y, lo), max(lo, hi))))


def caption_mode(C):
    """captions.mode (+ max_lines / max_words) -> overrides for cap['ucl'] (bulk/caption_styles._style)."""
    o = dict(CAPTION_MODES.get(C.get("mode") or "style", {}))
    if int(C.get("max_words") or 0) > 0: o["words_per_page"] = int(C["max_words"])
    if int(C.get("max_lines") or 1) > 1: o["max_lines"] = int(C["max_lines"])
    return o


def items(S, clip, D, block=None):
    """Owner text items for one clip -> [{id, text, t0, t1, position, x_pct, y_pct, style, size, colour, auto_avoid}]
    (t0 / t1 clamped to the clip; whole clip when both are missing)."""
    out = []
    for k, it in enumerate((block or clip_block(S, clip)).get("items") or []):
        if not isinstance(it, dict) or not str(it.get("text") or "").strip(): continue
        t0 = float(it.get("t0") or 0.0); t1 = float(it["t1"]) if it.get("t1") not in (None, "") else float(D)
        t0, t1 = max(0.0, min(t0, D)), max(0.0, min(t1, D))
        if t1 - t0 < 0.05: continue
        out.append({"id": str(it.get("id") or f"item{k + 1}"), "text": str(it["text"]).strip(), "t0": round(t0, 3), "t1": round(t1, 3),
                    "position": it.get("position") or "bottom", "x_pct": float(it.get("x_pct", 50)), "y_pct": float(it.get("y_pct", 85)),
                    "style": it.get("style") or "clean_card", "size": int(it.get("size") or 0), "colour": it.get("colour"),
                    "auto_avoid": bool(it.get("auto_avoid", False)), "max_lines": int(it.get("max_lines") or 2)})
    return out


def _check_pos(where, sec, errs, allowed):
    if not isinstance(sec, dict): errs.append(f"{where}: must be an object"); return
    p = sec.get("position")
    if p is not None and p not in allowed: errs.append(f"{where}.position = {p!r}: must be one of {allowed}")
    for k in ("x_pct", "y_pct"):
        v = sec.get(k)
        if v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= v <= 100): errs.append(f"{where}.{k} = {v!r}: 0..100")
    for f, v in (sec.get("position_by_format") or {}).items():
        if f not in FORMATS: errs.append(f"{where}.position_by_format.{f}: unknown format (known: {', '.join(FORMATS)})")
        elif v not in ("",) + allowed: errs.append(f"{where}.position_by_format.{f} = {v!r}: must be '' or one of {allowed}")


def _check_item(where, it, errs, title_styles):
    if not isinstance(it, dict): errs.append(f"{where}: must be an object"); return
    for k in it:
        if k not in ITEM_KEYS: errs.append(f"{where}: unknown key {k!r} (known: {', '.join(ITEM_KEYS)})")
    if not str(it.get("text") or "").strip(): errs.append(f"{where}: text is empty")
    for k in ("t0", "t1"):
        if it.get(k) not in (None, "") and (not isinstance(it[k], (int, float)) or isinstance(it[k], bool) or it[k] < 0):
            errs.append(f"{where}.{k} = {it[k]!r}: seconds >= 0")
    if isinstance(it.get("t0"), (int, float)) and isinstance(it.get("t1"), (int, float)) and it["t1"] <= it["t0"]:
        errs.append(f"{where}: t1 must be > t0")
    _check_pos(where, {k: v for k, v in it.items() if k in ("position", "x_pct", "y_pct")}, errs, POSITIONS[1:])
    if it.get("style") and title_styles and it["style"] not in title_styles:
        errs.append(f"{where}.style = {it['style']!r}: not a title style (python -m bulk.spec styles)")
    if it.get("size") not in (None, 0) and (not isinstance(it["size"], int) or not 16 <= it["size"] <= 200): errs.append(f"{where}.size: 16..200")


def validate(S, root=ROOT):
    """Text-layer rules on a resolved spec (bulk/spec.check_resolved) -> list of errors."""
    errs = []; T = (S or {}).get("text") or {}
    ts = ((S or {}).get("_registry") or {}).get("title_styles") or {}
    _check_pos("title", S.get("title") or {}, errs, POSITIONS)
    _check_pos("captions", S.get("captions") or {}, errs, CAP_POSITIONS)
    if (S.get("title") or {}).get("text_source") == "fixed" and not str((S.get("title") or {}).get("text") or "").strip():
        errs.append("title.text_source = fixed needs title.text (the owner's title)")
    for f, tab in (T.get("positions") or {}).items():
        if f not in FORMATS: errs.append(f"text.positions.{f}: unknown format (known: {', '.join(FORMATS)})"); continue
        for n, v in (tab or {}).items():
            if n not in PRESETS: errs.append(f"text.positions.{f}.{n}: unknown position (known: {', '.join(PRESETS)})")
            elif not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= v <= 100: errs.append(f"text.positions.{f}.{n} = {v!r}: 0..100")
    for k, it in enumerate(T.get("items") or []): _check_item(f"text.items[{k}]", it, errs, ts)
    try: fd = load_file(S, root)
    except ValueError as ex: errs.append(str(ex)); fd = {}
    for src, blocks in (("text.clips", T.get("clips") or {}), (f"presets/{S.get('campaign')}/{T.get('file') or 'texts.json'} clips", fd.get("clips") or {})):
        for ck, b in blocks.items():
            if not re.fullmatch(r"\*|c?\d+", str(ck)): errs.append(f"{src}.{ck}: clip key must be c<N>, <N> or *"); continue
            if not isinstance(b, dict): errs.append(f"{src}.{ck}: must be an object"); continue
            for sec, keys, allowed in (("title", TITLE_KEYS, POSITIONS), ("captions", CAP_KEYS, CAP_POSITIONS)):
                if sec in b:
                    for k in (b[sec] or {}):
                        if k not in keys: errs.append(f"{src}.{ck}.{sec}: unknown key {k!r} (known: {', '.join(keys)})")
                    _check_pos(f"{src}.{ck}.{sec}", b[sec], errs, allowed)
                    if (b[sec] or {}).get("style") and sec == "title" and ts and b[sec]["style"] not in ts:
                        errs.append(f"{src}.{ck}.title.style = {b[sec]['style']!r}: not a title style")
            for k in b:
                if k not in ("title", "captions", "items"): errs.append(f"{src}.{ck}: unknown section {k!r} (title, captions, items)")
            for i, it in enumerate(b.get("items") or []): _check_item(f"{src}.{ck}.items[{i}]", it, errs, ts)
    for k, it in enumerate(fd.get("items") or []): _check_item(f"texts.json items[{k}]", it, errs, ts)
    if (S.get("captions") or {}).get("mode", "style") not in CAPTION_MODES: errs.append(f"captions.mode {S['captions'].get('mode')!r}")
    return errs


def summary(S, fmt=None):
    """Doctor / docs: one line per element: on/off, position for this format, auto-avoid."""
    fmt = fmt or aspect(S); out = []
    for what in ("title", "captions"):
        sec = S.get(what) or {}
        src = (" text_source=" + str(sec.get("text_source"))) if what == "title" else (" mode=" + str(sec.get("mode", "style")))
        out.append(f"{what}: {'on' if sec.get('enabled', True) else 'off'}{src}, position {position(sec, fmt)} ({fmt}), "
                   f"auto_avoid {'on' if sec.get('auto_avoid') else 'off'}")
    n = len(((S.get("text") or {}).get("items")) or [])
    try: fd = load_file(S)
    except ValueError: fd = {}
    out.append(f"text items (every clip): {n + len(fd.get('items') or [])}; per-clip blocks: {len(((S.get('text') or {}).get('clips')) or {})} (overrides) + "
               f"{len(fd.get('clips') or {})} (texts.json)")
    return out
