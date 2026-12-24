# Edit decision list (EDL) — `ucl-edl-1` (2026-12-24)

One JSON file per clip, `clips/<fid>_c<n>.edl.json`, next to the clip. It states exactly what the final video is made of.
Schema: `bulk/edl_schema.json` (JSON Schema draft-07). Validation: `python -m bulk.edl validate <file>` (stdlib subset
validator + contract checks). Builder: `bulk/edl.py build()`, called by `bulk/render_bridge.py` for every clip.

| `renderer` | who made the video | what reads the EDL |
|---|---|---|
| `engine` (spec `render.engine=engine`, default) | the encrypted engine (unchanged) | nothing decides on it: reference only |
| `repo` (`render.engine=repo`) | `bulk/render` executes the EDL | output QA hooks (below), verdict freeze hook |

Built from what the run already has: the plan as rendered (after `spec_apply` and the ending pass), the framing router
record (`framing.json`) and the resolved spec. No new analysis.

## Sections

| key | content |
|---|---|
| `canvas` | `{w: 1080, h: 1920, fps}` |
| `duration` | output seconds |
| `source` | section file path (runner-local), size |
| `video.spans` | `[{in, out, at, freeze?}]` source span -> output clock, back to back from 0; `crop` / `prescale` of the source |
| `layout` | `facecam_screen`: `seam`, `cam {w, h, keys [[t, x, y]]}` (one crop size, a position per beat), `window` (router window: x, y, w, h, s, fit, side_fill, pad, dw, dh), `keys` (window path), `segments` (zoom-to-focus crops on the output clock). `segments`: one output segment per router shot `{t0, t1, layout: full_frame / podcast_split / gaming_facecam / passthrough / sports_follow, w, h, keys, ...}` |
| `title` | text, t0, t1, card `box [x, y, w, h]`, placement (`yc` / `y`), style |
| `captions` | `enabled`, `style`, `y`, `cues [{s, e, text}]` = the pages exactly as the caption layer shows them, `plan` = the plan's caption block (words, style settings) |
| `graphics` | plan graphics, each with `drawn_by` = `repo` or `engine_only` |
| `effects` | `layer_zoom` (planner zoom / shake), `punch_in`, `shake`, `flash_fx`, `grade` (render.fx.*, off by default) |
| `audio` | `spans`, `gain_db`, `mutes`, `bleeps`, `sfx [{file, t, len, gain_db}]`, `music`, `target {lufs, tp, limit, two_pass}`, `fade {audio_s, video_s}` (ending) |
| `freezes` | intentional freezes `[{t0, t1, why}]` on the output clock |
| `intent` | every op with the switch that caused it and whether it is on |
| `unsupported` | what the repo renderer cannot draw (the bridge then keeps the engine for that clip and lists why) |
| `unhonoured` | switches on that nothing honours yet (e.g. `render.fx.punch_in` without a trigger planner) |
| `provenance` | plan sha256, spec sha256, framing source |

## QA hooks (only `renderer: repo`; never weaken a check)

- `caption_layer` (LOCKED): also FAILs when the EDL cue words differ from the planned caption words (`edl_match < 0.9`).
- `caption_ocr` (conditional, new): OCR of the caption band at up to 8 cue midpoints vs the EDL cue text; REVIEW when the
  median similarity is < 0.6 or a sampled cue reads as nothing. It never settles another check.
- Verdict (bulk.yml): an engine `freeze` REVIEW is settled only when every frozen span lies inside a freeze the EDL
  declares (+-0.15 s), with `settled_by` naming them. A FAIL or any span outside stays.
