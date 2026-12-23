# Campaign spec (UCL bulk clipping)

One schema for every campaign kind (facecam + screen streams, multi-cam podcasts, talking heads, gameplay, IRL, vertical
sources, slides). Code: `bulk/spec.py` (resolve + validate), `bulk/spec_apply.py` (spec -> render plan),
`bulk/placement.py` (text placement), `framing/methods/facecam_screen.py` (zoom), `bulk/caption_styles.py` (styles),
`bulk/qa_output.py` (QA policy, `ending`, `zoom`, `text_placement`), `framing/focus.py` (focus target, segments), `bulk/plan.py` (lengths, finish_thought, hashtags).

## Layers (later wins; dicts merge key by key, lists are replaced)

1. `presets/_default/campaign.json` - every key with a generic default. It is also the type source of the schema: a key
   that is not in this file is an error (with a "did you mean" hint), a value of another type is an error.
2. Legacy presets of the campaign, mapped to spec keys: `presets/<campaign>/discovery.json` (min_len, max_len,
   compliance, discovery weights) and `presets/<campaign>/<footage_type>.json` (framing pan/hold/cam frac, captions style,
   red_cap, words_per_page, cuts, `graphics_off` -> `<feature>.enabled=false`). Old files keep working; the new file wins
   wherever it sets a key.
3. `presets/<campaign>/campaign.json` - only what differs for the campaign.
4. `by_footage.<type>` sections inside layers 1 and 3 (default first, then campaign). Types: facecam_screen, talking_head,
   podcast_multi, gameplay, irl, vertical, slides, unknown.
5. Per-run overrides: bulk.yml input `overrides` (optional, default empty), e.g.
   `captions.enabled=false,captions.style=boxed,framing.zoom.max=1.6`. Lists: `a|b|c` or JSON `["a","b"]`. Whole JSON
   also works: `{"captions": {"enabled": false}}` or `{"framing.zoom.max": 1.6}`. `by_footage` cannot be overridden per run.

Registries resolved with the spec (in `_registry`): caption styles + title styles + palette
(`presets/_default/caption_styles.json` + `presets/<campaign>/caption_styles.json`), keyword emoji map
(`presets/_default/emoji_map.json` + campaign file), fonts (`presets/_default/fonts.json`).

`python -m bulk.spec resolve <campaign> <footage_type|any> [--overrides S | --overrides-env VAR] [--out spec.json]` prints
(or writes) the resolved spec; `_meta` holds the layers used, the overrides and `sha256` (of everything but `_meta`).
`python -m bulk.spec validate <campaign>` checks every layer for every footage type; `python -m bulk.spec keys` lists
keys. Validation errors name the layer file, the key, the expected type / range / choices.

Keys starting with `_` are comments. Open maps (any key allowed): `compliance`, `discovery.extra_cues`,
`platform.safe_zones`, `platform.length_targets`, `qa.checks`.

## Where it runs

- bulk.yml discover/Plan: `resolve <campaign> any` -> `bulk/plan.py --spec` (min/max length, finish_thought, hashtags).
- bulk.yml render: `resolve <campaign> facecam_screen` once per job -> `$OUT/spec.json` (inside the encrypted clip
  artifact), sha logged -> `bulk/render_bridge.py --spec` and `bulk/qa_output.py --spec`. verdict.json carries
  `spec_sha256`, `spec_overrides`, `spec_unhonoured`, `output_advisory`. Nothing new is published.
- `spec_unhonoured`: every key this run could not honour (reserved feature switched on, an engine-drawn style ignoring
  a parameter, a font not installed, a feature the planner gave no content for, zoom on an engine-fallback clip).
  Nothing silently pretends to work.

## QA policy (conservative)

