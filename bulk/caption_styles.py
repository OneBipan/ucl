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
    return {"caption_styles": {k: strip(v) for k, v in cs["styles"].items()}, "title_styles": {k: strip(v) for k, v in cs.get("title_styles", {}).items()},
            "palette": cs["palette"], "emoji_map": em["keywords"]}


def configure(registry=None, fonts_ok=None):
    """Use the resolved spec's registry (styles, palette, emoji map) and the installed font list."""
    global SPEC, STYLES, PALETTE
    _REG.clear(); _REG.update(_default_registry())
    if registry: _REG.update({k: v for k, v in registry.items() if k in ("caption_styles", "title_styles", "palette", "emoji_map") and v})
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
    cols = dict(sp.get("colours") or {})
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


def _font_tag(G, sp):
    f = sp.get("font") or "engine"
    if f == "engine": return ""
    if f in FONTS_OK: return f"\\fn{f}"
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
TITLE_EMOJI_SPACES = 5          # \h per emoji reserved at the end of the last line, so the white box also holds the emoji


def _title_lines(g):
    """-> (lines, css size, emoji list). Emoji leave the text (libass has no colour-emoji font) and go to g['emoji']."""
    found = [m.group(0) for m in re.finditer(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]\uFE0F?", g["text"])]
    txt = EMOJI_RX.sub("", g["text"]).strip(); emo = list(g.get("emoji") or []) or found
    words, ln, cur = txt.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > 26 and cur: ln.append(cur); cur = w
        else: cur = (cur + " " + w).strip()
    ln.append(cur); ln = ln[:g.get("max_lines", 3)]; size = 58 if len(ln) <= 2 else 50
    return ln, size, emo[:2]


def title_box(g, G, W=1080):
    """{id:title_box, text, t0, t1, y | yc, emoji?, max_lines?}: persistent hook title (white box, black text), lines of ~26
    chars. yc = centre y from bulk/placement.py; else the old rule (box bottom at y - 8). Emoji (g['emoji_on']) are drawn as
    PNG overlays by title_emoji() over spaces reserved at the end of the last line."""
    ln, size, emo = _title_lines(g)
    if emo and g.get("emoji_on"): ln[-1] = ln[-1] + "\\h" * (TITLE_EMOJI_SPACES * len(emo))
    pos = f"\\an5\\pos({W // 2},{int(g['yc'])})" if g.get("yc") is not None else f"\\an2\\pos({W // 2},{g.get('y', 760) - 8})"
    return [f"Dialogue: 3,{G.T(g['t0'])},{G.T(g['t1'])},CapBox,,0,0,0,,{{{pos}\\fs{G.fs(size)}}}" + "\\N".join(G.esc(x).replace("\\\\h", "\\h") for x in ln)]


def title_emoji(g, G, W=1080, emoji_png=None):
    """Overlays [{png, x, y, size, t0, t1}] for the title's emoji, placed in the reserved space of the last line."""
    ln, size, emo = _title_lines(g)
    if not (emo and g.get("emoji_on") and emoji_png): return []
    last = ln[-1]; sp = _text_w(G, " ", size) or size * 0.28; tw = _text_w(G, last, size) + sp * TITLE_EMOJI_SPACES * len(emo)
    lh = size * 1.25; eb = int(size * 1.15); n = len(ln)
    cy = (g["yc"] + (n - 1) * lh / 2) if g.get("yc") is not None else (g.get("y", 760) - 8 - 16 - lh / 2)
    x = W / 2 + tw / 2 - sp * TITLE_EMOJI_SPACES * len(emo) + sp * 0.5
    out = []
    for k, e in enumerate(emo):
        out.append({"png": emoji_png(e), "x": int(x + k * sp * TITLE_EMOJI_SPACES), "y": int(cy - eb / 2), "size": eb, "t0": g["t0"], "t1": g["t1"]})
    return out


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
