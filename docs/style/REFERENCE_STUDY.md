# Reference study — how good clippers edit (7 TikTok shorts, 2026-12-19)
Purpose: universal editing defaults for clips of ANY creator. The 7 clips happen to feature one streamer; nothing below is
creator-specific. Background music ignored (platform audio). Measured on GitHub Actions, workflow `reference-study.yml`
(run 50512157400, 241 s; yt-dlp -> ci/reference/study.py + measure_reference.py; only JSON + JPG sheets left the runner).

| clip | dur | size | layout | cuts (mean shot) | text layer | special |
|---|---|---|---|---|---|---|
| c01 | 12.7 s | 720x1280 | stack: 2-person cam top / P&L chart bottom, seam 0.38 | 6 (1.8 s) | white box title, 2 lines, on seam | starts mid-countdown, ends on celebration scream |
| c02 | 16.1 s | 1080x1920 | stack: cam top / trading screen bottom, seam 0.53 | 14 (1.1 s) | white box title + emoji, white quote line under it | quote of the key line; ends on hand-over-mouth reaction |
| c03 | 66.6 s | 1080x1920 | full cam, blurred pad below | 48 jump cuts (1.4 s) | white box title 2 lines + small sub-line, near top | long talk; jump cuts remove pauses |
| c04 | 18.7 s | 1080x1920 | stack: cam top / chart bottom, seam 0.50 | few | white box title + 2 emoji | big green "+$1,7M" number pop at payoff; tight cut-in on face/headset |
| c05 | 16.6 s | 1080x1920 | stack: cam top / chart bottom, seam 0.43 | many | white box title, 2 lines, emoji | big red "-$987,000" number pop; punch-in to tight face at peak |
| c06 | 10.8 s | 1080x1920 | stack: 2-person cam top / chart bottom, seam 0.42 | 2 (3.6 s) | white box title 2 lines, sentence case | shortest; ends on reaction |
| c07 | 47.0 s | 720x1280 | react stack: podcast source top / reactor cam bottom | 15 (2.9 s) | white box title 3-4 lines + emoji, on seam | react format |

## Common patterns
- **Hook**: a persistent title box from frame 0 to the end (7/7): white rounded box, black sentence-case text, 1-2 emoji (😂 😭 🥀),
  2-3 lines, sitting on the seam between panels. Wording = third-person stakes/payoff ("X's craziest trade ever", "The trade that cost X $1,000,000").
- **Captions**: NO word-by-word speech captions in any clip (0/7). OCR "captions" hits = title box + on-screen numbers.
- **Layout**: stacked cam-over-content (5/7), seam 0.38-0.53 H; full cam + blur pad (1/7); react stack (1/7).
- **Pacing**: 11-19 s typical (two long talks 47-67 s); mean shot 1.1-3.6 s; dead air cut.
- **Zooms**: no slow zooms (ORB scale range <= 1.015); punch-in = a hard cut to a tighter face crop at the peak (1-2/7).
- **Overlays**: big coloured number pop for money moments (2/7); one quote line (1/7). No badges / name tags.
- **Start**: cold open mid-action, title already visible. **End**: on the reaction peak, no end card, no outro (7/7).

## Turned into
presets/_default/reference_style.json, presets/_default/techniques.json, bulk/caption_styles.py (title_box, quote_line,
number_pop graphics; boxed + karaoke_pop speech caption options; seam_highlight stays default), bulk/tests/test_caption_styles.py.

## Not measured / limits
Font family (looks like TikTok Classic / Proxima-like sans, not identified); emoji identity only by eye; SFX (music masks it);
animation of the title box (static in 4 fps strips); haar face boxes only; transcript quality reduced by music; zoom detector misses
hard-cut punch-ins (they count as cuts); c05 cut count (169) inflated by flashing chart.
