"""Text layer of the repo renderer (render.engine=repo): one ASS file (libass, same ffmpeg pass) for the hook title, speech
captions and the text graphics, at the positions the plan / EDL carry (the same positions the engine path draws today).

Written for UCL from the plan contract (docs/EDL.md), not copied from the engine:
  * Metrics: libass sizes a font by OS/2 winAscent + winDescent, CSS sizes by the em, so a CSS px size is drawn as
    \\fs = size * (winAscent + winDescent) / unitsPerEm of the caption font (TextMetrics.fs).
  * seam_highlight (the engine's default caption look): pages of <= 3 words / <= 14 chars, a page breaks at a pause
    > 0.3 s or punctuation, upper case, the spoken word yellow, key words red, 18 px black stroke, 8 px drop shadow, size
    min(130, 1150 // characters), optional dark rounded plate behind the page; one emoji PNG per page beside the text.
  * seam_basic (the engine's ffmpeg caption style): 3-word pages, upper case, spoken word yellow.
  * headline: white rounded card, black bold lines, fade 150 / 200 ms (old plans; spec_apply turns it into title_box).
  * title_box / quote_line / number_pop / the 22 data-driven caption styles: bulk/caption_styles.py (repo code), with
    TextMetrics standing in for the engine's metrics module.
Stdlib only; Pillow is used for text widths when it is importable (runner engine venv), else a width estimate."""
import os, re

from .. import caption_styles as CS

YEL, RED, WHITE, BLACK = "&H00E6FF&", "&H3B2EFF&", "&HFFFFFF&", "&H000000&"      # ASS colours are BGR
ENGINE_FONT_FILE, ENGINE_FAMILY = "theboldfont.ttf", "The Bold Font"
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FALLBACK_FONT = os.path.join(REPO, "fonts", "Anton-Regular.ttf")           # only for measuring when no engine font exists
GLUE = re.compile(r"^(.*[A-Za-z'])([$\u20ac\u00a3#@])(\S+)$")


class TextMetrics:
    """What caption_styles needs from a metrics module: FONT, FAM, fs, text_w, T, esc, fix_words."""

    def __init__(self, fonts_dir=None):
        p = os.path.join(fonts_dir, ENGINE_FONT_FILE) if fonts_dir else ""
        self.FONT = p if p and os.path.exists(p) else (FALLBACK_FONT if os.path.exists(FALLBACK_FONT) else "")
        self.FAM = ENGINE_FAMILY
        self.engine_font = bool(p and os.path.exists(p))
        self._r = None

    def ratio(self):
        """(winAscent + winDescent) / em of the caption font, measured in the same order the engine does (fontTools,
        else Pillow ascent + descent, else the struct reader), so both renderers size text alike on any machine."""
        if self._r is None:
            self._r = 1.2
            if self.FONT:
                try:
                    from fontTools.ttLib import TTFont
                    f = TTFont(self.FONT); o = f["OS/2"]; self._r = (o.usWinAscent + o.usWinDescent) / f["head"].unitsPerEm
                except Exception:
                    try:
                        from PIL import ImageFont
                        a, d = ImageFont.truetype(self.FONT, 100).getmetrics(); self._r = (a + d) / 100
                    except Exception: self._r = CS._metric_ratio(self.FONT)
        return self._r

    def fs(self, css_px): return round(css_px * self.ratio(), 1)

    def text_w(self, txt, css_px, font=None):
        try:
            from PIL import ImageFont
            return float(ImageFont.truetype(font or self.FONT, int(css_px)).getlength(txt))
        except Exception:
            return len(txt) * css_px * 0.58

    @staticmethod
    def T(t):
        t = max(0.0, float(t))
        return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"

    @staticmethod
    def esc(s): return str(s).replace("\\", "\\\\").replace("{", "(").replace("}", ")")

    @staticmethod
    def fix_words(words):
        """ASR glues a currency sign to the previous word ('make$53,000'): split it, time shared by characters."""
        out = []
        for w in words:
            m = GLUE.match(w["w"])
            if not m: out.append(w); continue
            a, b = m.group(1), m.group(2) + m.group(3)
            mid = round(w["s"] + (w["e"] - w["s"]) * len(a) / (len(a) + len(b)), 3)
            out += [dict(w, w=a, e=mid), dict(w, w=b, s=mid)]
        return out