`qa.checks.<id>` is `required` (default) or `advisory`. There is no `off`. Advisory only turns that check's FAIL into
REVIEW and lists it under `advisory`; REVIEW stays REVIEW; nothing becomes PASS. `face_in_cam`, `no_black_gap`,
`caption_layer`, `screen_text` can never be advisory (validation error). No check may be silenced to reach PASS.
Engine `frame_check` flags every enlarged window ("window enlarged xS (zoom)"); with zoom-to-focus the bridge runs it once
per window segment (each row carries its segment's S). The verdict step settles that one reason only when the spec zoom
mode is fit_content, every S <= `framing.zoom.max`, every S is one of the segment scales the output check `zoom` saw,
and `zoom` PASSED (zoom-to-content proposed 2026-12-22). Any other frame_check reason stays REVIEW. `zoom` REVIEWs a
segment whose playing video is cut at an edge or whose window shows the sidebar although its target ends before it;
`text_placement` REVIEWs captions / title over a face or the focus target, or the title over the captions.

## Zoom-to-focus (2026-12-23)

`framing/focus.py` (pure; numpy only for the pixel helpers the bridge feeds): candidates per sample from ScreenParser
boxes outside the cam: ScreenParser Video, Image narrower than 60 % (a tall one = post column), media blocks found in the
page's main column (pixels), the main column itself (page box minus its right sidebar: Side Bar box, else the vertical
gap between column and sidebar found on 6 horizontal bands so an overlay does not hide it). Score: kind (Video > media /
picture > column > panel) + motion inside the box between the sample and a frame 0.4 s later (playing video; a
whole-column change = scroll, no bonus) + activity points. Crop: target + author line (ScreenParser text boxes above,
else text rows above in pixels, else 100 px) + 4 % margin, panel aspect 1080 x (1920 - cam_h), never the cam, video
never cut (the clip's cam panel grows, up to 840 px, when a wide target needs fewer window rows). Segments: same target
(IoU > 0.5); a change cuts at the latest sentence end in the later half between the two samples, else the widest word
gap, else at the sample; segments < 2 s merge. Render: `render_bridge.segments_out` maps segments to the output clock
(beats), `segments_filter` = split + trim per segment + crop/scale + concat (zoom changes only at a cut).
Placement: title first in the cam panel (above / below the face), else just below the face over the seam; captions
strict (clear of page text) else on the seam band; never a face or the focus target.

## Keys

Reader = module that reads the key. RESERVED = documented, not built: when switched on it shows in `spec_unhonoured`.

| key | type | default | meaning | reader |
|---|---|---|---|---|
| `version` | string | `"ucl-campaign-1"` | schema version tag | - |
| `campaign` | string | `"_default"` | campaign folder name (set by resolve) | - |
| `kind` | string | `"generic"` | free label of the campaign kind (e.g. facecam_screen_stream, podcast) | docs only |
| `output.aspect` | string one of 9:16, 1:1, 16:9 | `"9:16"` | output aspect; only 9:16 is rendered (1:1, 16:9 reserved) | spec_apply -> spec_unhonoured |
| `output.width` | number range 240..4096 | `1080` | output width px (engine renders 1080) | spec_unhonoured if != 1080 |
| `output.height` | number range 240..4096 | `1920` | output height px (engine renders 1920) | spec_unhonoured if != 1920 |
| `platform.targets` | list | `["tiktok", "reels", "shorts"]` | platforms whose UI safe zones text must avoid (union of their zones) | placement.safe_margins |
| `platform.safe_zones` | object | `{"tiktok": {"top": 130, "bottom": 420, "left": 40, "right...` | per platform {top,bottom,left,right} px covered by app UI on 1080x1920 (approximate) | placement.safe_margins |
| `platform.length_targets` | object | `{"tiktok": [10, 70], "reels": [10, 90], "shorts": [10, 60]}` | RESERVED per-platform length windows [min,max] s | not read (cuts.min_len/max_len are used) |
| `language.captions` | string one of source | `"source"` | RESERVED caption language; 'source' = as spoken | not read |
| `language.translate_to` | string | `""` | RESERVED translation target | spec_unhonoured if set |
| `discovery.target_per_hour` | number range 0..200 | `10` | mirror of discovery.json: target clips per hour of stream | bulk/discover.py reads discovery.json |
| `discovery.max_per_hour` | number range 0..500 | `30` | mirror of discovery.json: cap per hour | bulk/discover.py reads discovery.json |
| `discovery.floor` | number range 0..10 | `1.2` | mirror of discovery.json: score floor | bulk/discover.py reads discovery.json |
| `discovery.extra_cues` | object | `{}` | mirror of discovery.json: extra cue words per category | bulk/discover.py reads discovery.json |
| `compliance` | object | `{"exact_money": true, "hashtags": [], "negative_patterns"...` | open map: exact_money, hashtags, negative_patterns, banned_patterns, render_checks, banned_screen(+_why), subject, featured, casino_words (from discovery.json); RESERVED banned_words_spoken, required_text, logo_blur | discover.py (via discovery.json), qa_output (meta), plan.py hashtags |
| `cuts.min_len` | number range 1..600 | `10` | shortest clip (s) after length restore | bulk/plan.py |
| `cuts.max_len` | number range 3..900 | `70` | longest clip (s) | bulk/plan.py |
| `cuts.edge_pad_s` | number range 0..2 | `0.25` | informational: the engine planner snaps edges itself | spec_unhonoured if changed |
| `cuts.sentence_edges` | bool | `true` | informational (engine planner) | spec_unhonoured if false |
| `cuts.finish_thought.enabled` | bool | `false` | extend an unfinished ending by whole following sentences | plan.finish_thought |
| `cuts.finish_thought.when` | string one of unfinished, always | `"unfinished"` | unfinished (open ending or continuation word) / always | plan.finish_thought |
| `cuts.finish_thought.max_extend_s` | number range 0..60 | `8.0` | most seconds added | plan.finish_thought |
| `cuts.finish_thought.continue_gap_s` | number range 0..5 | `1.5` | next sentence must start within this many s of the current end | plan.finish_thought |
| `cuts.finish_thought.stop_gap_s` | number range 0.1..10 | `1.2` | a pause this long inside the next sentence = topic break, stop | plan.finish_thought |
| `captions.enabled` | bool | `true` | speech captions on/off (title independent) | spec_apply; qa caption_layer SKIPPED when off |
| `captions.style` | string | `"seam_highlight"` | caption style name from the registry (caption_styles.json) | spec_apply -> caption_styles |
| `captions.words_per_page` | number range 1..12 | `3` | words per page (registry styles; engine seam_highlight fixed at 3) | caption_styles._style |
| `captions.case` | string one of style, upper, lower, sentence, asis | `"style"` | style / upper / lower / sentence / asis | caption_styles |
| `captions.position` | string one of auto, seam, bottom, top | `"auto"` | auto (placement) / seam / top / bottom | spec_apply + placement |
| `captions.emoji.enabled` | bool | `true` | emoji next to caption pages (PNG overlays) | spec_apply / caption_styles.draw |
| `captions.emoji.per_page_max` | number range 0..3 | `1` | emoji per page (1 drawn; >1 listed unhonoured; 0 = off) | spec_apply |
| `captions.emoji.source` | string one of keywords, llm_tag, none | `"keywords"` | keywords (emoji_map.json) / llm_tag (planner's tags only) / none | spec_apply |
| `captions.highlight.word` | string | `"style"` | spoken-word colour: style / palette name (registry styles) | caption_styles |
| `captions.highlight.key` | string | `"red"` | key-word (red) colour | caption_styles |
| `captions.font` | string | `"style"` | style / font family from fonts.json (falls back to engine font if not installed) | caption_styles._font_tag |
| `captions.animation` | string one of style, none, pop, bounce, fade, karaoke | `"style"` | style / none / pop / bounce / fade / karaoke | caption_styles.draw |
| `captions.red_cap` | number range 0..10 | `2` | max red key words per clip | spec_apply |
| `title.enabled` | bool | `true` | hook title on/off | spec_apply |
| `title.text_source` | string one of hook, none | `"hook"` | hook (planner headline text) / none | spec_apply |
| `title.style` | string | `"white_box"` | title style from title_styles (white_box) | spec validation; caption_styles.title_box |
| `title.case` | string one of as_is, upper, sentence | `"as_is"` | as_is / upper / sentence | spec_apply |
| `title.emoji.enabled` | bool | `false` | emoji in the title as PNG overlays (keyword map) | spec_apply / caption_styles.title_emoji |
| `title.emoji.max` | number range 0..3 | `1` | emoji count (<= 2 drawn) | spec_apply |
| `title.emoji.source` | string one of keywords, none | `"keywords"` | keywords / none | spec_apply |
| `title.placement` | string one of auto_free_space, seam, fixed | `"auto_free_space"` | auto_free_space (placement) / seam (old rule) / fixed (fixed_y) | spec_apply + placement |
| `title.fixed_y` | number range 0..1920 | `0` | centre y for placement fixed | spec_apply |
| `title.max_lines` | number range 1..4 | `2` | max title lines | caption_styles.title_box |
| `title.duration` | string one of whole_clip, intro | `"whole_clip"` | whole_clip (title_box) / intro (engine 3.8 s headline kept) | spec_apply |
| `name_tag.enabled` | bool | `false` | engine name badge | spec_apply (removes when false) |
| `number_pop.enabled` | bool | `false` | big stat pop (needs planner content; else unhonoured) | spec_apply |
| `number_pop.hold_s` | number range 0.3..10 | `1.5` | RESERVED hold time (GRAPHICS default 1.5 s) | not read |
| `quote_line.enabled` | bool | `false` | quote under the title (needs planner content) | spec_apply |
| `quote_line.max_words` | number range 1..20 | `6` | RESERVED | not read |
| `end_card.enabled` | bool | `false` | engine end card (needs planner content) | spec_apply |
| `progress_bar.enabled` | bool | `true` | engine retention bar | spec_apply |
| `watermark.enabled` | bool | `false` | RESERVED watermark | spec_unhonoured |
| `watermark.text` | string | `""` | RESERVED | - |
| `watermark.position` | string one of top_left, top_right, bottom_left, bottom_right | `"top_right"` | RESERVED | - |
| `watermark.opacity` | number range 0..1 | `0.6` | RESERVED | - |
| `cta.enabled` | bool | `false` | RESERVED call-to-action overlay | spec_unhonoured |
| `cta.text` | string | `""` | RESERVED | - |
| `cta.at` | string one of start, end | `"end"` | RESERVED start / end | - |
| `hashtags.enabled` | bool | `true` | hashtags in the post caption | bulk/plan.py (meta.post_caption) |
| `hashtags.tags` | list | `[]` | campaign tags | bulk/plan.py |
| `hashtags.from_compliance` | bool | `true` | also add compliance.hashtags | bulk/plan.py |
| `hashtags.max` | number range 0..30 | `5` | max tags | bulk/plan.py |
| `intro_hook.enabled` | bool | `false` | RESERVED intro hook card | spec_unhonoured |
| `music.enabled` | bool | `false` | RESERVED music bed | spec_unhonoured |
| `music.volume_db` | number range -60..0 | `-24` | RESERVED | - |
| `sfx.enabled` | bool | `false` | RESERVED spec control of engine sfx | spec_unhonoured |
| `punch_in.enabled` | bool | `false` | RESERVED peak punch-in | spec_unhonoured |
| `framing.method` | string one of auto, facecam_screen, fallback | `"auto"` | auto / facecam_screen (router decides per shot) / fallback (reserved) | render_bridge / spec_apply |
| `framing.zoom.mode` | string one of none, fit_content | `"none"` | none (native scale) / fit_content = zoom-to-focus: per sample the focus target (framing/focus.py), per segment one crop (target + author line + margin, panel aspect), cut at a sentence end / word gap on a target change, pan on small moves | framing/focus.py, facecam_screen._focus_frame, render_bridge.segments_filter |
| `framing.zoom.max` | number range 1.0..3.0 | `2.0` | largest scale (1.0-3.0) of every segment; verified per segment by qa_output zoom (tjr: 2.5) | focus.crop_for, qa_output.zoom_check, verdict |
| `framing.zoom.min` | number range 1.0..3.0 | `1.0` | smallest scale | facecam_screen.py |
| `framing.zoom.margin_px` | number range 0..200 | `16` | legacy (pre-focus fit_content); zoom-to-focus uses `framing.focus.margin_frac` | - |
| `framing.focus.page_wide_frac` | number range 0.3..1.0 | `0.7` | a box wider than this share of the frame is a page, never a focus target | focus.page_like |
| `framing.focus.image_max_frac` | number range 0.2..1.0 | `0.6` | Image boxes narrower than this share are pictures / post areas | focus.select |
| `framing.focus.margin_frac` | number range 0..0.3 | `0.04` | margin around target + header, share of its width | focus.crop_for |
| `framing.focus.header_px` | number range 0..400 | `100` | assumed author-line height (1080p px) when none is detected | focus.header_for |
| `framing.focus.header_min_px` | number range 0..400 | `60` | clamp of the assumed header | focus.header_for |
| `framing.focus.header_max_px` | number range 0..400 | `110` | clamp of the assumed header | focus.header_for |
| `framing.focus.header_search_px` | number range 0..600 | `220` | how far above the target a detected header (ScreenParser text / pixel text rows) may start | focus.header_for, header_top |
| `framing.focus.iou_same` | number range 0.05..0.95 | `0.5` | same target across samples when IoU > this (else a new segment) | focus.group_samples |
| `framing.focus.min_seg_s` | number range 0..30 | `2.0` | shortest segment; shorter ones merge into a neighbour (source and output clock) | focus.build_segments, render_bridge.segments_out |
| `framing.focus.motion_min_frac` | number range 0..1 | `0.02` | changed-pixel share (0.4 s apart) that marks a playing video / active box | focus.score |
| `framing.focus.scroll_frac` | number range 0..1 | `0.35` | whole-column change above this, spread over its height = a scroll (no motion bonus) | focus.is_scroll |
| `framing.content_priority` | list one of Video, Image, TextColumn, Panel | `["Video", "Image", "TextColumn", "Panel"]` | order of target kinds for zoom mode none (zoom-to-focus scores kinds itself) | facecam_screen.pick_target |
| `framing.include_header` | bool | `true` | keep the post's author line above the target | facecam_screen._keep_box |
| `framing.header_max_px` | number range 0..600 | `220` | how far above the target a header box may sit | facecam_screen.header_box |
| `framing.header_pad_px` | number range 0..400 | `90` | assumed header height when none is detected (0 = none) | facecam_screen._keep_box |
| `framing.follow.mode` | string one of targets, activity, none | `"targets"` | targets (eased pans) / none (hold first window) / activity (reserved -> unhonoured) | facecam_screen.frame |
| `framing.follow.pan_px_s` | number range 50..3000 | `600` | max pan speed source px/s | facecam_screen.frame |
| `framing.follow.hold_px` | number range 0..300 | `24` | dead zone px | facecam_screen.frame |
| `framing.cam.max_frac` | number range 0.15..0.7 | `0.42` | cam panel share of the output height (before no-gap fill) | facecam_screen.frame |
| `framing.cam.position` | string one of top | `"top"` | top (only) | - |
| `framing.no_gap` | bool | `true` | always true (false -> unhonoured) | spec_apply |
| `framing.multi_speaker.mode` | string one of none, active_speaker, split | `"none"` | RESERVED podcast speaker switching | spec_unhonoured |
| `framing.hud_avoid.enabled` | bool | `false` | RESERVED gameplay HUD avoidance | spec_unhonoured |
| `qa.checks` | object | `{"face_in_cam": "required", "no_black_gap": "required", "...` | per output check: required / advisory (FAIL -> REVIEW, never PASS); face_in_cam, no_black_gap, caption_layer, screen_text locked required | qa_output.apply_policy |


### Caption style entry (`caption_styles.json` -> `styles.<name>`)

`font` (engine or a fonts.json family), `size` (css px), `case` (upper/lower/sentence/asis), `max_words`, `max_chars`,
`highlight` (word/fill/box/none), `colours` {text, highlight, key, outline} as palette names, `outline_px`, `shadow_y`,
`shadow_blur`, `box` (null or {colour, alpha, pad}: opaque box behind the page), `animation` (none/pop/bounce/fade/karaoke),
`pop` [start%, peak%, ms], `emoji` (inline_png/none), `position` (hint), `engine: true` = drawn by the engine's gfx_ass
(seam_highlight; only y, red words and the emoji map are honoured). Built in: seam_highlight, karaoke_pop, boxed,
clean_white, bold_box_pop, minimal_lower, comic_bangers. Fonts: Montserrat ExtraBold, Poppins Black, Anton, Bangers,
Inter (SIL OFL 1.1, sha256-pinned, installed by `python -m bulk.fonts` into the engine fonts dir = libass fontsdir).
Emoji: libass has no colour emoji, so caption and title emoji are PNG overlays (engine `emoji.png`), title emoji sit in
spaces reserved at the end of the title's last line.

## How to add a new campaign

1. `mkdir presets/<campaign>`; write `campaign.json` with only what differs (`"version": "ucl-campaign-1"`), e.g.
   captions style, hashtags, `by_footage.<type>.framing`. Never put campaign values in `presets/_default`.
2. Compliance: `presets/<campaign>/discovery.json` (`compliance`: hashtags, negative/banned patterns, banned_screen,
   render_checks) - discovery reads it, the spec maps it.
3. Optional: `caption_styles.json` (extra styles), `emoji_map.json` (extra keywords).
4. `python -m bulk.spec validate <campaign>`, then run the unit tests; dispatch with `campaign=<campaign>`.

## How to add a new feature or style

- Caption style: add an entry to `presets/_default/caption_styles.json` (generic) or the campaign file; colours from the
  palette; a new font also needs a fonts.json entry (OFL, sha256). Test: `bulk/tests/test_spec_apply.py` Styles.
- Graphic: a function `fn(g, G, W) -> [ass lines]` in `bulk/caption_styles.py` `GRAPHICS` (+ `GRAPHIC_OVERLAYS` for
  PNGs), registered with the engine by render_bridge; a spec section `<feature>: {enabled, ...}` in
  `_default/campaign.json`; the plan edit in `spec_apply.apply`.
- Spec key: add it with its default to `_default/campaign.json`, constraints to `CHOICES` / `RANGES` in bulk/spec.py,
  a row here (regenerate the table), and either a reader or a `NOT_IMPLEMENTED` entry.
- Footage method: `framing/methods/<type>.py` with `frame(shot, footage_type, **ctx)` (ctx `cfg` = spec framing),
  registered in `framing/registry.py METHODS`, corpus case + tests.
- QA check: a function in `bulk/qa_output.py` returning `c(id, PASS|REVIEW|FAIL, ...)`, added to the main list and to
  `_default/campaign.json qa.checks`.
