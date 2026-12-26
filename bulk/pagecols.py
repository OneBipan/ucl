"""Page columns in one grey panel (numpy only): the measurement QA content_centered makes on the rendered lower panel
(bulk/qa_output.py) and the one the repo renderer makes on the source picture before it draws the window
(bulk/winframe.py), so both read the same content, page lines and neighbours with the same thresholds.

  centre_frame(p)      page background, main content run, page lines (dividers) and foreign runs beside it
  is_chart(p)          a light price chart (labelled price axis) -> not a page to centre
  crosshair_lines(...) a chart's cursor / crosshair / session line among the thin vertical lines: >= CROSS_MIN thin
                       horizontal lines (price levels, the crosshair's own horizontal arm, grid) run THROUGH it with
                       ink on both sides. A page divider / sidebar border ends the page's horizontal lines instead
                       (2026-12-26, run 51925749778 c2 x1016 / c5 x403 + x428: crosshair read as a divider, the chart's
                       left part as a 'sidebar sliver').
"""

CROSS_MIN = 2              # horizontal lines crossing a vertical line that make it a chart crosshair
CROSS_REACH = 40           # px each side of the vertical line the horizontal line must carry ink over
CROSS_INK = 0.6            # share of those px with ink


def runs(mask):
    out, i, n = [], 0, len(mask)
    while i < n:
        if mask[i]:
            j = i
            while j < n and mask[j]: j += 1
            out.append((i, j)); i = j
        else: i += 1
    return out