def _clean(w): return re.sub(r"[.,?!]+$", "", w)


def seam_pages(words, dur):
    """seam_highlight paging (<= 3 words, <= 14 chars, break at a > 0.3 s pause or punctuation); a page ends at the next
    page's first word, at most 0.5 s after its own last word."""
    out, cur = [], []
    for i, w in enumerate(words):
        cur.append(w); nx = words[i + 1] if i + 1 < len(words) else None
        n_after = len(" ".join(x["w"] for x in cur)) + 1 + len(nx["w"]) if nx else 99
        if len(cur) >= 3 or n_after > 14 or not nx or nx["s"] - w["e"] > 0.3 or re.search(r"[.?!,]$", w["w"]):
            out.append({"ws": cur, "s": cur[0]["s"], "e": nx["s"] if nx else dur}); cur = []
    for p in out: p["e"] = min(p["e"], p["ws"][-1]["e"] + 0.5, dur)
    return out


def _hidden(s, e, hide):
    for h0, h1 in hide:
        if s < h1 and e > h0: e = min(e, h0) if s < h0 else s
    return s, e


def rounded_rect(w, h, r):
    """ASS vector path of a rounded rectangle at 0,0 (cubic corners)."""
    k = 0.5523 * r
    return (f"m {r} 0 l {w - r} 0 b {w - r + k:.4f} 0 {w} {r - k:.4f} {w} {r} l {w} {h - r} b {w} {h - r + k:.4f} {w - r + k:.4f} {h} {w - r} {h} "
            f"l {r} {h} b {r - k:.4f} {h} 0 {h - r + k:.4f} 0 {h - r} l 0 {r} b 0 {r - k:.4f} {r - k:.4f} 0 {r} 0")


def seam_cues(cap, dur, M, hide=()):
    """Verification cues of seam_highlight: one per page as drawn (text without emoji)."""
    out = []
    for p in seam_pages(M.fix_words(cap["words"]), dur):
        s, e = _hidden(p["s"] - 0.04, p["e"] - 0.04, hide)
        if e - s < 0.05: continue
        out.append({"s": round(s, 3), "e": round(e, 3), "text": " ".join(_clean(w["w"]) for w in p["ws"])})
    return out


