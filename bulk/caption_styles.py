"""Universal caption style presets (any creator). Drawn through the engine's gfx_ass helpers (libass, same pass).
seam_highlight stays the engine default and is drawn by gfx_ass itself; the styles here are selected by
plan.captions.ucl_style (set by bulk/render_bridge.py from preset captions.style) and never change seam_highlight.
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
import re

PALETTE = {"yellow": "&H00E6FF&", "green": "&H3CF55A&", "red": "&H3B2EFF&", "white": "&HFFFFFF&", "black": "&H000000&", "cyan": "&HFFE600&"}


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


SPEC = {
    "karaoke_pop": {"max_words": 3, "max_chars": 14, "caps": True, "size": 118, "hl": "yellow", "pop": (80, 112, 120), "stroke": 16},
    "boxed": {"max_words": 5, "max_chars": 24, "caps": False, "size": 72, "hl": None, "pop": None, "box": True, "stroke": 0},
}
STYLES = tuple(SPEC)


def _pages(cap, dur, sp):
    G = _g()
    return paginate(G.fix_words(cap["words"]), dur, sp["max_words"], sp["max_chars"])


def cues(cap, dur, hide=(), style=None):
    sp = SPEC[style or cap.get("ucl_style")]; out = []
    for p in _pages(cap, dur, sp):
        s, e = _clip_hide(p["s"] - 0.04, p["e"] - 0.04, hide)
        if e - s < 0.05: continue
        out.append({"s": round(s, 3), "e": round(e, 3), "text": " ".join(_clean(w["w"]) for w in p["ws"])})
    return out


def draw(cap, dur, hide=(), W=1080, emoji_png=None, style=None):
    G = _g(); name = style or cap.get("ucl_style"); sp = SPEC[name]
    y = cap.get("y", 760); hl = PALETTE.get(cap.get("highlight") or sp["hl"] or "white")
    key = {x.upper() for x in (cap.get("red") or [])}; lines = []
    for p in _pages(cap, dur, sp):
        ks = [_clean(w["w"]) for w in p["ws"]]; ks = [k.upper() for k in ks] if sp["caps"] else ks
        chars = len(" ".join(ks)); size = min(sp["size"], int(1150 * (1.0 if sp["caps"] else 1.25)) // max(1, chars))
        if sp.get("box"):
            s, e = _clip_hide(p["s"] - 0.04, p["e"] - 0.04, hide)
            if e - s < 0.01: continue
            lines.append(f"Dialogue: 2,{G.T(s)},{G.T(e)},CapBox,,0,0,0,,{{\\an5\\pos({W // 2},{y})\\fs{G.fs(size)}\\fad(60,0)}}{G.esc(' '.join(ks))}")
            continue
        for i, w in enumerate(p["ws"]):
            s = (p["s"] if i == 0 else w["s"]) - 0.04
            e = (p["ws"][i + 1]["s"] if i + 1 < len(p["ws"]) else p["e"]) - 0.04
            s, e = _clip_hide(s, e, hide)
            if e - s < 0.01: continue
            parts = []
            for j, k in enumerate(ks):
                on = (j <= i) if sp.get("fill") else (j == i)
                col = PALETTE["red"] if k.upper() in key else (hl if on else PALETTE["white"])
                tag = f"{{\\c{col}}}"
                if sp["pop"] and j == i:
                    a, b, ms = sp["pop"]
                    tag = f"{{\\c{col}\\fscx{a}\\fscy{a}\\t(0,{ms // 2},\\fscx{b}\\fscy{b})\\t({ms // 2},{ms},\\fscx100\\fscy100)}}"
                parts.append(tag + G.esc(k) + "{\\fscx100\\fscy100}")
            lines.append(f"Dialogue: 2,{G.T(s)},{G.T(e)},Cap,,0,0,0,,{{\\an5\\pos({W // 2},{y})\\fs{G.fs(size)}\\bord{sp['stroke'] / 2:g}\\3c&H000000&\\shad0\\yshad6\\4c&H000000&\\4a&H40&}}{' '.join(parts)}")
    return lines, []


def _header(G, W, H):
    return (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: Cap,{G.FAM},96,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,4,0,5,0,0,0,1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")


BOX_STYLE = "Style: CapBox,{fam},60,&H00000000,&H00000000,&H00FFFFFF,&H00000000,0,0,0,0,100,100,0,0,3,16,0,5,0,0,0,1\n"


def title_box(g, G, W=1080):
    """{id:title_box, text, t0, t1, y}: persistent hook title (white box, black text), max 2 lines of ~26 chars."""
    import re as _re
    txt = _re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", g["text"]).strip()     # libass has no colour-emoji font
    words, ln, cur = txt.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > 26 and cur: ln.append(cur); cur = w
        else: cur = (cur + " " + w).strip()
    ln.append(cur); size = 58 if len(ln) <= 2 else 50
    return [f"Dialogue: 3,{G.T(g['t0'])},{G.T(g['t1'])},CapBox,,0,0,0,,{{\\an2\\pos({W // 2},{g.get('y', 760) - 8})\\fs{G.fs(size)}}}" + "\\N".join(G.esc(x) for x in ln[:3])]


def quote_line(g, G, W=1080):
    return [f"Dialogue: 3,{G.T(g['t0'])},{G.T(g['t1'])},Cap,,0,0,0,,{{\\an8\\pos({W // 2},{g.get('y', 770) + 6})\\fs{G.fs(40)}\\bord2\\3c&H000000&\\shad0}}" + G.esc('"' + g["text"] + '"')]


def number_pop(g, G, W=1080):
    col = PALETTE["green"] if not str(g["text"]).startswith("-") else PALETTE["red"]
    t0 = g["t0"]; t1 = g.get("t1", t0 + 1.5)
    return [f"Dialogue: 4,{G.T(t0)},{G.T(t1)},Cap,,0,0,0,,{{\\an5\\pos({W // 2},{g.get('y', 1400)})\\fs{G.fs(130)}\\c{col}\\bord5\\3c&H000000&\\shad0"
            f"\\fscx60\\fscy60\\t(0,60,\\fscx115\\fscy115)\\t(60,120,\\fscx100\\fscy100)\\fad(0,150)}}" + G.esc(str(g["text"]))]


GRAPHICS = {"title_box": title_box, "quote_line": quote_line, "number_pop": number_pop}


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
        r = ob(plan, path, W, H)
        if extra and not r[0]:          # only our graphics: let the engine write the header with an empty caption list
            r = (path, r[1]); open(path, "w").write(_header(G, W, H))
        if r[0] and extra: open(r[0], "a").write("\n".join(extra) + "\n")
        if r[0] and (extra or (plan.get("captions") or {}).get("ucl_style") == "boxed"):
            t = open(r[0]).read()
            if "Style: CapBox" not in t:
                t = t.replace("\n\n[Events]", "\n" + BOX_STYLE.format(fam=G.FAM).rstrip("\n") + "\n\n[Events]", 1); open(r[0], "w").write(t)
        return r
    G.captions, G.caption_cues, G.build, G._ucl_styles = captions, caption_cues, build, True