def bg_level(p):
    import numpy as np
    hist = np.bincount((p[::2, ::2].astype(np.int32) // 4).ravel(), minlength=64)
    return float(hist.argmax() * 4 + 2)


def horizontal_lines(ink, min_share=0.4, max_h=5):
    """ink (bool rows x cols) -> [(y0, y1)] thin row runs (<= max_h) with ink on >= min_share of the columns."""
    full = ink.mean(axis=1) >= min_share
    return [(a, b) for a, b in runs(list(full)) if b - a <= max_h]


def crosshair_lines(p, lines, bg=None, line_thr=4, reach=CROSS_REACH):
    """Thin vertical lines [(x0, x1)] of panel p that are a chart's cursor / crosshair (see module doc) -> subset."""
    import numpy as np
    if not lines: return []
    Hh, Ww = p.shape
    bg = bg_level(p) if bg is None else bg
    ink = np.abs(p - bg) > line_thr
    hl = horizontal_lines(ink)
    lo, hi = int(0.04 * Hh), int(0.96 * Hh)
    hl = [(a, b) for a, b in hl if lo <= a and b <= hi]          # the panel's own top / bottom rule is no crossing
    out = []
    for x0, x1 in lines:
        n = 0
        for a, b in hl:
            L = ink[a:b, max(0, x0 - 3 - reach):max(0, x0 - 3)].any(axis=0)
            R = ink[a:b, min(Ww, x1 + 3):min(Ww, x1 + 3 + reach)].any(axis=0)
            if L.size >= reach // 2 and R.size >= reach // 2 and L.mean() >= CROSS_INK and R.mean() >= CROSS_INK: n += 1
        if n >= CROSS_MIN: out.append((x0, x1))
    return out


def centre_frame(p, thr=22, line_thr=4, bridge_px=24, min_share=0.01, flat_min=0.35, max_line_w=6, side=(3, 12), detail=False):
    """One lower panel (grey float array, rows x cols, title / caption rows already removed) -> measurement dict or None
    when the panel is no page (page background < flat_min of the pixels: a full-screen video, a chart, a fit-inside
    blurred fill: nothing to centre). Content = the main run of columns whose share of rows differing from the page
    background by > thr is >= min_share (empty gaps < bridge_px bridged; the run with the most content wins);
    page lines = runs <= max_line_w px wide where >= 50 % of the rows differ by > line_thr with page background on both
    sides (a column divider, a sidebar card border) and that are no chart crosshair (crosshair_lines: they count as the
    chart's content); other content runs outside the main run = foreign (a sidebar sliver, a neighbour column).
    detail=True adds "runs" [(a, b, mass)], "all_lines", "crosshair" (bulk/winframe.py)."""
    import numpy as np
    Hh, Ww = p.shape
    bg = bg_level(p)
    d = np.abs(p - bg)
    flat = float((d <= 6).mean())
    if flat < flat_min: return None
    dense = (d > thr).mean(axis=0); light = (d > line_thr).mean(axis=0)
    lines = []
    for a, b in runs(list(light >= 0.5)):
        if b - a > max_line_w: continue
        L = dense[max(0, a - side[1]):max(0, a - side[0])]; R = dense[min(Ww, b + side[0]):min(Ww, b + side[1])]
        if (L.mean() if L.size else 0) <= 0.12 and (R.mean() if R.size else 0) <= 0.12: lines.append((a, b))
    cross = crosshair_lines(p, lines, bg, line_thr)
    lines = [ln for ln in lines if ln not in cross]
    isl = np.zeros(Ww, bool)
    for a, b in lines: isl[a:b] = True
    iscross = np.zeros(Ww, bool)
    for a, b in cross: iscross[a:b] = True
    has = ((dense >= min_share) | iscross) & ~isl
    rr = []
    for a, b in runs(list(has)):
        if rr and a - rr[-1][1] < bridge_px and not isl[rr[-1][1]:a].any(): rr[-1] = (rr[-1][0], b)
        else: rr.append((a, b))
    if not rr: return None
    mass = [float(dense[a:b].sum()) for a, b in rr]
    k = int(np.argmax(mass)); a, b = rr[k]
    left, right = int(a), int(Ww - b)
    outside_lines = [[int(x), int(y)] for x, y in lines if y <= a or x >= b]
    foreign = [[int(x), int(y)] for i, (x, y) in enumerate(rr) if i != k]
    out = {"bg": round(bg, 1), "flat": round(flat, 3), "content": [int(a), int(b)], "left": left, "right": right,
           "lines": outside_lines, "foreign": foreign}
    if cross: out["crosshair"] = [[int(x), int(y)] for x, y in cross]
    if detail:
        out["runs"] = [(int(x), int(y), round(m, 3)) for (x, y), m in zip(rr, mass)]
        out["all_lines"] = [[int(x), int(y)] for x, y in lines]
        out["crosshair"] = [[int(x), int(y)] for x, y in cross]
    return out


def is_chart(p, min_lines=4, min_labels=8):
    """A price chart, not a page (run 51808525751 c5: a TradingView chart on a white background read as a page; its cursor
    / crosshair lines were taken for dividers and the chart's own left part for a 'sidebar sliver'). True only when BOTH:
      - >= min_lines thin (<= 5 px) horizontal lines run across >= 60 % of the panel and end at the same x (+-12 px):
        price levels / grid lines stopping at the price axis; and
      - right of that x (the next 36 px) a strip of >= min_labels short label rows at a regular pitch (70 % of the gaps within
        +-25 % of the median, median 14..70 px): the axis labels.
    A page's separators end at the column edge with no labelled axis behind them, so pages keep being measured."""
    import numpy as np
    Hh, Ww = p.shape
    bg = bg_level(p)
    d = np.abs(p - bg); ink = d > 4
    full = ink.mean(axis=1) > 0.6; ends = []
    i = 0
    while i < Hh:
        if not full[i]: i += 1; continue
        j = i
        while j < Hh and full[j]: j += 1
        if j - i <= 5:
            r = ink[i:j].any(axis=0)
            gaps = np.where(~r[int(0.3 * Ww):])[0]          # the line's right end: its first break after 30 % of the width
            ends.append(int(0.3 * Ww) + int(gaps[0]) if gaps.size else Ww)
        i = j
    if len(ends) < min_lines: return False
    xe = int(np.median(ends))
    if sum(1 for e in ends if abs(e - xe) <= 12) < 0.6 * len(ends) or xe > Ww - 20: return False
    strip = d[:, xe + 2:min(Ww, xe + 38)] > 40               # the labels start at the axis line (a sidebar may follow)
    if strip.shape[1] < 16: return False
    rows = strip.mean(axis=1) > 0.05; cen = []; i = 0
    while i < Hh:
        if not rows[i]: i += 1; continue
        j = i
        while j < Hh and rows[j]: j += 1
        if 3 <= j - i <= 24: cen.append((i + j) / 2.0)
        i = j
    if len(cen) < min_labels: return False
    gp = np.diff(cen); med = float(np.median(gp))
    return 14 <= med <= 70 and float((np.abs(gp - med) <= 0.25 * med).mean()) >= 0.7
