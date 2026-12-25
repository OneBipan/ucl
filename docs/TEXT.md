# Text on the clip: title, captions, your own text (2026-12-25)

Everything written on a clip can be changed without touching code, at four levels (later wins):

1. `presets/_default/campaign.json` - generic defaults for every campaign (no extra text, title at the automatic place).
2. `presets/_types/<type>/campaign.json` - what every campaign of that kind shares (e.g. `react_facecam_screen`: captions
   off, title auto-avoid on).
3. `presets/<campaign>/campaign.json` - one campaign; plus `presets/<campaign>/texts.json` for text per clip.
4. The bulk.yml input `overrides` - one run only (comma separated `key=value`, or JSON).

Check a campaign after a change: `python -m bulk.doctor <campaign>` (section "text layer"); every key: docs/CAMPAIGN_SPEC.md;
which switch is on where: docs/SWITCHES.md.

## Quick examples

| I want to ... | one run (`overrides`) | for the campaign (`presets/<campaign>/campaign.json`) |
|---|---|---|
| turn the title off | `title.enabled=false` | `"title": {"enabled": false}` |
| write my own title on every clip | `title.text_source=fixed,title.text="My words here"` | `"title": {"text_source": "fixed", "text": "My words here"}` |
| write my own text on clip 3 only | `text.clips.c3.title.text="Watch what he does next"` | in `presets/<campaign>/texts.json`: `{"clips": {"c3": {"title": {"text": "Watch what he does next"}}}}` |
| move the title to the top | `title.position=top` | `"title": {"position": "top"}` |
| put the title at an exact spot | `title.position=custom,title.x_pct=50,title.y_pct=20` | `"title": {"position": "custom", "x_pct": 50, "y_pct": 20}` |
| keep the title off faces / tweets / charts | `title.auto_avoid=true` | `"title": {"auto_avoid": true}` |
| turn captions on (TJR has them off) | `captions.enabled=true` | `"captions": {"enabled": true}` |
| captions as whole phrases, no highlight | `captions.enabled=true,captions.mode=phrase` | `"captions": {"mode": "phrase"}` |
| move captions to the top for horizontal | `captions.position_by_format.16:9=top` | `"captions": {"position_by_format": {"16:9": "top"}}` |
| make a horizontal 16:9 video | `output.aspect=16:9` (repo renderer: `render_engine=repo`) | `"output": {"aspect": "16:9"}` |
| add a line of text to every clip | JSON: `{"text": {"items": [{"text": "Follow for part 2", "t0": 0, "t1": 3, "position": "bottom"}]}}` | `"text": {"items": [...]}` |

Text with commas in a comma-separated override: wrap it in double quotes (`title.text="Yes, he did"`), or use JSON overrides.

## Title

| key | what it does |
|---|---|
| `title.enabled` | on / off |
| `title.text_source` | `hook` / `auto` (the automatic hook title, checked by the title gate) / `fixed` (your `title.text`) / `none` |
| `title.text` | your title (used with `fixed`; a per-clip text sets `fixed` by itself). Written as you typed it; not judged by the title gate (QA `title_text` says SKIPPED: owner-written) |
| `title.position` | `auto` (the automatic free-space place, the same place as before) / `top` / `upper_third` / `center` / `lower_third` / `bottom` / `custom` |
| `title.x_pct`, `title.y_pct` | with `custom`: the centre of the title in % of the frame (0 = left / top, 100 = right / bottom) |
| `title.position_by_format.<format>` | a different position for one output format (`9:16`, `16:9`, `1:1`, `4:5`); empty = `title.position` |
| `title.auto_avoid` | repo renderer: if a face, the focus target (tweet media, chart, video), page / tweet text or a chart is under the title, it moves to the nearest clear zone; if there is none, a smaller card in a clear zone; if still none, the least covered place and the clip is REVIEW (QA `text_placement` names what it covers) |
| `title.style`, `title.font`, `title.size`, `title.colour.*`, `title.background`, ... | the look (20 named styles; docs/CAMPAIGN_SPEC.md "Fonts and text styles") |

## Captions

