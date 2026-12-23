"""Universal caption style presets (any creator). Drawn through the engine's gfx_ass helpers (libass, same pass).
seam_highlight stays the engine default and is drawn by gfx_ass itself; the styles here are selected by
plan.captions.ucl_style (set by bulk/spec_apply.py from spec captions.style) and never change seam_highlight.
Styles are data: presets/_default/caption_styles.json (+ presets/<campaign>/caption_styles.json), passed in by configure().
Each style: fn(cap, dur, hide, W, emoji_png) -> (ass dialogue lines, emoji overlays) and cues(cap, dur, hide) -> verification cues.
Observed in the 7-clip reference study (docs/style/REFERENCE_STUDY.md): NO word-by-word speech captions in any clip; the text
layer is a persistent hook title in a white rounded box (black sentence-case text + 1-2 emoji) on the panel seam, an optional
quote line under it, and a big coloured number pop at the payoff. So:
  graphics title_box   persistent hook title, white rounded box, black text, at the seam, whole clip (observed 7/7)
  graphics quote_line  small white outlined quote of the key line under the title (observed 1/7)
  graphics number_pop  big green (+) / red (-) stat at the payoff second, pop-in 120 ms, holds ~1.5 s (observed 2/7)
  caption  boxed       speech captions in the same white-box look, 3-5 words, sentence case (for when speech captions are on)
  caption  karaoke_pop common clipper speech style, kept as an option (NOT observed in this set)
"""
import json, os, re

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_REG = {}            # registry in use: caption_styles, title_styles, palette, emoji_map (configure() or presets/_default)
FONTS_OK = set()     # font families installed on this runner (bulk/fonts.py); other fonts fall back to the engine font
MISSING_FONTS = set()


def _default_registry():
    with open(os.path.join(REPO, "presets", "_default", "caption_styles.json"), encoding="utf-8") as f: cs = json.load(f)
    with open(os.path.join(REPO, "presets", "_default", "emoji_map.json"), encoding="utf-8") as f: em = json.load(f)
    strip = lambda d: {k: v for k, v in d.items() if not k.startswith("_")}
    try:
        with open(os.path.join(REPO, "presets", "_default", "fonts.json"), encoding="utf-8") as f: fo = json.load(f).get("fonts", [])
    except Exception: fo = []
    return {"caption_styles": {k: strip(v) for k, v in cs["styles"].items() if not k.startswith("_")},
            "title_styles": {k: strip(v) for k, v in cs.get("title_styles", {}).items() if not k.startswith("_")},
            "palette": cs["palette"], "emoji_map": em["keywords"], "fonts": fo}


def configure(registry=None, fonts_ok=None):
    """Use the resolved spec's registry (styles, palette, emoji map) and the installed font list."""
    global SPEC, STYLES, PALETTE
    _REG.clear(); _REG.update(_default_registry())
    if registry: _REG.update({k: v for k, v in registry.items() if k in ("caption_styles", "title_styles", "palette", "emoji_map", "fonts") and v})
    if fonts_ok is not None: FONTS_OK.clear(); FONTS_OK.update(fonts_ok)
    PALETTE = dict(_REG["palette"])
    SPEC = {k: v for k, v in _REG["caption_styles"].items() if not v.get("engine")}
    STYLES = tuple(SPEC)


def _g():
    import gfx_ass as G
    return G


def paginate(words, dur, max_words=3, max_chars=14, gap=0.3):
    out, cur = [], []
    for i, w in enumerate(words):
        cur.append(w); nx = words[i + 1] if i + 1 < len(words) else None
        ln = len(" ".join(x["w"] for x in cur)); nlen = ln + 1 + len(nx["w"]) if nx else 99
        if len(cur) >= max_words or nlen > max_chars or not nx or nx["s"] - w["e"] > gap or re.search(r"[.?!,]$", w["w"]):
            out.append({"ws": cur, "s": cur[0]["s"], "e": nx["s"] if nx else dur}); cur = []
    for p in out: p["e"] = min(p["e"], p["ws"][-1]["e"] + 0.5, dur)
    return out


def _clip_hide(s, e, hide):
    for h0, h1 in hide:
        if s < h1 and e > h0: e = min(e, h0) if s < h0 else s
    return s, e


def _clean(w): return re.sub(r"[.,?!]+$", "", w)


