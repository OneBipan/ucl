# Edit decision list (EDL) — `ucl-edl-1` (2026-12-24; text layer, formats, static_motion 2026-12-25)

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
| `canvas` | `{w, h, fps, format?}`: 1080x1920 (engine EDLs always); repo EDLs carry `format` = spec `output.aspect`: `9:16` 1080x1920, `16:9` 1920x1080, `1:1` 1080x1080, `4:5` 1080x1350 |
| `duration` | output seconds |
| `source` | section file path (runner-local), size |
| `video.spans` | `[{in, out, at, freeze?}]` source span -> output clock, back to back from 0; `crop` / `prescale` of the source |
| `layout` | repo EDLs (2026-12-25): the engine layouts `face_crop` / `blur_fit` are drawn by bulk/render when the plan carries the face x (`{id, src_w, src_h, faces_cx, border}`; `border` = the uniform source rows / columns measured by render_bridge.frame_border, cut off), `full_source` = the whole frame fitted (facecam_screen at 16:9 with `output.facecam_screen_by_format.16:9=full_source`), facecam_screen stacked for other formats (`adapted`, cam share <= `output.cam_max_share`), router segments re-cut to the canvas. `facecam_screen`: `seam`, `cam {w, h, keys [[t, x, y]]}` (one crop size, a position per beat), `window` (router window: x, y, w, h, s, fit, side_fill, pad, dw, dh), `keys` (window path), `segments` (zoom-to-focus crops on the output clock). Written by bulk/render when `render.edge_text` acts (2026-12-26, repo only, bulk/edgetext.py): `cam.edge_trim {applied, top, bottom, from, to, zoom, why}` (cam crop trimmed past a text line its edge cut, same aspect) and `edge_moves [{edge, t0, t1, applied, how include|exclude, dy, why}]` (window moved, y only, eased over 0.25 s outside the time the line is there; its keys / segment keys rewritten; 2026-12-26b: a move is refused when it would bring into view a line the window's left / right edge cuts, so a wide overlay line is moved out instead of in). `segments`: one output segment per router shot `{t0, t1, layout: full_frame / podcast_split / gaming_facecam / passthrough / sports_follow, w, h, keys, ...}` |
| `title` | text, t0, t1, card `box [x, y, w, h]`, placement (`yc` / `y`, `xc` with a custom x), style |
| `text` | repo EDLs only (else null): `{format, canvas, margins, avoid, elements [{kind title / captions / item, ref, cx, cy, w, h, t0, t1, auto_avoid, position}], blockers (faces / focus, output px), screens (rects where page text or charts can be), resolved}`. `resolved` is filled by bulk/render after its probe of the drawn layout: per element `{kind, ref, cy, band, mode fixed / moved / least_covered, over [face_*, focus, page_text, text], why, moved_px, requested, busy}`; render_bridge copies it into framing.json `spec_applied[].placement` (QA `text_placement` reads it). The EDL written next to the clip is the one as drawn. docs/TEXT.md |
| `captions` | `enabled`, `style`, `y`, `cues [{s, e, text}]` = the pages exactly as the caption layer shows them, `plan` = the plan's caption block (words, style settings) |
| `graphics` | plan graphics, each with `drawn_by` = `repo` or `engine_only`; `text_item` = an owner text item (spec `text.items`, texts.json) |
| `effects` | `layer_zoom` (planner zoom / shake), `punch_in`, `shake`, `flash_fx`, `grade` (render.fx.*, off by default), `static_motion` `{t0, t1, region [x, y, w, h], zoom, speed_px_s}` (spec `render.static_motion`, repo renderer only, independent of render.fx.enabled): spans where a panel's picture stands still (freeze metric on a probe of the layout), drawn as a slow drift inside a small zoom, added by bulk/render and written back to the EDL. 2026-12-26b: spans also from the whole frame (`why` says "whole frame still": every panel drifts), `step_px` (whole-pixel step sized on the probe so one step moves the whole frame's 135x240 grid mean past `diff_max`; 1 = the old drift), `bumped` (times a render round doubled it). The render report and `render.static_motion_whole` / `render.motion_rounds` / `render.static_uncleared` / `render.still_trim` hold the after-measure (numbers only; copied to verdict `edl.static_motion`) |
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
  declares (+-0.15 s), with `settled_by` naming them. A FAIL or any span outside stays. `static_motion` spans are NOT
  declared freezes: they settle nothing; the freeze check measures the drawn picture as it is.
- `text_placement`: for repo clips the positions bulk/render resolved (EDL `text.resolved`); text over a face, the focus
  target or page text (`page_text`, measured only by the repo probe) -> REVIEW; owner text items are checked the same way.
- `edge_text` (conditional, new 2026-12-26): repo EDL with layout facecam_screen. 12 source frames (phase 0.37, between the
  renderer's own 4 fps samples) measured at the crop rects the EDL draws (cam, window): a text line running across a crop's
  top / bottom edge (continues outside, its part inside ends in quiet rows; not while that crop is moving) -> REVIEW with
  time, panel, edge and rows in view. The renderer's report is not read.
  2026-12-26b: also a big text line (>= 24 output px tall) running across the WINDOW's left / right crop edge
  (edgetext.side_cuts, fit-inside windows included: their crop edges cut the page too).
- `content_centered`: the page measure lives in bulk/pagecols.py (the renderer's window_frame uses the same code); a thin
  vertical line that >= 2 horizontal chart lines run through, with ink on both sides, is a chart crosshair (content), not a
  divider (run 51925749778 c2 / c5). A real divider (nothing crosses it) is reported as before.
- Layout additions written by bulk/render (2026-12-26b, repo only): `layout.window_frame {segments: [{seg, t0, t1, applied,
  issues_before, issues_after, how, w [old, new], scale [old, new], dx, why}]}` (a single window becomes one `segments`
  entry when changed: `window_frame_from_window`), `layout.border` grown by `render.crop_border` (report `render.border_report`).
- `output_format` (conditional, new 2026-12-25): a repo clip whose canvas is not 1080x1920 is always REVIEW (the QA panel /
  seam geometry is the 9:16 one; a person looks).
- `title_text`: an owner-written title (`title.text_source=fixed` / per-clip text) is SKIPPED with why (the hook gate
  judges automatic titles only); every other check still runs on that clip.
