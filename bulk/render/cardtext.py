"""Card text graphics drawn by the repo renderer's ASS layer (bulk/render/text.py dispatches here):

  lyrics   {id: lyrics, lines: [{s, e, text, words?: [{w, s, e}]}], yc, font?, size?, colours?}
           karaoke lines: each line shows from s to e, words fill from white to the highlight colour as they are sung
           (ASS \\kf = sweep fill, timed per word; without word timings the line's time is shared by characters).
           Long lines wrap to two lines by measured width (max 940 px). Official lyric text only (the card gives it).
"""
import re

from .. import caption_styles as CS

FONT_ID = "montserrat_black"


def _font(fid, M=None):
    fi = CS.font_info(fid) or {}
    G = CS._G_OVERRIDE[-1] if CS._G_OVERRIDE else M     # standalone call (tests, tools): use the metrics helper we were given
    if G is None: G = CS._g()
    path = CS.font_file(G, fi) if fi else None
    return fi.get("ass_family", "Montserrat"), path


def _wrap(words, M, path, size, maxw):
    """words: [str] -> list of word-index lists (<= 2 lines when it fits)."""
    lines, cur = [], []
    for i, w in enumerate(words):
        t = " ".join(words[j] for j in cur + [i])
        if cur and CS._measure(M, path, t, size) > maxw: lines.append(cur); cur = [i]
        else: cur.append(i)
    if cur: lines.append(cur)
    return lines


def lyrics(g, M, W=1080):
    P = CS.PALETTE; out = []
    fam, path = _font(g.get("font") or FONT_ID, M)
    size0 = int(g.get("size") or 72); ratio = CS._metric_ratio(path) if path else 1.2
    hl = P.get((g.get("colours") or {}).get("highlight", "yellow"), P["yellow"]); base = P.get((g.get("colours") or {}).get("text", "white"), P["white"])
    yc = int(g.get("yc") or 1180); maxw = int(g.get("max_width_px") or 940)
    lines = sorted(g.get("lines") or [], key=lambda x: float(x["s"]))
    for k, ln in enumerate(lines):
        s, e = float(ln["s"]), float(ln["e"])
        if k + 1 < len(lines): e = min(e, float(lines[k + 1]["s"]) - 0.04)     # one lyric line on screen at a time
        if e - s < 0.15: continue
        ws = ln.get("words") or []
        toks = [w["w"] for w in ws] if ws else ln["text"].split()
        if not toks: continue
        if not ws:                                     # share the line's time by characters
            tot = sum(len(t) for t in toks) or 1; acc = s; ws = []
            for t in toks:
                d = (e - s) * 0.9 * len(t) / tot; ws.append({"w": t, "s": acc, "e": acc + d}); acc += d
        size = size0
        rows = _wrap(toks, M, path, size, maxw)
        while len(rows) > 2 and size > 44: size -= 6; rows = _wrap(toks, M, path, size, maxw)
        lh = size * 1.25; n = len(rows)
        for r, idx in enumerate(rows):
            y = int(round(yc + (r - (n - 1) / 2) * lh)); parts = []; t_prev = s
            for i in idx:
                w = ws[i]; lead = max(0.0, float(w["s"]) - t_prev); dur = max(0.05, float(w["e"]) - float(w["s"]))
                if lead > 0.01: parts.append(f"{{\\k{int(round(lead * 100))}}}")
                parts.append(f"{{\\kf{int(round(dur * 100))}}}{M.esc(toks[i])} "); t_prev = float(w["e"])
            txt = "".join(parts).rstrip()
            out.append(f"Dialogue: 5,{M.T(s)},{M.T(e)},Cap,,0,0,0,,{{\\an5\\pos({W // 2},{y})\\fn{fam}\\fs{round(size * ratio, 1)}\\1c{hl}\\2c{base}"
                       f"\\bord4\\3c&H000000&\\shad2\\4c&H000000&\\4a&H60&\\fad(80,80)}}{txt}")
    return out