def pick_emoji(words, emap=None, limit=1):
    """Keyword map -> up to `limit` emoji for these words (in word order). Keys ending in * match as prefixes."""
    emap = _REG.get("emoji_map", {}) if emap is None else emap; out = []
    for w in words:
        k = re.sub(r"[^a-z0-9$']", "", str(w).lower())
        if not k: continue
        e = emap.get(k) or next((v for p, v in emap.items() if p.endswith("*") and k.startswith(p[:-1])), None)
        if e and e not in out: out.append(e)
        if len(out) >= limit: break
    return out


def _case(ks, case):
    if case == "upper": return [k.upper() for k in ks]
    if case == "lower": return [k.lower() for k in ks]
    if case == "sentence": return [(k[:1].upper() + k[1:]) if i == 0 else k for i, k in enumerate(ks)]
    return ks


def _style(name, cap=None):
    """Registry style merged with the spec's caption overrides (cap['ucl'] from bulk/spec_apply.py)."""
    sp = dict(SPEC[name]); o = (cap or {}).get("ucl") or {}
    if o.get("words_per_page"): sp["max_words"] = o["words_per_page"]; sp["max_chars"] = max(sp.get("max_chars", 14), 6 * o["words_per_page"])
    if o.get("case") not in (None, "style"): sp["case"] = o["case"]
    if o.get("animation") not in (None, "style"): sp["animation"] = o["animation"]
    if o.get("font") not in (None, "style"): sp["font"] = o["font"]
    if o.get("weight") not in (None, "style"): sp["weight"] = o["weight"]
    if o.get("size"): sp["size"] = o["size"]
    if o.get("stroke_px") not in (None, -1): sp["outline_px"] = o["stroke_px"]
    if o.get("background") == "none": sp["box"] = None
    elif o.get("background") == "box" and not sp.get("box"): sp["box"] = {"colour": "black", "alpha": "&H40&", "pad": 14}
    cols = dict(sp.get("colours") or {})
    for ck, sk in (("text", "text"), ("stroke", "outline")):
        v = (o.get("colour") or {}).get(ck)
        if v not in (None, "style"): cols[sk] = v
    if o.get("highlight") not in (None, "style"): cols["highlight"] = o["highlight"]
    if o.get("key"): cols["key"] = o["key"]
    sp["colours"] = cols
    if sp["animation"] == "pop" and not sp.get("pop"): sp["pop"] = [80, 112, 120]
    return sp


SPEC, STYLES = {}, ()
configure()


def _pages(cap, dur, sp):
    G = _g()
    return paginate(G.fix_words(cap["words"]), dur, sp["max_words"], sp.get("max_chars", 14))


def cues(cap, dur, hide=(), style=None):
    sp = _style(style or cap.get("ucl_style"), cap); out = []
    for p in _pages(cap, dur, sp):
        s, e = _clip_hide(p["s"] - 0.04, p["e"] - 0.04, hide)
        if e - s < 0.05: continue
        out.append({"s": round(s, 3), "e": round(e, 3), "text": " ".join(_clean(w["w"]) for w in p["ws"])})
    return out


WEIGHTS = {"regular": 400, "medium": 500, "semibold": 600, "bold": 700, "extrabold": 800, "black": 900}
FALLBACK_FAMILY = "DejaVu Sans"      # system font on ubuntu runners (fontconfig dependency); used when a title font is missing


def font_info(family):
    """Manifest entry of a family (presets/_default/fonts.json) or {}."""
    return next((f for f in (_REG.get("fonts") or []) if f.get("family") == family), {})


def font_file(G, family):
    """Path of the font file of a family (engine fonts dir where bulk.fonts installs, else the repo's vendored copy)."""
    fi = font_info(family)
    if not fi: return None
    dirs = [os.path.join(os.path.dirname(getattr(G, "FONT", "") or ""), ""), os.path.join(REPO, "fonts")]
    for d in dirs:
        p = os.path.join(d, fi["file"])
        if d and os.path.exists(p): return p
    return None


def _wtag(weight):
    w = WEIGHTS.get(weight) if isinstance(weight, str) else weight
    return f"\\b{int(w)}" if w else ""