def seam_highlight(cap, dur, M, W=1080, hide=(), emoji_png=None, emoji_box=1.0):
    """-> (dialogue lines, emoji overlays) for the engine-default caption look."""
    lines, ems = [], []
    y = int(cap.get("y", 760)); red = {x.upper() for x in (cap.get("red") or [])}; emap = cap.get("emoji") or {}
    for p in seam_pages(M.fix_words(cap["words"]), dur):
        ks = [_clean(w["w"]) for w in p["ws"]]
        ek = next((k.upper() for k in ks if k.upper() in emap), None); emo = emap.get(ek) if ek else None
        size = min(130, 1150 // max(1, len(" ".join(ks)) + (2 if emo else 0)))
        tw = M.text_w(" ".join(k.upper() for k in ks), size); eb = int(round(int(size * 0.9) * emoji_box))
        x = W / 2 - ((eb + 8) / 2 if emo else 0)
        for i, w in enumerate(p["ws"]):
            s = (p["s"] if i == 0 else w["s"]) - 0.04
            e = (p["ws"][i + 1]["s"] if i + 1 < len(p["ws"]) else p["e"]) - 0.04
            s, e = _hidden(s, e, hide)
            if e - s < 0.01: continue
            txt = " ".join(f"{{\\c{RED if k.upper() in red else (YEL if j == i else WHITE)}}}{M.esc(k.upper())}" for j, k in enumerate(ks))
            lines.append(f"Dialogue: 2,{M.T(s)},{M.T(e)},Cap,,0,0,0,,{{\\an5\\pos({x:.0f},{y})\\fs{M.fs(size)}\\bord9\\3c{BLACK}\\shad0\\xshad0"
                         f"\\yshad8\\4c{BLACK}\\4a&H0D&}}{txt}")
            if emo and emoji_png:
                ems.append({"png": emoji_png(emo), "x": int(x + tw / 2 + 8), "y": int(y - eb / 2), "size": eb, "t0": round(s, 3), "t1": round(e, 3)})
        if cap.get("plate") and p["ws"]:
            pw = int(min(W - 30, tw + (eb + 8 if emo else 0) + 80)); ph = int(size * 1.35)
            lines.append(f"Dialogue: 1,{M.T(p['s'] - 0.04)},{M.T(p['e'] - 0.04)},Box,,0,0,0,,{{\\an7\\pos({(W - pw) // 2},{y - ph // 2})\\1c{BLACK}"
                         f"\\1a&H38&\\bord0\\shad0\\p1}}{rounded_rect(pw, ph, 26)}{{\\p0}}")
    return lines, ems


def seam_basic(cap, M, W=1080):
    """-> dialogue lines: 3-word pages, upper case, spoken word yellow (+ optional plate)."""
    y = int(cap.get("y", 760)); fs = cap.get("size", 96); ws = cap["words"]; out = []
    pages = [ws[i:i + 3] for i in range(0, len(ws), 3)]
    for k, pg in enumerate(pages):
        end = pages[k + 1][0]["s"] if k + 1 < len(pages) else pg[-1]["e"] + 0.3
        for i, cw in enumerate(pg):
            e = pg[i + 1]["s"] if i + 1 < len(pg) else end
            txt = " ".join(("{\\c&H00D4FF&}" + x["w"].upper() + "{\\c&HFFFFFF&}") if x is cw else x["w"].upper() for x in pg)
            out.append(f"Dialogue: 1,{M.T(cw['s'])},{M.T(max(e, cw['s'] + 0.05))},Basic,,0,0,0,,{{\\pos({W // 2},{y})}}{txt}")
        if cap.get("plate"):
            pw = min(W - 40, int(len(" ".join(x["w"] for x in pg)) * fs * 0.62) + 70); ph = int(fs * 1.3)
            out.append(f"Dialogue: 0,{M.T(pg[0]['s'])},{M.T(max(end, pg[0]['s'] + 0.05))},Basic,,0,0,0,,{{\\an7\\pos({(W - pw) // 2},{y - ph // 2})"
                       f"\\bord0\\shad0\\1c&H000000&\\1a&H38&\\p1}}m 0 0 l {pw} 0 {pw} {ph} 0 {ph}{{\\p0}}")
    return out


def basic_cues(cap):
    ws = [w for w in cap.get("words") or [] if w.get("e", 0) > w.get("s", 0)]
    pages = [ws[i:i + 3] for i in range(0, len(ws), 3)]
    return [{"s": pg[0]["s"], "e": (pages[k + 1][0]["s"] if k + 1 < len(pages) else pg[-1]["e"] + 0.3), "text": " ".join(w["w"] for w in pg)}
            for k, pg in enumerate(pages)]


def headline(g, M):
    p = g.get("params") or {}; size = p.get("size", 60); ls = [x for x in p.get("lines", []) if x][:2]
    if not ls: return []
    pad, gap = 34, 10; lh = size + gap
    w = int(max(M.text_w(x, size) for x in ls) + 2 * pad); h = int(len(ls) * lh - gap + 44)
    x0 = int(540 - w / 2); y0 = int(p.get("y", 250)); fad = "\\fad(150,200)"; t0, t1 = M.T(g["t0"]), M.T(g["t1"])
    out = [f"Dialogue: 1,{t0},{t1},Box,,0,0,0,,{{{fad}\\an7\\pos({x0 + 4},{y0 + 6})\\bord0\\shad0\\1c{BLACK}\\1a&H66&\\p1}}{rounded_rect(w, h, 22)}{{\\p0}}",
           f"Dialogue: 2,{t0},{t1},Box,,0,0,0,,{{{fad}\\an7\\pos({x0},{y0})\\bord0\\shad0\\1c{p.get('bg', WHITE)}\\1a&H00&\\p1}}{rounded_rect(w, h, 22)}{{\\p0}}"]
    for i, x in enumerate(ls):
        out.append(f"Dialogue: 3,{t0},{t1},Cap,,0,0,0,,{{{fad}\\an5\\pos(540,{y0 + 22 + i * lh + size / 2:.0f})\\fs{M.fs(size)}\\bord0\\shad0\\b1"
                   f"\\c{p.get('fg', BLACK)}}}{M.esc(x)}")
    return out


TEXT_GRAPHICS = {"title_box", "quote_line", "number_pop", "headline", "text_item", "lyrics"}


def header(M, W, H, basic=None):
    st = ("Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
          "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
          f"Style: Cap,{M.FAM},96,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,4,0,5,0,0,0,1\n"
          f"Style: Box,{M.FAM},20,&H00000000,&H00000000,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1\n"
          + CS.BOX_STYLE.format(fam=M.FAM))
    if basic: st += (f"Style: Basic,{basic.get('font', M.FAM)},{basic.get('size', 96)},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,1,0,0,0,"
                     "100,100,0,0,1,7,2,5,40,40,0,1\n")
    return (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\n{st}\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")


def cues(cap, dur, M, hide=()):
    """What the caption layer will show: [{s, e, text}] (EDL captions.cues; QA compares the rendered OCR to these)."""
    if not cap or not cap.get("words"): return []
    if cap.get("ucl_style") in CS.SPEC:
        CS._G_OVERRIDE.append(M)
        try: return CS.cues(cap, dur, hide)
        finally: CS._G_OVERRIDE.pop()
    if cap.get("style") == "seam_highlight": return seam_cues(cap, dur, M, hide)
    return basic_cues(cap)


def build_ass(edl, path, M=None, emoji_png=None, emoji_box=1.0):
    """EDL text section -> ASS file. -> (path or None, emoji overlays [{png, x, y, size, t0, t1}], report)."""
    W, H = edl["canvas"]["w"], edl["canvas"]["h"]; D = float(edl["duration"])
    M = M or TextMetrics(edl.get("fonts_dir")); ev, ems, rep = [], [], {"drawn": [], "font_engine": M.engine_font}
    gs = [g for g in edl.get("graphics") or [] if g.get("id") in TEXT_GRAPHICS]
    hide = [(g["t0"], g["t1"]) for g in edl.get("graphics") or [] if g.get("id") == "end_card"]
    CS._G_OVERRIDE.append(M)
    try:
        for g in gs:
            if g["id"] == "headline": ev += headline(g, M)
            elif g["id"] == "lyrics":
                from . import cardtext as CT
                ev += CT.lyrics(g, M, W)
            else: ev += CS.GRAPHICS[g["id"]](g, M, W)
            if g["id"] in CS.GRAPHIC_OVERLAYS and g.get("emoji_on") and emoji_png: ems += CS.GRAPHIC_OVERLAYS[g["id"]](g, M, W, emoji_png)
            rep["drawn"].append(g["id"])
        cap = (edl.get("captions") or {}).get("plan")
        basic = None
        if cap and cap.get("words") and (edl.get("captions") or {}).get("enabled", True):
            if cap.get("ucl_style") in CS.SPEC:
                l, e = CS.draw(cap, D, hide, W, emoji_png); ev += l; ems += e; rep["drawn"].append("captions:" + cap["ucl_style"])
            elif cap.get("style") == "seam_highlight":
                Wc = 2 * int(cap["xc"]) if cap.get("xc") is not None else W     # captions x position (custom): centre = Wc / 2
                l, e = seam_highlight(cap, D, M, Wc, hide, emoji_png, emoji_box); ev += l; ems += e; rep["drawn"].append("captions:seam_highlight")
            else:
                Wc = 2 * int(cap["xc"]) if cap.get("xc") is not None else W
                basic = cap; ev += seam_basic(cap, M, Wc); rep["drawn"].append("captions:seam_basic")
    finally:
        CS._G_OVERRIDE.pop()
    if not ev: return None, ems, rep
    with open(path, "w", encoding="utf-8") as f: f.write(header(M, W, H, basic) + "\n".join(ev) + "\n")
    rep["events"] = len(ev)
    return path, ems, rep