| key | what it does |
|---|---|
| `captions.enabled` | on / off (TJR: off) |
| `captions.style` | one of 22 named styles (`seam_highlight`, `boxed`, `word_box`, `podcast_sub`, ...) |
| `captions.mode` | `style` (as the style is) / `word_highlight` (spoken word highlighted, 3 words) / `phrase` (no highlight, up to 7 words on 2 lines) / `plain` (no highlight, no animation, 4 words) |
| `captions.max_lines`, `captions.max_words` | lines per caption page (1-3), words per page (0 = the style's / the mode's) |
| `captions.position` | `auto` / `seam` / `top` / `upper_third` / `center` / `lower_third` / `bottom` / `custom` (+ `x_pct`, `y_pct`) |
| `captions.position_by_format.<format>` | per output format (defaults: 16:9 and 1:1 `bottom`, 4:5 `lower_third`) |
| `captions.auto_avoid` | repo renderer: same rule as the title (moved, never shrunk) |
| custom wording | per clip: `{"clips": {"c2": {"captions": {"enabled": false}}}}`; the caption words are always the spoken words (QA `caption_layer` locks that), so "your own words" belong in the title or an extra text item |

## Extra text items (any number)

`text.items` (every clip of the campaign) or `items` inside a clip block of `texts.json`:

```json
{"text": "Part 2 tomorrow", "t0": 0, "t1": 3.5, "position": "top", "style": "white_box", "size": 48, "colour": "yellow", "auto_avoid": true}
```

`t0` / `t1` in seconds from the clip start (leave both out = the whole clip); `position` as for the title (`custom` with
`x_pct` / `y_pct`); `style` = any title style id; `size` in px (0 = the style's); `colour` a palette name. Items are drawn
on both renderers; `auto_avoid` needs the repo renderer. QA `text_placement` REVIEWs an item over a face, the focus target or
page text.

## Text per clip: `presets/<campaign>/texts.json`

```json
{
 "clips": {
  "*":  {"title": {"position": "upper_third"}},
  "c3": {"title": {"text": "He bought it at 4 dollars", "position": "top"},
         "items": [{"text": "Not financial advice", "position": "bottom", "size": 34}]},
  "5":  {"title": {"enabled": false}}
 },
 "items": [{"text": "@tjr", "position": "custom", "x_pct": 85, "y_pct": 8, "size": 32}]
}
```

Clip keys: `c3` or `3` = the clip number of the run (`<fid>_c3.mp4`), `*` = every clip. A title `text` makes that clip's
title fixed (your words). Per run the same blocks go into `text.clips` (`text.clips.c3.title.text=...` or JSON). Wrong keys,
positions or styles stop the run before rendering (`python -m bulk.spec validate <campaign>` shows them).

## Output formats and default positions

`output.aspect` = `9:16` (1080x1920, default) / `16:9` (1920x1080) / `1:1` (1080x1080) / `4:5` (1080x1350), repo renderer.
Layouts adapt: facecam_screen stacks the cam over the screen (cam share capped by `output.cam_max_share`), or, at 16:9,
shows the whole source frame (`output.facecam_screen_by_format`); face / gameplay / podcast crops are re-cut to the new shape.
Named positions per format (`text.positions.<format>`, y of the text centre in %):

| format | top | upper_third | center | lower_third | bottom | title default | captions default |
|---|---|---|---|---|---|---|---|
| 9:16 | 14 | 30 | 50 | 66 | 74 | auto (free space) | auto |
| 16:9 | 11 | 28 | 50 | 72 | 88 | top | bottom |
| 1:1 | 11 | 28 | 50 | 72 | 88 | top | bottom |
| 4:5 | 11 | 28 | 50 | 70 | 86 | top | lower_third |

9:16 keeps text inside the TikTok / Reels / Shorts safe zones; other formats keep `text.margin_pct` (4 %) from every edge.
A non-9:16 clip is always REVIEW (QA `output_format`: the QA geometry is measured for 9:16). The engine path renders 9:16 only.

## Which renderer does what

| feature | engine path (default) | repo renderer (`render.engine=repo`) |
|---|---|---|
| title on/off, own text, per-clip text, named positions, items, caption modes / positions | yes (spec_apply) | yes |
| auto-avoid (title / captions / items) | no (placement rule only) | yes (probe of the layout: faces, focus, page / chart rows) |
| output formats 16:9 / 1:1 / 4:5 | no (9:16) | yes |

TJR resolved: captions off; title on, at the same automatic place as before, auto-avoid on (repo renderer).