def _font_tag(G, sp):
    f = sp.get("font") or "engine"
    if f == "engine": return _wtag(sp.get("weight")) if sp.get("weight") not in (None, "style") else ""
    if f in FONTS_OK:
        fi = font_info(f); w = sp.get("weight") if sp.get("weight") not in (None, "style") else fi.get("weight")
        return f"\\fn{fi.get('ass_family', f)}" + _wtag(w)
    MISSING_FONTS.add(f); return ""


def _text_w(G, txt, size):
    try: return float(G.text_w(txt, size))
    except Exception: return len(txt) * size * 0.55


def draw(cap, dur, hide=(), W=1080, emoji_png=None, style=None):
    G = _g(); name = style or cap.get("ucl_style"); sp = _style(name, cap); col = sp["colours"]
    y = cap.get("y", 760); hl = PALETTE.get(col.get("highlight") or "yellow", PALETTE["yellow"])
    keyc = PALETTE.get(col.get("key") or "red", PALETTE["red"]); txtc = PALETTE.get(col.get("text") or "white", PALETTE["white"])
    outc = PALETTE.get(col.get("outline") or "black", PALETTE["black"])
    key = {x.upper() for x in (cap.get("red") or [])}; lines, ems = [], []
    up = sp["case"] == "upper"; anim = sp["animation"]; mode = sp["highlight"]; fn = _font_tag(G, sp)
    emo_on = ((cap.get("ucl") or {}).get("emoji") or {}).get("enabled", False) and sp.get("emoji") != "none"
    emo_map = {str(k).upper(): v for k, v in (cap.get("emoji") or {}).items()}
    for p in _pages(cap, dur, sp):
        ks = _case([_clean(w["w"]) for w in p["ws"]], sp["case"])
        chars = len(" ".join(ks)); size = min(sp["size"], int(1150 * (1.0 if up else 1.25)) // max(1, chars))
        emo = None
        if emo_on and emoji_png:
            emo = next((emo_map[k.upper()] for k in ks if k.upper() in emo_map), None) or (pick_emoji(ks, limit=1) or [None])[0]
        if sp.get("box"):
            s, e = _clip_hide(p["s"] - 0.04, p["e"] - 0.04, hide)
            if e - s < 0.01: continue
            bx = sp["box"]; bc = PALETTE.get(bx.get("colour", "white"), PALETTE["white"]); al = bx.get("alpha", "&H00&")
            fad = "\\fad(60,0)" if anim == "fade" else ""
            lines.append(f"Dialogue: 2,{G.T(s)},{G.T(e)},CapBox,,0,0,0,,{{\\an5\\pos({W // 2},{y})\\fs{G.fs(size)}{fn}\\c{txtc}\\3c{bc}\\3a{al}\\bord{bx.get('pad', 16)}{fad}}}"
                         + G.esc(" ".join(ks)))
            if emo:
                eb = int(size * 1.1); tw = _text_w(G, " ".join(ks), size)
                ems.append({"png": emoji_png(emo), "x": int(W / 2 + tw / 2 + 24), "y": int(y - eb / 2), "size": eb, "t0": round(s, 3), "t1": round(e, 3)})
            continue
        for i, w in enumerate(p["ws"]):
            s = (p["s"] if i == 0 else w["s"]) - 0.04
            e = (p["ws"][i + 1]["s"] if i + 1 < len(p["ws"]) else p["e"]) - 0.04
            s, e = _clip_hide(s, e, hide)
            if e - s < 0.01: continue
            parts = []
            for j, k in enumerate(ks):
                on = (j <= i) if (mode == "fill" or anim == "karaoke") else (j == i and mode != "none")
                c = keyc if k.upper() in key else (hl if on and mode in ("word", "fill") else txtc)
                tag = f"{{\\c{c}}}"
                if mode == "box" and j == i: tag = f"{{\\c{txtc}\\3c{hl}\\bord{max(6, int(size * 0.16))}}}"
                if anim in ("pop", "karaoke") and sp.get("pop") and j == i:
                    a, b, ms = sp["pop"]
                    tag = tag[:-1] + f"\\fscx{a}\\fscy{a}\\t(0,{ms // 2},\\fscx{b}\\fscy{b})\\t({ms // 2},{ms},\\fscx100\\fscy100)}}"
                elif anim == "bounce" and j == i:
                    tag = tag[:-1] + "\\fscy100\\t(0,70,\\fscy124)\\t(70,150,\\fscy100)}"
                parts.append(tag + G.esc(k) + f"{{\\fscx100\\fscy100\\bord{sp['outline_px'] / 2:g}\\3c{outc}}}")
            fad = "\\fad(80,0)" if anim == "fade" and i == 0 else ""
            blur = f"\\blur{sp['shadow_blur']}" if sp.get("shadow_blur") else ""
            lines.append(f"Dialogue: 2,{G.T(s)},{G.T(e)},Cap,,0,0,0,,{{\\an5\\pos({W // 2},{y})\\fs{G.fs(size)}{fn}\\bord{sp['outline_px'] / 2:g}\\3c{outc}"
                         f"\\shad0\\yshad{sp.get('shadow_y', 0)}\\4c&H000000&\\4a&H40&{blur}{fad}}}{' '.join(parts)}")
            if emo:
                eb = int(size * 1.1); tw = _text_w(G, " ".join(ks), size)
                ems.append({"png": emoji_png(emo), "x": int(W / 2 + tw / 2 + 16), "y": int(y - eb / 2), "size": eb, "t0": round(s, 3), "t1": round(e, 3)})
    return lines, ems


def _header(G, W, H):
    return (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: Cap,{G.FAM},96,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,4,0,5,0,0,0,1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")


BOX_STYLE = "Style: CapBox,{fam},60,&H00000000,&H00000000,&H00FFFFFF,&H00000000,0,0,0,0,100,100,0,0,3,16,0,5,0,0,0,1\n"


EMOJI_RX = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")
TITLE_EMOJI_SPACES = 5          # \\h per emoji reserved at the end of the last line, so the card also holds the emoji
DEFAULT_TITLE_STYLE = {"font": "Montserrat Bold", "weight": "bold", "size": 52, "size_3_lines": 46, "case": "sentence", "max_width_px": 880,
                       "colours": {"text": "white", "box": "ink", "stroke": "black", "highlight": "yellow"}, "background": "card",
                       "box_alpha": "&H1A&", "radius": 24, "pad_x": 30, "pad_y": 18, "stroke_px": 0,
                       "shadow": {"y": 0, "blur": 0, "alpha": "&H80&"}, "highlight_words": "none"}


def title_style(g):
    """Registry title style (g['style'], spec title.style) merged with the spec's title overrides (g['ucl'], set by
    bulk/spec_apply.py). Old plans without a style get the default clean card (never the caption font)."""
    ts = _REG.get("title_styles") or {}
    st = dict(DEFAULT_TITLE_STYLE, **(ts.get(g.get("style") or "") or ts.get("clean_card") or {}))
    st["colours"] = dict(DEFAULT_TITLE_STYLE["colours"], **(st.get("colours") or {}))
    o = g.get("ucl") or {}
    for k in ("font", "weight", "background", "case"):
        if o.get(k) not in (None, "", "style"): st[k] = o[k]
    if o.get("size"): st["size"] = o["size"]; st["size_3_lines"] = int(o["size"] * 0.88)
    if o.get("stroke_px") not in (None, -1): st["stroke_px"] = o["stroke_px"]
    for ck, v in (o.get("colour") or {}).items():
        if v not in (None, "style"): st["colours"][ck] = v
    hl = o.get("highlight") or {}
    if hl.get("words") not in (None, "style"): st["highlight_words"] = hl["words"]
    if hl.get("colour") not in (None, "style"): st["colours"]["highlight"] = hl["colour"]
    return st


def _metric_ratio(path):
    """(usWinAscent + usWinDescent) / unitsPerEm of a TrueType file: libass sizes a font by its OS/2 win ascent + descent
    (same as gfx_ass._metrics), our sizes are em (css) px. Read with struct (no fontTools on the path). Montserrat Bold: 1.562
    (checked 2026-12-23: \\fs100 renders 967 px of ink where the em-100 width is 1517 px)."""
    import struct
    try:
        with open(path, "rb") as f: b = f.read()
        n = struct.unpack(">H", b[4:6])[0]; tab = {}
        for i in range(n):
            tag, _, off, ln = struct.unpack(">4sIII", b[12 + 16 * i: 28 + 16 * i]); tab[tag] = off
        upm = struct.unpack(">H", b[tab[b"head"] + 18: tab[b"head"] + 20])[0]
        wa, wd = struct.unpack(">HH", b[tab[b"OS/2"] + 74: tab[b"OS/2"] + 78])
        return (wa + wd) / float(upm)
    except Exception:
        try:
            from PIL import ImageFont
            a, d = ImageFont.truetype(path, 100).getmetrics(); return (a + d) / 100.0
        except Exception: return 1.2


def _measure(G, path, txt, size):
    if path:
        try:
            from PIL import ImageFont
            return float(ImageFont.truetype(path, int(size)).getlength(txt))
        except Exception: pass
    return len(txt) * size * 0.56


def _title_font(G, st):
    """-> (ass override tag for font + weight, font file for measuring, family used). A title font that is not installed
    falls back to DejaVu Sans bold (system), never to the caption font; the miss is reported (spec_unhonoured)."""
    f = st.get("font") or "engine"; w = st.get("weight")
    if f == "engine": return _wtag(w), getattr(G, "FONT", None), getattr(G, "FAM", "engine")
    if f in FONTS_OK:
        fi = font_info(f); fam = fi.get("ass_family", f)
        return f"\\fn{fam}" + _wtag(w if w not in (None, "style") else fi.get("weight")), font_file(G, f), f
    MISSING_FONTS.add(f)
    return f"\\fn{FALLBACK_FAMILY}\\b1", None, FALLBACK_FAMILY


def _title_lines(g, G=None, st=None, path=None):
    """-> (lines, css size, emoji list). Lines wrap by measured width (style max_width_px minus padding); emoji leave the
    text (libass has no colour-emoji font) and go to g['emoji']."""
    st = st or title_style(g)
    found = [m.group(0) for m in re.finditer(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]\uFE0F?", g["text"])]
    txt = EMOJI_RX.sub("", g["text"]).strip(); emo = list(g.get("emoji") or []) or found
    maxl = int(g.get("max_lines", 2)); maxw = int(st.get("max_width_px", 880)) - 2 * int(st.get("pad_x", 0))
    for size in (int(st["size"]), int(st.get("size_3_lines", st["size"] * 0.88)), int(st["size"] * 0.78)):
        words, ln, cur = txt.split(), [], ""
        for w in words:
            nxt = (cur + " " + w).strip()
            if cur and _measure(G, path, nxt, size) > maxw: ln.append(cur); cur = w
            else: cur = nxt
        ln.append(cur)
        if len(ln) <= maxl: break
    if len(ln) > maxl:                                       # still too long: last line ends with an ellipsis, never overflows
        ln = ln[:maxl]; last = ln[-1]
        while last and _measure(G, path, last + "\u2026", size) > maxw: last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
        ln[-1] = last + "\u2026"
    return ln, size, emo[:2]


def _hl_words(txt, mode):
    if mode == "numbers": return {w for w in txt.split() if re.search(r"\d", w)}
    if mode == "concrete": return {w for w in txt.split() if re.search(r"\d", w) or (w[:1].isupper() and txt.split().index(w) > 0) or re.match(r"^[a-z]+[A-Z]", w)}
    return set()


def _rounded(w, h, r):
    r = max(0, min(int(r), int(h // 2), int(w // 2))); w, h = int(w), int(h)
    if not r: return f"m 0 0 l {w} 0 l {w} {h} l 0 {h}"
    return (f"m {r} 0 l {w - r} 0 b {w} 0 {w} 0 {w} {r} l {w} {h - r} b {w} {h} {w} {h} {w - r} {h} "
            f"l {r} {h} b 0 {h} 0 {h} 0 {h - r} l 0 {r} b 0 0 0 0 {r} 0")


LINE_SPACING = 1.22     # title line pitch in em: each line is its own ASS event (libass would use the font's full win height)


def title_geometry(g, G, W=1080):
    """-> dict(lines, size, emoji, box [x0, y0, w, h], cx, cy, style, font tag, path) of one title graphic."""
    st = title_style(g); tag, path, fam = _title_font(G, st)
    emo_on = bool(g.get("emoji") and g.get("emoji_on"))
    if emo_on: st = dict(st, max_width_px=int(st.get("max_width_px", 880)) - int(st["size"] * 1.2 * len(g["emoji"][:2])))   # room for the emoji
    ln, size, emo = _title_lines(g, G, st, path)
    if emo and g.get("emoji_on"): ln[-1] = ln[-1] + "\\h" * (TITLE_EMOJI_SPACES * len(emo))
    ratio = _metric_ratio(path) if path else 1.2
    lh = size * LINE_SPACING; tw = max(_measure(G, path, x.replace("\\h", " "), size) for x in ln)
    tw = min(tw, W - 40 - 2 * int(st.get("pad_x", 0)))
    bw = tw + 2 * int(st.get("pad_x", 0)); bh = len(ln) * lh + 2 * int(st.get("pad_y", 0))
    if g.get("yc") is not None: cy = int(g["yc"])
    else: cy = int(g.get("y", 760) - 8 - bh / 2)                # old rule: box bottom at y - 8
    return {"lines": ln, "size": size, "emoji": emo, "box": [int(W / 2 - bw / 2), int(cy - bh / 2), int(bw), int(bh)], "cx": W // 2, "cy": cy,
            "style": st, "tag": tag, "path": path, "family": fam, "lh": lh, "ratio": ratio}


def title_box(g, G, W=1080):
    """{id:title_box, text, t0, t1, y | yc, style?, ucl?, emoji?, max_lines?}: whole-clip hook title in its OWN style
    (title_styles; default clean_card = Montserrat Bold, sentence case, white on a dark rounded card), never the caption
    font. yc = centre y from bulk/placement.py; else the old rule (box bottom at y - 8). Card = ASS vector drawing
    (rounded rect) on layer 3, text on layer 4; shadow / outline backgrounds draw no card."""
    m = title_geometry(g, G, W); st = m["style"]; col = st["colours"]; P = PALETTE
    txtc = P.get(col.get("text"), P["white"]); boxc = P.get(col.get("box"), P.get("black")); strokec = P.get(col.get("stroke"), P["black"])
    hlc = P.get(col.get("highlight"), P["yellow"]); bg = st.get("background", "card")
    t0, t1 = G.T(g["t0"]), G.T(g["t1"]); out = []
    x0, y0, bw, bh = m["box"]
    if bg == "card":
        out.append(f"Dialogue: 3,{t0},{t1},Cap,,0,0,0,,{{\\an7\\pos({x0},{y0})\\p1\\bord0\\shad0\\c{boxc}\\1a{st.get('box_alpha', '&H00&')}}}"
                   + _rounded(bw, bh, st.get("radius", 20)) + "{\\p0}")
    sh = st.get("shadow") or {}
    stroke = int(st.get("stroke_px", 0)); blur = sh.get("blur", 0)
    if bg == "shadow": fx = f"\\bord{max(1, stroke) / 2:g}\\3c{strokec}\\shad{sh.get('y', 4)}\\4c&H000000&\\4a{sh.get('alpha', '&H50&')}\\blur{blur or 4}"
    elif bg == "outline": fx = f"\\bord{max(2, stroke) / 2:g}\\3c{strokec}\\shad0"
    else: fx = (f"\\bord{stroke / 2:g}\\3c{strokec}" if stroke else "\\bord0") + "\\shad0"
    hw = _hl_words(" ".join(m["lines"]), st.get("highlight_words", "none"))
    def esc_line(x):
        parts = []
        for w in x.split(" "):
            e = G.esc(w).replace("\\\\h", "\\h")
            parts.append(f"{{\\c{hlc}}}{e}{{\\c{txtc}}}" if w in hw else e)
        return " ".join(parts)
    n = len(m["lines"])
    for i, x in enumerate(m["lines"]):                    # one event per line at a fixed pitch (lh), centred on the card
        y = int(round(m["cy"] + (i - (n - 1) / 2) * m["lh"]))
        out.append(f"Dialogue: 4,{t0},{t1},Cap,,0,0,0,,{{\\an5\\pos({m['cx']},{y})\\fs{round(m['size'] * m['ratio'], 1)}{m['tag']}\\c{txtc}{fx}\\q2}}"
                   + esc_line(x))
    return out


def title_emoji(g, G, W=1080, emoji_png=None):
    """Overlays [{png, x, y, size, t0, t1}] for the title's emoji, placed in the reserved space of the last line."""
    m = title_geometry(g, G, W); ln, size, emo = m["lines"], m["size"], m["emoji"]
    if not (emo and g.get("emoji_on") and emoji_png): return []
    last = ln[-1].replace("\\h", ""); sp = _measure(G, m["path"], " ", size) or size * 0.28
    tw = _measure(G, m["path"], last, size) + sp * TITLE_EMOJI_SPACES * len(emo)
    eb = int(size * 1.15); n = len(ln); cy = m["cy"] + (n - 1) * m["lh"] / 2
    x = W / 2 + tw / 2 - sp * TITLE_EMOJI_SPACES * len(emo) + sp * 0.5
    return [{"png": emoji_png(e), "x": int(x + k * sp * TITLE_EMOJI_SPACES), "y": int(cy - eb / 2), "size": eb, "t0": g["t0"], "t1": g["t1"]}
            for k, e in enumerate(emo)]


def quote_line(g, G, W=1080):
    return [f"Dialogue: 3,{G.T(g['t0'])},{G.T(g['t1'])},Cap,,0,0,0,,{{\\an8\\pos({W // 2},{g.get('y', 770) + 6})\\fs{G.fs(40)}\\bord2\\3c&H000000&\\shad0}}" + G.esc('"' + g["text"] + '"')]


def number_pop(g, G, W=1080):
    col = PALETTE["green"] if not str(g["text"]).startswith("-") else PALETTE["red"]
    t0 = g["t0"]; t1 = g.get("t1", t0 + 1.5)
    return [f"Dialogue: 4,{G.T(t0)},{G.T(t1)},Cap,,0,0,0,,{{\\an5\\pos({W // 2},{g.get('y', 1400)})\\fs{G.fs(130)}\\c{col}\\bord5\\3c&H000000&\\shad0"
            f"\\fscx60\\fscy60\\t(0,60,\\fscx115\\fscy115)\\t(60,120,\\fscx100\\fscy100)\\fad(0,150)}}" + G.esc(str(g["text"]))]


GRAPHICS = {"title_box": title_box, "quote_line": quote_line, "number_pop": number_pop}
GRAPHIC_OVERLAYS = {"title_box": title_emoji}


def _engine_emoji_png():
    try:
        import emoji as EM
        return EM.png
    except Exception:
        return None


def install(G):
    """Patch gfx_ass so plans with captions.ucl_style use these styles; seam_highlight plans are untouched."""
    if getattr(G, "_ucl_styles", False): return
    oc, oq, ob = G.captions, G.caption_cues, G.build
    def captions(cap, dur, hide=(), W=1080, emoji_png=None):
        if cap.get("ucl_style") in SPEC: return draw(cap, dur, hide, W, emoji_png)
        return oc(cap, dur, hide, W, emoji_png)
    def caption_cues(cap, dur, hide=()):
        if cap.get("ucl_style") in SPEC: return cues(cap, dur, hide)
        return oq(cap, dur, hide)
    def build(plan, path, W=1080, H=1920):
        extra = [x for g in plan.get("graphics", []) if g.get("id") in GRAPHICS for x in GRAPHICS[g["id"]](g, G, W)]
        epng = None; ours = []
        for g in plan.get("graphics", []):
            if g.get("id") in GRAPHIC_OVERLAYS and g.get("emoji_on"):
                epng = epng or _engine_emoji_png()
                if epng: ours += GRAPHIC_OVERLAYS[g["id"]](g, G, W, epng)
        r = ob(plan, path, W, H)
        if ours: r = (r[0], list(r[1] or []) + ours)
        if extra and not r[0]:          # only our graphics: let the engine write the header with an empty caption list
            r = (path, r[1]); open(path, "w").write(_header(G, W, H))
        if r[0] and extra: open(r[0], "a").write("\n".join(extra) + "\n")
        cst = SPEC.get((plan.get("captions") or {}).get("ucl_style")) or {}
        if r[0] and (extra or cst.get("box")):
            t = open(r[0]).read()
            if "Style: CapBox" not in t:
                t = t.replace("\n\n[Events]", "\n" + BOX_STYLE.format(fam=G.FAM).rstrip("\n") + "\n\n[Events]", 1); open(r[0], "w").write(t)
        return r
    G.captions, G.caption_cues, G.build, G._ucl_styles = captions, caption_cues, build, True
