# Campaign spec (UCL bulk clipping)

One schema for every campaign kind (facecam + screen streams, multi-cam podcasts, talking heads, gameplay, IRL, vertical
sources, slides). Code: `bulk/spec.py` (resolve + validate), `bulk/spec_apply.py` (spec -> render plan),
`bulk/placement.py` (text placement), `framing/methods/facecam_screen.py` (zoom), `bulk/caption_styles.py` (styles),
`bulk/qa_output.py` (QA policy, `ending`, `zoom`, `text_placement`), `framing/focus.py` (focus target, segments), `bulk/plan.py` (lengths, finish_thought, hashtags), `bulk/endings.py` (payoff-aware endings).

## Layers (later wins; dicts merge key by key, lists are replaced)

1. `presets/_default/campaign.json` - every key with a generic default. It is also the type source of the schema: a key
   that is not in this file is an error (with a "did you mean" hint), a value of another type is an error.
1b. Campaign TYPE preset `presets/_types/<type>/campaign.json` (2026-12-23), `<type>` = the campaign's `type` key or a
   run override `type=<t>`: react_facecam_screen, irl, podcast, gaming, talking_head, sports (`python -m bulk.spec types`).
   What every campaign of that kind shares (layout per footage type, captions on/off, moment signal weights, lengths).
   TJR = `react_facecam_screen` (resolved values identical to before, `bulk/tests/test_types.py`).
2. Legacy presets of the campaign, mapped to spec keys: `presets/<campaign>/discovery.json` (min_len, max_len,
   compliance, discovery weights) and `presets/<campaign>/<footage_type>.json` (framing pan/hold/cam frac, captions style,
   red_cap, words_per_page, cuts, `graphics_off` -> `<feature>.enabled=false`). Old files keep working; the new file wins
   wherever it sets a key.
3. `presets/<campaign>/campaign.json` - only what differs for the campaign.
4. `by_footage.<type>` sections inside layers 1, 1b and 3 (default first, then type, then campaign). Types: facecam_screen,
   talking_head, podcast_multi, gameplay, irl, vertical, slides, unknown.
5. Per-run overrides: bulk.yml input `overrides` (optional, default empty), e.g.
   `captions.enabled=false,captions.style=boxed,framing.zoom.max=1.6`. Lists: `a|b|c` or JSON `["a","b"]`. Whole JSON
   also works: `{"captions": {"enabled": false}}` or `{"framing.zoom.max": 1.6}`. `by_footage` cannot be overridden per run.

Registries resolved with the spec (in `_registry`): caption styles + palette (`presets/_default/caption_styles.json` +
`presets/<campaign>/caption_styles.json`), title styles (`presets/_default/text_styles.json` + `presets/<campaign>/text_styles.json`),
keyword emoji map (`presets/_default/emoji_map.json` + campaign file), fonts (`presets/_default/fonts.json`, files in `fonts/`).
See "Fonts and text styles" below for every id.

`python -m bulk.spec resolve <campaign> <footage_type|any> [--overrides S | --overrides-env VAR] [--out spec.json]` prints
(or writes) the resolved spec; `_meta` holds the layers used, the overrides and `sha256` (of everything but `_meta`).
`python -m bulk.spec validate <campaign>` checks every layer for every footage type; `python -m bulk.spec keys` lists
keys. Validation errors name the layer file, the key, the expected type / range / choices.

Keys starting with `_` are comments. Open maps (any key allowed): `compliance`, `discovery.extra_cues`,
`platform.safe_zones`, `platform.length_targets`, `qa.checks`, `framing.layout_for` (validated against bulk/layouts.py),
`text.clips`, `text.positions` (validated by bulk/textspec.py). Text layer (title, captions, owner text, positions per
format, auto-avoid): docs/TEXT.md.
Every switch in one generated list: `docs/SWITCHES.md` (`python -m bulk.switches --write`). Architecture and stage
contracts: `docs/ARCHITECTURE.md`. Health check of a campaign: `python -m bulk.doctor <campaign>`.

## Where it runs

- bulk.yml discover/Plan: `resolve <campaign> any` -> `bulk/plan.py --spec` (min/max length, finish_thought, cuts.ending, hashtags).
- bulk.yml render (matrix job and every render job): `bulk.refinish` applies finish_thought + cuts.ending to plans made
  before them (words only, identical in both jobs, so the footage segment key covers the new span).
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

Run-4 fixes (2026-12-23, run 51326272201; owner rule: a video is never cropped):
- One player = one target: a ScreenParser Video box that overlaps a media block / Image box (>= 60 % of the smaller,
  same rows) takes their union (c6: Video 626-1025 was only part of the 625-1170 player); motion of either part counts.
- A post media's crop content = media + author line + the post column's width (when the column is <= 1.6 x the media).
- A segment's crop size holds EVERY sample's target (the widest per-sample crop), not the median box's.
- Fit inside: when the panel-aspect crop cannot hold a Video / Media whole (tall vertical video in a short panel, c2
  seg 1), the crop is the content box itself, shown whole at s = min(1080 / w, panel_h / h, zoom.max), centred over a
  blurred, slightly darkened fill of the same crop (`render_bridge.fit_tail`); no letterbox bars. Segment / target
  records carry `fit` {s, ox, oy, fill}; output check `zoom` reports that scale.
- Cam rect from pixels (`focus.refine_cam`, median over the stills): uniform page / border / letterbox rows and columns
  at the cam box edges are trimmed, cam pixels just outside the box are taken in up to the next uniform line. The cam
  crop (`render_bridge.cam_crop`) stays inside it with even rounding inward; the window crop keeps `CAM_GUARD` (1 px)
  from it, region bounds rounded inward (c3/c4/c5: 6-10 white rows on top of the cam panel; c4: 3 px of cam in the window).
- Output check `edge_band` (REVIEW): flat band >= 3 px at any edge of the cam panel (progress-bar rows skipped when the
  plan draws one); pad band (level != the page background) at an edge of the lower panel; foreign strip (3-12 px of
  another picture) at its side edges. `window_edges` checks each target sample against the window the clip really shows
  at that moment (source clock -> plan clips -> output clock -> rendered segment); moments the edit cut out are listed
  under `not_shown`; issues name `t_src` and the output time.
- Centred content column (owner 2026-12-23, run 51380791886 c6: post flush left, divider + sidebar sliver on the right):
  `framing.center_content` (default true), `framing.margin_pct` (0.03 of the crop width per side), `framing.min_margin_px`
  (6 source px). Per sample `focus.content_extent` finds the post's exact x-extent in pixels (content columns joined over
  gaps < 28 px from the target outwards; a thin vertical page line = divider / sidebar border, or a wider empty gap, ends
  it, so the cursor / sidebar never count; rows the cam covers are left out when the scan passes the cam's edge); one
  median extent per segment. `crop_for(centre=...)` centres the crop on it: w = column + 2 m (wider only for zoom.max or
  the content height at the panel aspect), source px only between the walls and <= m beyond the content, the rest of the
  width page-colour fill (`side_fill` {l, r, color}; `render_bridge._src_crop`: crop + pad), so margins stay equal. The
  crop may start left of the cam region's edge when its rows are clear of the cam. A video is never cut (walls drop
  before that). Fit-inside segments keep their blurred fill. No pixels / no page background -> old crop.
- Output check `content_centered` (REVIEW): per sampled frame whose lower panel is a page (>= 35 % page background;
  title / caption bands masked): |left - right margin| > max(12 px, 2 % width), content within 3 px of a side edge, a
  divider / border line or foreign content (sidebar sliver, neighbour) between the content and a side within 12 % of the
  width. REVIEW when >= 2 checked frames (or every checked frame when fewer) show an issue; SKIPPED when none is a page.

## Endings (2026-12-23, `cuts.ending`)

Clips end the way good clippers end them: on a finished sentence, with the payoff / reaction kept, a short breath of
room, and a soft audio fade; never on "and", "like", "into" or the first sound of the next sentence.

1. End search (`bulk/endings.py`, run in `bulk/plan.py` after finish_thought, and by `bulk.refinish` on render-only runs
   for plans made before it). Every word end from `max_trim_s` before to `max_extend_s` after the planned end is scored:
   `+` sentence end (punctuation and / or a pause >= `sentence_gap_s`), `+` reaction right after it (a short utterance of
   reaction words / phrases, e.g. "bro", "no way", "what"; at plan time also a loud or laughter burst without words in the
   per-second audio of signals.json) kept up to `reaction_max_s`, `+` conclusion phrase, `+` long pause after
   (>= `long_pause_s`); `-` dangling last word / phrase (conjunction, preposition, article, filler, auxiliary, "you know";
   an ASR full stop after it does not make it an ending), `-` extending into a new topic / setup ("so anyway", "okay so",
   "let's", "next" ...) or past a pause >= `topic_gap_s`, `-` next word continues the thought ("because", "so"), `-` tail
   shorter than `min_tail_s`, `-` distance from the planned end. Cuts only at word ends (never inside a word). The best
   must fit `cuts.max_len` (tail included): otherwise the start moves to a later clean sentence start in the first beat
   (`trim_start`), else the best ending that fits is used and the clip is flagged (`limited_by_max_len`). A trim never
   takes a clip under `cuts.min_len`. Lexicon: `presets/_default/endings.json`; a campaign adds `extra_<list>` entries in
   `presets/<campaign>/endings.json` (and `remove_dangling_last`).
2. Tail: cut = last word (or reaction) end + `tail_s`, shortened so it stops >= `guard_s` before the next word.
3. Render (`bulk/render_bridge.py`): before compiling, the end is pulled back to >= `guard_s` before the next word if the
   engine's edge padding moved it; style `loop` picks the end frame closest to the first frame (else clean, noted); then
   the engine's ffmpeg graph gets `afade=t=out` before the final audio label (after loudnorm / limiter; the engine's
   second loudness pass only applies a constant gain) and, for `fade` / `video_fade_s > 0`, `fade=t=out` on the video.
   The report (times, filters; no text) is `framing.json spec_applied[].ending`.
4. QA `ending` (spec on): PASS only when the last word ends a sentence (not dangling), a tail >= `min_tail_s` follows,
   the cut is >= `guard_s` before the next word and inside no word, the audio fade was applied, and (measured on the clip)
   the last 30 ms are >= 12 dB below the level before the fade and the tail is not at speech level unless a reaction was
   kept. Otherwise REVIEW with every reason. Evidence carries times, levels and the word class only. Spec off: the earlier
   check (conjunction / filler last word, or no punctuation with speech < 1 s after the cut).

Logs: `bulk.refinish` prints per clip only status, times, tail, score, word class, review count (no transcript text).

| what | per run (`overrides`) | campaign.json |
|---|---|---|
| switch off | `cuts.ending.enabled=false` | `"cuts": {"ending": {"enabled": false}}` |
| style | `cuts.ending.style=fade` (or `clean`, `loop`) | `"cuts": {"ending": {"style": "fade"}}` |
| tail / fades | `cuts.ending.tail_s=0.4,cuts.ending.audio_fade_s=0.3,cuts.ending.video_fade_s=0.3` | same keys nested |
| search window | `cuts.ending.max_extend_s=5,cuts.ending.max_trim_s=2` | |
| reaction | `cuts.ending.reaction_max_s=3` | |

## Keys

Reader = module that reads the key. RESERVED = documented, not built: when switched on it shows in `spec_unhonoured`.

| key | type | default | meaning | reader |
|---|---|---|---|---|
| `version` | string | `"ucl-campaign-1"` | schema version tag | - |
| `campaign` | string | `"_default"` | campaign folder name (set by resolve) | - |
| `kind` | string | `"generic"` | free label of the campaign kind (e.g. facecam_screen_stream, podcast) | docs only |
| `type` | string | `""` | campaign type preset `presets/_types/<type>/campaign.json` layered between _default and the campaign (react_facecam_screen, irl, podcast, gaming, talking_head, sports); run override `type=<t>` | spec.resolve |
| `output.aspect` | string one of 9:16, 16:9, 1:1, 4:5 | `"9:16"` | output format; the repo renderer draws all four (layouts adapt, text positions per format, docs/TEXT.md); the engine path renders 9:16 only (other values listed in spec_unhonoured there). Non-9:16 clips are REVIEW (`output_format`: QA geometry is measured for 9:16) | bulk/edl.py, bulk/render; spec_unhonoured on the engine path |
| `output.width` | number range 240..4096 | `1080` | output width px (engine renders 1080) | spec_unhonoured if != 1080 |
| `output.height` | number range 240..4096 | `1920` | output height px (engine renders 1920) | spec_unhonoured if != 1920 |
| `output.facecam_screen_by_format.9:16` | string one of stack, full_source | `"stack"` | facecam_screen layout at 9:16: cam panel on top + window below | bulk/render/layouts.adapt |
| `output.facecam_screen_by_format.16:9` | string one of stack, full_source | `"full_source"` | at 16:9: the whole source frame (cam already in it) fitted to 1920x1080 | bulk/render/layouts.adapt |
| `output.facecam_screen_by_format.1:1` | string one of stack, full_source | `"stack"` | at 1:1: cam panel (share capped by output.cam_max_share) + window | bulk/render/layouts.adapt |
| `output.facecam_screen_by_format.4:5` | string one of stack, full_source | `"stack"` | at 4:5: cam panel + window | bulk/render/layouts.adapt |
| `output.cam_max_share` | number range 0.15..0.7 | `0.42` | stack layouts outside 9:16: the cam panel takes at most this share of the frame height | bulk/render/layouts.adapt |
| `platform.targets` | list | `["tiktok", "reels", "shorts"]` | platforms whose UI safe zones text must avoid (union of their zones) | placement.safe_margins |
| `platform.safe_zones` | object | `{"tiktok": {"top": 130, "bottom": 420, "left": 40, "right...` | per platform {top,bottom,left,right} px covered by app UI on 1080x1920 (approximate) | placement.safe_margins |
| `platform.length_targets` | object | `{"tiktok": [10, 70], "reels": [10, 90], "shorts": [10, 60]}` | RESERVED per-platform length windows [min,max] s | not read (cuts.min_len/max_len are used) |
| `language.captions` | string one of source | `"source"` | RESERVED caption language; 'source' = as spoken | not read |
| `language.translate_to` | string | `""` | RESERVED translation target | spec_unhonoured if set |
| `discovery.target_per_hour` | number range 0..200 | `10` | mirror of discovery.json: target clips per hour of stream | bulk/discover.py reads discovery.json |
| `discovery.max_per_hour` | number range 0..500 | `30` | mirror of discovery.json: cap per hour | bulk/discover.py reads discovery.json |
| `discovery.floor` | number range 0..10 | `1.2` | mirror of discovery.json: score floor | bulk/discover.py reads discovery.json |
| `discovery.extra_cues` | object | `{}` | mirror of discovery.json: extra cue words per category | bulk/discover.py reads discovery.json |
| `moments.enabled` | bool | `false` | moment-first ingest may run for this campaign (bulk/moments; stage=moments); the discover stage does not read it | bulk.moments |
| `moments.max_moments` | number range 1..200 | `20` | most moments kept (best score first) | bulk/moments/score.py |
| `moments.min_score` | number range 0..10 | `0.35` | fused score a peak needs (signals normalised 0-1, times their weights) | bulk/moments/score.py |
| `moments.peak_gap_s` | number range 5..600 | `30` | two peaks closer than this are one moment | bulk/moments/score.py |
| `moments.pad_before_s` | number range 0..120 | `25` | window starts this long before the peak (setup); viewer-clip edges extend it | bulk/moments/score.py |
| `moments.pad_after_s` | number range 0..120 | `12` | window ends this long after the peak (reaction) | bulk/moments/score.py |
| `moments.min_window_s` | number range 5..600 | `25` | shortest fetch window | bulk/moments/score.py |
| `moments.max_window_s` | number range 10..1200 | `150` | longest fetch window | bulk/moments/score.py |
| `moments.merge_gap_s` | number range 0..120 | `8` | fetch windows closer than this are fetched once (merged) | bulk/moments/score.py + fetchplan.py |
| `moments.max_fetch_share` | number range 0.01..1 | `0.3` | fetch budget: windows cover at most this share of the source (lowest scores dropped) | bulk/moments/score.py |
| `moments.support_bonus` | number range 0..2 | `0.15` | score bonus per extra signal that agrees at the peak | bulk/moments/score.py |
| `moments.finders_v2` | bool | `false` | moments stage uses the finders-v2 pipeline (bulk/sources + bulk/finders: chat_heat, CED-tiny tags, audio_transient, faster-whisper speech, voice_gate, combine + merge) instead of collect + score; same output files; bulk.yml input `finders` (v1 / v2) overrides it per run | bulk/moments/fv2.py |
| `moments.v2_finders` | list of finder names | `["chat_heat", "laughs", "screams", "cheers", "audio_transient", "speech", "replay_heat"]` | finders run when finders_v2 is on and no campaign card names its own | bulk/moments/fv2.py |
| `moments.v2_speech_scope` | choice around \| all | `around` | speech (Whisper) only around the other finders' candidates, or the whole source | bulk/moments/fv2.py |
| `moments.signals.viewer_clips.enabled` | bool | `true` | viewer clips of the VOD (Twitch GQL, Kick clips API) | bulk/moments/series.py b_viewer_clips (+ collect.py) |
| `moments.signals.viewer_clips.weight` | number range 0..5 | `2.0` | weight | bulk/moments/score.py |
| `moments.signals.youtube_heatmap.enabled` | bool | `true` | YouTube Most replayed (yt-dlp heatmap, watch-page markers fallback) | bulk/moments/series.py b_youtube_heatmap (+ collect.py) |
| `moments.signals.youtube_heatmap.weight` | number range 0..5 | `1.5` | weight | bulk/moments/score.py |
| `moments.signals.youtube_heatmap.top_share` | number range 0.01..1 | `0.25` | only the hottest share of the heat segments count | bulk/moments/series.py b_youtube_heatmap (+ collect.py) |
| `moments.signals.chat_velocity.enabled` | bool | `true` | chat replay messages per second, robust z (Kick, Twitch, YouTube live chat) | bulk/moments/series.py b_chat_velocity (+ collect.py) |
| `moments.signals.chat_velocity.weight` | number range 0..5 | `1.2` | weight | bulk/moments/score.py |
| `moments.signals.chat_velocity.lag_s` | number range 0..30 | `6` | chat reacts this many s after the moment (shifted back) | bulk/moments/series.py b_chat_velocity (+ collect.py) |
| `moments.signals.comment_timestamps.enabled` | bool | `true` | timestamps viewers write in comments / the description (YouTube) | bulk/moments/series.py b_comment_timestamps (+ collect.py) |
| `moments.signals.comment_timestamps.weight` | number range 0..5 | `1.0` | weight | bulk/moments/score.py |
| `moments.signals.comment_timestamps.max_comments` | number range 0..20000 | `400` | comments read (yt-dlp getcomments) | bulk/moments/series.py b_comment_timestamps (+ collect.py) |
| `moments.signals.comment_timestamps.spread_s` | number range 0..60 | `8` | a timestamp marks this many s around it | bulk/moments/series.py b_comment_timestamps (+ collect.py) |
| `moments.signals.chapters.enabled` | bool | `true` | VOD chapters / markers (yt-dlp chapters) | bulk/moments/series.py b_chapters (+ collect.py) |
| `moments.signals.chapters.weight` | number range 0..5 | `0.3` | weight (weak: a chapter start is a topic, not a peak) | bulk/moments/score.py |
| `moments.signals.chapters.spread_s` | number range 0..60 | `6` | seconds after a chapter start that count | bulk/moments/series.py b_chapters (+ collect.py) |
| `moments.signals.transcript_keywords.enabled` | bool | `true` | cue words (bulk/discover.py lexicons) in platform captions (YouTube auto subs, no media) or a supplied transcript | bulk/moments/series.py b_transcript_keywords (+ collect.py) |
| `moments.signals.transcript_keywords.weight` | number range 0..5 | `0.8` | weight | bulk/moments/score.py |
| `moments.signals.transcript_keywords.lang` | string | `"en"` | caption language to read | bulk/moments/series.py b_transcript_keywords (+ collect.py) |
| `moments.signals.audio_energy.enabled` | bool | `false` | per-second loudness (RMS dBFS, robust z) from an AUDIO-ONLY low-bitrate stream | bulk/moments/series.py b_audio_energy (+ collect.py) |
| `moments.signals.audio_energy.weight` | number range 0..5 | `0.9` | weight | bulk/moments/score.py |
| `moments.signals.audio_energy.max_abr_kbps` | number range 8..320 | `64` | highest audio bitrate fetched | bulk/moments/series.py b_audio_energy (+ collect.py) |
| `moments.signals.audio_energy.allow_video_fallback` | bool | `false` | when the platform has no audio-only rendition (Kick HLS), allow the lowest video rendition (= a full low-res download; off by default) | bulk/moments/series.py b_audio_energy (+ collect.py) |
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
| `cuts.ending.enabled` | bool | `true` | payoff-aware ending: end search + tail + fade (section Endings); false = old cut, legacy QA ending check | endings.apply_to_clip (plan.py, refinish), render_bridge, qa_output.ending |
| `cuts.ending.style` | string one of clean, fade, loop | `"clean"` | clean (tail + audio fade) / fade (+ video fade, video_fade_s or 0.35 s) / loop (end frame closest to the first frame, 40 ms declick; none close -> clean, noted) | endings.render_cfg, render_bridge.ending_prepare |
| `cuts.ending.max_extend_s` | number range 0..30 | `8.0` | search window after the planned end | endings.candidates |
| `cuts.ending.max_trim_s` | number range 0..15 | `3.0` | search window before the planned end | endings.candidates |
| `cuts.ending.tail_s` | number range 0..3 | `0.5` | room kept after the last word (shortened when the next speech is closer) | endings.candidates |
| `cuts.ending.min_tail_s` | number range 0..1 | `0.12` | shortest acceptable tail (shorter -> score penalty, QA REVIEW) | endings, qa_output.ending |
| `cuts.ending.guard_s` | number range 0.02..0.5 | `0.08` | the cut stops at least this long before the next word (no first phoneme of the next speech) | endings, render_bridge, qa_output.ending |
| `cuts.ending.audio_fade_s` | number range 0..2 | `0.25` | audio fade-out at the end (never longer than the tail) | render_bridge.install_endings |
| `cuts.ending.video_fade_s` | number range 0..3 | `0.0` | video fade-out (0 = off; style fade uses 0.35 when 0) | render_bridge.install_endings |
| `cuts.ending.reaction_max_s` | number range 0..6 | `2.5` | longest reaction (laugh / "bro no way") kept after the punchline | endings._reaction_after |
| `cuts.ending.sentence_gap_s` | number range 0.1..2 | `0.35` | a pause this long after a word = sentence end (prosody) | endings, qa_output.ending |
| `cuts.ending.long_pause_s` | number range 0.2..5 | `0.6` | a pause this long after the end = bonus | endings.candidates |
| `cuts.ending.topic_gap_s` | number range 0.3..10 | `1.2` | extending past a pause this long = new topic (penalty) | endings.candidates |
| `cuts.ending.trim_start` | bool | `true` | when the best ending exceeds cuts.max_len, trim the start to a later clean sentence start in the first beat (else keep and REVIEW) | endings.apply_to_clip |
| `cuts.ending.loop_min_sim` | number range 0.5..1 | `0.9` | style loop: smallest end-frame / first-frame similarity (normalised correlation, 32x18 grey source frames) | endings.loop_pick |
| `cuts.ending.snap.enabled` | bool | `false` | repo renderer only, before render: an end / start inside a word, with a tail < min_tail_s or < guard_s before the next word moves to the nearest clean pause (word gap holding tail + guard, quiet in the audio), sentence ends first (type react_facecam_screen: on) | render_bridge.ending_prepare -> endings.snap |
| `cuts.ending.snap.start` | bool | `true` | also snap the clip start (first word whole, previous word not bleeding in) | endings.snap |
| `cuts.ending.snap.end` | bool | `true` | snap the clip end | endings.snap |
| `cuts.ending.snap.max_move_s` | number range 0.1..6 | `2.5` | furthest an edge may move | endings.snap |
| `cuts.ending.snap.quiet_db` | number range 3..40 | `14` | a pause counts as clean when its audio is this many dB below the clip's speech level | endings.snap |
| `captions.enabled` | bool | `true` | speech captions on/off (title independent) | spec_apply; qa caption_layer SKIPPED when off |
| `captions.style` | string | `"seam_highlight"` | caption style name from the registry (caption_styles.json) | spec_apply -> caption_styles |
| `captions.words_per_page` | number range 1..12 | `3` | words per page (registry styles; engine seam_highlight fixed at 3) | caption_styles._style |
| `captions.case` | string one of style, upper, lower, sentence, asis | `"style"` | style / upper / lower / sentence / asis | caption_styles |
| `captions.position` | string one of auto, seam, top, upper_third, center, lower_third, bottom, custom | `"auto"` | auto (free-space placement) / seam / named position (text.positions, % of the frame per format) / custom (x_pct, y_pct) | spec_apply + textspec + placement; bulk/render (other formats, auto_avoid) |
| `captions.x_pct` | number range 0..100 | `50` | position custom: centre x, % of the frame width | textspec.resolve_xy |
| `captions.y_pct` | number range 0..100 | `70` | position custom: centre y, % of the frame height | textspec.resolve_xy |
| `captions.position_by_format.9:16` | string | `""` | position at 9:16 ('' = captions.position) | textspec.position |
| `captions.position_by_format.16:9` | string | `"bottom"` | position at 16:9 | textspec.position |
| `captions.position_by_format.1:1` | string | `"bottom"` | position at 1:1 | textspec.position |
| `captions.position_by_format.4:5` | string | `"lower_third"` | position at 4:5 | textspec.position |
| `captions.auto_avoid` | bool | `false` | repo renderer: move the captions to the nearest clear zone when a face, the focus target or page text is under them | bulk/render/avoid.py |
| `captions.mode` | string one of style, word_highlight, phrase, plain | `"style"` | style (as the caption style is) / word_highlight (spoken word highlighted, 3 words) / phrase (no highlight, 7 words on 2 lines) / plain (no highlight, no animation, 4 words); the engine look seam_highlight is drawn as its registry twin karaoke_pop when a mode is set | spec_apply -> caption_styles._style |
| `captions.max_lines` | number range 1..3 | `1` | lines per caption page (registry styles; wordbox highlight keeps 1) | caption_styles.draw |
| `captions.max_words` | number range 0..12 | `0` | words per page (0 = words_per_page / the mode's) | textspec.caption_mode |
| `captions.emoji.enabled` | bool | `true` | emoji next to caption pages (PNG overlays) | spec_apply / caption_styles.draw |
| `captions.emoji.per_page_max` | number range 0..3 | `1` | emoji per page (1 drawn; >1 listed unhonoured; 0 = off) | spec_apply |
| `captions.emoji.source` | string one of keywords, llm_tag, none | `"keywords"` | keywords (emoji_map.json) / llm_tag (planner's tags only) / none | spec_apply |
| `captions.highlight.word` | string | `"style"` | spoken-word colour: style / palette name (registry styles) | caption_styles |
| `captions.highlight.key` | string | `"red"` | key-word (red) colour | caption_styles |
| `captions.font` | string | `"style"` | style / font id from fonts.json (unknown id = validation error; not installed on the runner -> engine font, listed unhonoured) | caption_styles._cap_font |
| `captions.weight` | string one of style, regular, medium, semibold, bold, extrabold, black | `"style"` | picks the sibling weight file of the same family when the library has it (else the named file, no faux bold) | caption_styles.font_info |
| `captions.size` | number range 0..250 | `0` | caption size in px (0 = style) | caption_styles._style |
| `captions.colour.text` | string | `"style"` | text colour: style / palette name | caption_styles._style |
| `captions.colour.stroke` | string | `"style"` | stroke (outline) colour: style / palette name | caption_styles._style |
| `captions.stroke_px` | number range -1..30 | `-1` | stroke width px (-1 = style) | caption_styles._style |
| `captions.background` | string one of style, none, box | `"style"` | style / none (no plate) / box (dark box behind each page) | caption_styles._style |
| `captions.animation` | string one of style, none, pop, bounce, fade, karaoke | `"style"` | style / none / pop / bounce / fade / karaoke | caption_styles.draw |
| `captions.red_cap` | number range 0..10 | `2` | max red key words per clip | spec_apply |
| `title.enabled` | bool | `true` | hook title on/off | spec_apply |
| `title.text_source` | string one of hook, auto, fixed, none | `"hook"` | hook = auto (planner headline through the title gate) / fixed (title.text, the owner's words, not gated) / none | spec_apply |
| `title.style` | string | `"clean_card"` | title style id from text_styles.json (list: "Fonts and text styles") | spec validation; caption_styles.title_box |
| `title.font` | string | `"style"` | style / font id from fonts.json (unknown id = validation error); missing on the runner -> DejaVu Sans bold (never the caption font) | caption_styles._title_font |
| `title.weight` | string one of style, regular, medium, semibold, bold, extrabold, black | `"style"` | picks the sibling weight file of the same family when the library has it | caption_styles.font_info |
| `title.size` | number range 0..200 | `0` | title size px (0 = style; shrinks for 3 lines / long text, never overflows) | caption_styles._title_lines |
| `title.case` | string one of style, as_is, upper, lower, sentence, title | `"style"` | style / as_is / upper / sentence / title; sentence and title keep known names (titles.json entities, screen words) | spec_apply -> titles.recase |
| `title.colour.text` | string | `"style"` | text colour: style / palette name | caption_styles.title_style |
| `title.colour.box` | string | `"style"` | card colour: style / palette name | caption_styles.title_style |
| `title.colour.stroke` | string | `"style"` | stroke colour: style / palette name | caption_styles.title_style |
| `title.stroke_px` | number range -1..20 | `-1` | stroke px (-1 = style) | caption_styles.title_box |
| `title.background` | string one of style, card, shadow, outline, none | `"style"` | card (solid rounded box) / shadow (soft drop shadow) / outline / none | caption_styles.title_box |
| `title.highlight.words` | string one of style, none, numbers, concrete, longest, last_word | `"style"` | words drawn in the highlight colour: none / numbers / concrete (names + numbers; caps text: numbers else longest) / longest (longest non-stopword) / last_word | caption_styles.title_box |
| `title.highlight.colour` | string | `"style"` | highlight colour: style / palette name | caption_styles.title_style |
| `title.distinct_from_captions` | bool | `true` | validation error when title and captions resolve to the same font (owner rule 2026-12-23) | spec.check_resolved |
| `title.rules.max_chars` | number range 10..120 | `60` | title gate: max characters | titles.evaluate |
| `title.rules.min_words` | number range 1..10 | `4` | title gate: min words | titles.evaluate |
| `title.rules.max_words` | number range 2..25 | `12` | title gate: max words | titles.evaluate |
| `title.rules.min_score` | number range -20..50 | `3.0` | title gate: min score (numbers 3, names 2, other proper nouns 1.5, specific words 0.8, generic -2, empty phrase -3) | titles.evaluate |
| `title.rules.require_concrete` | bool | `true` | reject a title with no number / name and < 3 specific words | titles.evaluate |
| `title.rules.support_min` | number range 0..1 | `0.6` | share of the title's specific words that must be said or shown (QA title_text; numbers and names must all be) | titles.evaluate |
| `title.rules.reject_generic` | bool | `true` | reject hype words (crazy, insane, honestly ...) without 2 specific words | titles.evaluate |
| `title.rules.on_reject` | string one of replace, drop, keep | `"replace"` | render gate on a rejected title: replace (best passing candidate from the clip's words, else none) / drop / keep (QA REVIEW) | spec_apply.title_text |
| `title.emoji.enabled` | bool | `false` | emoji in the title as PNG overlays (keyword map) | spec_apply / caption_styles.title_emoji |
| `title.emoji.max` | number range 0..3 | `1` | emoji count (<= 2 drawn) | spec_apply |
| `title.emoji.source` | string one of keywords, none | `"keywords"` | keywords / none | spec_apply |
| `title.placement` | string one of auto_free_space, seam, fixed | `"auto_free_space"` | auto_free_space (placement) / seam (old rule) / fixed (fixed_y) | spec_apply + placement |
| `title.fixed_y` | number range 0..1920 | `0` | centre y for placement fixed | spec_apply |
| `title.max_lines` | number range 1..4 | `2` | max title lines | caption_styles.title_box |
| `title.duration` | string one of whole_clip, intro | `"whole_clip"` | whole_clip / intro (the engine headline span, ~3.8 s); both drawn as title_box in the title style | spec_apply |
| `title.text` | string | `""` | the owner's title (text_source fixed; per clip: text.clips / texts.json, docs/TEXT.md) | spec_apply |
| `title.position` | string one of auto, top, upper_third, center, lower_third, bottom, custom | `"auto"` | auto = the placement rule (title.placement, unchanged) / named position (text.positions) / custom (x_pct, y_pct) | spec_apply + textspec; bulk/render (other formats) |
| `title.x_pct` | number range 0..100 | `50` | position custom: centre x, % of the width | textspec.resolve_xy |
| `title.y_pct` | number range 0..100 | `15` | position custom: centre y, % of the height | textspec.resolve_xy |
| `title.position_by_format.9:16` | string | `""` | position at 9:16 ('' = title.position) | textspec.position |
| `title.position_by_format.16:9` | string | `"top"` | position at 16:9 | textspec.position |
| `title.position_by_format.1:1` | string | `"top"` | position at 1:1 | textspec.position |
| `title.position_by_format.4:5` | string | `"top"` | position at 4:5 | textspec.position |
| `title.auto_avoid` | bool | `false` | repo renderer: when a face, the focus target, page / tweet text or a chart is under the title, move it to the nearest clear zone (no clear zone: least covered, reported); type react_facecam_screen: on | bulk/render/avoid.py |
| `text.positions.9:16` | object | `{"top": 14, "upper_third": 30, "center": 50, "lower_third": 66, "bottom": 74}` | named positions at 9:16: text centre y, % of the height (inside the platform safe zones) | textspec.pct |
| `text.positions.16:9` | object | `{"top": 11, ...}` | named positions at 16:9 | textspec.pct |
| `text.positions.1:1` | object | `{"top": 11, ...}` | named positions at 1:1 | textspec.pct |
| `text.positions.4:5` | object | `{"top": 11, ...}` | named positions at 4:5 | textspec.pct |
| `text.margin_pct` | number range 0..20 | `4` | outside 9:16: text keeps this % of the frame clear at every edge | textspec.margins |
| `text.avoid.probe_frames` | number range 2..24 | `8` | auto-avoid: frames of the rendered layout looked at (spread over the text's time) | bulk/render/avoid.py |
| `text.avoid.busy_max` | number range 0..0.6 | `0.02` | auto-avoid: a zone is clear when at most this share of the text box's rows lies over text / chart rows of the screen (page panel; a camera picture does not count) | bulk/render/avoid.py |
| `text.avoid.step_px` | number range 2..64 | `8` | auto-avoid: search step | bulk/render/avoid.py |
| `text.avoid.avoid_faces` | bool | `true` | auto-avoid: faces (framing.json, cam and window) are never covered when a clear zone exists | bulk/render/avoid.py |
| `text.avoid.avoid_focus` | bool | `true` | auto-avoid: the focus target (tweet media, chart, video) counts as covered | bulk/render/avoid.py |
| `text.avoid.avoid_page_text` | bool | `true` | auto-avoid: busy pixels (text, chart lines) count as covered | bulk/render/avoid.py |
| `text.items` | list | `[]` | owner text on every clip: [{text, t0, t1 (omit = whole clip), position, x_pct, y_pct, style (title style id), size, colour, auto_avoid}] | spec_apply -> caption_styles.text_item |
| `text.file` | string | `"texts.json"` | per-clip text file in presets/<campaign>/ (docs/TEXT.md) | textspec.load_file |
| `text.clips` | object | `{}` | open map clip key (c3, 3, *) -> {title, captions, items}; run override `text.clips.c3.title.text=...` | textspec.clip_block |
| `overlays.enabled` | bool | `true` | master switch: false removes everything drawn on the picture (captions, title, all graphics, emoji) | spec_apply; QA caption/title checks SKIPPED |
| `name_tag.enabled` | bool | `false` | engine name badge | spec_apply (removes when false) |
| `meter.enabled` | bool | `true` | engine meter graphic (label + % bar), when the planner makes one | spec_apply |
| `emoji_inline.enabled` | bool | `true` | engine stand-alone emoji graphic (not caption / title emoji) | spec_apply |
| `flash.enabled` | bool | `true` | engine white flash at a cut | spec_apply |
| `zoom_punch.enabled` | bool | `true` | engine whole-frame punch zoom at a beat | spec_apply |
| `splash_insert.enabled` | bool | `true` | engine Remotion splash overlay | spec_apply |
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
| `framing.layout_for` | object | `{"facecam_screen": "facecam_screen"}` | open map footage type -> layout (bulk/layouts.py); an unmapped type keeps the old route (marked engine fallback); the layout must be enabled | framing/registry.route |
| `framing.layouts.facecam_screen.enabled` | bool | `true` | cam on top + screen window (rendered by render_bridge) | framing/registry.layout_for |
| `framing.layouts.full_frame.enabled` | bool | `false` | 9:16 crop following the main live face (IRL, landscape talking head); geometry only, render pending | framing/methods/full_frame.py |
| `framing.layouts.full_frame.pan_px_s` | number range 20..3000 | `350` | max pan speed source px/s | full_frame |
| `framing.layouts.full_frame.hold_frac` | number range 0..0.5 | `0.08` | dead zone, share of the crop width | full_frame |
| `framing.layouts.podcast_split.enabled` | bool | `false` | two speakers stacked / active speaker; geometry only, render pending | framing/methods/podcast_split.py |
| `framing.layouts.podcast_split.mode` | string one of split, active_speaker | `"split"` | split (two 1080x960 panels) / active_speaker (needs activity data, else split) | podcast_split |
| `framing.layouts.podcast_split.switch_min_s` | number range 0.5..30 | `2.0` | shortest time between speaker switches | podcast_split |
| `framing.layouts.gaming_facecam.enabled` | bool | `false` | facecam panel + gameplay crop on the action; geometry only, render pending | framing/methods/gaming_facecam.py |
| `framing.layouts.gaming_facecam.cam_frac` | number range 0.15..0.5 | `0.3` | cam panel share of the output height | gaming_facecam |
| `framing.layouts.gaming_facecam.cam_position` | string one of top, bottom | `"top"` | cam panel position | gaming_facecam |
| `framing.layouts.passthrough.enabled` | bool | `false` | vertical-native source scaled to 1080 wide; geometry only, render pending | framing/methods/passthrough.py |
| `framing.layouts.passthrough.fit` | string one of blur_pad, black_pad, crop | `"blur_pad"` | pad (blurred / black) or crop when the aspect differs | passthrough |
| `framing.layouts.sports_follow.enabled` | bool | `false` | 9:16 crop following the action; geometry only, render pending | framing/methods/sports_follow.py |
| `framing.layouts.sports_follow.pan_px_s` | number range 20..3000 | `500` | max pan speed source px/s | sports_follow |
| `framing.layouts.sports_follow.hold_frac` | number range 0..0.5 | `0.12` | dead zone, share of the crop width | sports_follow |
| `framing.zoom.mode` | string one of none, fit_content | `"none"` | none (native scale) / fit_content = zoom-to-focus: per sample the focus target (framing/focus.py), per segment one crop (target + author line + margin, panel aspect), cut at a sentence end / word gap on a target change, pan on small moves | framing/focus.py, facecam_screen._focus_frame, render_bridge.segments_filter |
| `framing.zoom.max` | number range 1.0..3.0 | `2.0` | largest scale (1.0-3.0) of every segment; verified per segment by qa_output zoom (tjr: 2.5) | focus.crop_for, qa_output.zoom_check, verdict |
| `framing.zoom.min` | number range 1.0..3.0 | `1.0` | smallest scale | facecam_screen.py |
| `framing.zoom.margin_px` | number range 0..200 | `16` | legacy (pre-focus fit_content); zoom-to-focus uses `framing.focus.margin_frac` | - |
| `framing.zoom.min_fit` | number range 0.5..1.0 | `1.0` | repo renderer only: a target wider than the window at scale 1 (chart / page column) is shown whole down to this scale over a blurred fill instead of being cut (1.0 = off; type react_facecam_screen 0.8) | focus.crop_for (fit_wide), render_bridge |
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
| `render.engine` | engine \| repo | `engine` | who makes the final video: the encrypted engine (default) or bulk/render executing the clip's EDL (docs/EDL.md); bulk.yml input `render_engine` overrides it for one run | bulk/render_bridge.py |
| `render.threads` | int range 0..64 | `0` | ffmpeg threads of the repo renderer (0 = all cores) | bulk/render |
| `render.two_pass_loudness` | bool | `true` | repo renderer: measure loudness first (audio only), then apply loudnorm with the measured values + limiter | bulk/render |
| `render.static_motion.enabled` | bool | `false` | repo renderer: slow vertical drift inside a small zoom on spans where a panel's picture stands still (the freeze rule's metric); declared in the EDL effects; type react_facecam_screen: on | bulk/render/avoid.static_spans + fx.static_motion |
| `render.static_motion.zoom` | number range 1.005..1.2 | `1.03` | zoom that gives the drift its room | bulk/render/fx.py |
| `render.static_motion.speed_px_s` | number range 4..80 | `16` | drift speed (output px/s) | bulk/render/fx.py |
| `render.static_motion.min_static_s` | number range 0.3..5 | `1.0` | still spans at least this long get the drift (the freeze rule REVIEWs from 1.0 s) | bulk/render/avoid.py |
| `render.static_motion.diff_max` | number range 0.05..2 | `0.25` | still = mean abs grey diff per frame below this on the 135x240 grid (the freeze rule's threshold) | bulk/render/avoid.py |
| `render.edge_text.enabled` | bool | `true` | repo renderer, facecam_screen: a text line cut by a panel's crop edge leaves the picture (cam crop trimmed past it, same aspect; the window moved, y only and eased, while a line is cut at its top / bottom edge so the line is wholly in or out of view); measured on the source at the EDL crop rects; QA edge_text checks it | bulk/edgetext.py via bulk/render |
| `render.edge_text.fps` | number range 1..10 | `4` | source samples per second the cut lines are measured on | bulk/edgetext.py |
| `render.edge_text.max_trim_frac` | number range 0..0.4 | `0.2` | largest share of the cam crop height the trim may take (more: left as is, QA edge_text REVIEW) | bulk/edgetext.py |
| `render.edge_text.window_move` | bool | `true` | move the window past a line cut at its top / bottom edge (off: only the cam is trimmed) | bulk/edgetext.py |
| `render.edge_text.max_move_frac` | number range 0..0.3 | `0.08` | largest window move as a share of its height (more: left as is, QA edge_text REVIEW) | bulk/edgetext.py |
| `render.static_motion.whole_frame` | bool | `true` | still spans also measured on the whole frame (the engine freeze rule's own panel: no manifest panels); such a span drifts every panel (run 51925749778 c2) | bulk/render/avoid.py |
| `render.static_motion.calibrate` | bool | `true` | the drift moves in whole steps sized on the probe so one step moves the whole frame's 135x240 grid mean past `diff_max` (a sparse page needs more than 1 px) | bulk/render/avoid.calibrate_step + fx.static_motion |
| `render.static_motion.max_step_px` | number range 1..24 | `8` | largest drift step (output px) | bulk/render |
| `render.static_motion.max_rounds` | number range 1..5 | `3` | renders at most: after each, the drawn clip is measured as the freeze rule does (whole frame, every frame); still runs left -> steps x2 or new spans, render again | bulk/render |
| `render.static_motion.trim_uncleared` | bool | `true` | a whole-frame still run >= the freeze FAIL length that drift cannot clear is cut from the plan at word gaps (plan + EDL rebuilt, one more render; never mid-word) | bulk/stilltrim.py via render_bridge |
| `render.static_motion.max_trim_s` | number range 0..10 | `4.0` | most seconds such a cut may remove | bulk/stilltrim.py |
| `render.window_frame.enabled` | bool | `true` | repo renderer, facecam_screen: window segments re-framed on the source picture with QA content_centered's own measurement: content centred, neighbours (sidebar / watchlist / divider / cam) out or page-coloured, a big text line cut at the window's left / right edge taken wholly in (shift or widen; shown whole over the page colour when needed); kept only when the QA view improves | bulk/winframe.py via bulk/render |
| `render.window_frame.min_scale` | number range 0.5..1.0 | `0.8` | smallest window scale a widening may reach (more content than that: left as is, QA reports it) | bulk/winframe.py |
| `render.window_frame.max_scale` | number range 1.0..3.0 | `2.5` | largest scale a narrower fit crop may reach (capped by `framing.zoom.max`) | bulk/winframe.py |
| `render.window_frame.margin_pct` | number range 0..0.2 | `0.03` | side margin as a share of the crop width | bulk/winframe.py |
| `render.window_frame.min_margin_out_px` | number range 0..100 | `12` | side margin at least this many output px | bulk/winframe.py |
| `render.window_frame.max_spread_px` | number range 0..200 | `24` | content edges spread over a segment's samples up to this (output px) are joined (widest); more: the median | bulk/winframe.py |
| `render.crop_border.enabled` | bool | `true` | repo renderer, face_crop / blur_fit / full_source: flat source rows at the frame edge measured inside the columns the crop shows (QA edge_band's flatness rule) and cut off (run 51925749778 c1: 5-px near-white top band) | bulk/render/border.py |
| `render.fx.enabled` | bool | `false` | master switch of the repo renderer's edit effects | bulk/edl.py |
| `render.fx.punch_in.enabled` | bool | `false` | scale-in to `scale` over `ease_ms` (op built; no trigger planner yet -> spec_unhonoured) | bulk/edl.py |
| `render.fx.punch_in.scale` | number range 1..1.6 | `1.12` | punch-in scale | bulk/render/fx.py |
| `render.fx.punch_in.ease_ms` | number range 0..1000 | `150` | punch-in ease | bulk/render/fx.py |
| `render.fx.shake.enabled` | bool | `false` | decaying shake (op built; no trigger planner yet -> spec_unhonoured) | bulk/edl.py |
| `render.fx.shake.amp_px` | number range 0..120 | `30` | shake amplitude px | bulk/render/fx.py |
| `render.fx.shake.freq_hz` | number range 1..60 | `18` | shake frequency | bulk/render/fx.py |
| `render.fx.shake.decay` | number range 0..30 | `6` | shake decay per second | bulk/render/fx.py |
| `render.fx.flash_fx.enabled` | bool | `false` | white flash (op built; no trigger planner yet -> spec_unhonoured) | bulk/edl.py |
| `render.fx.flash_fx.dur_s` | number range 0.02..1 | `0.12` | flash length | bulk/render/fx.py |
| `render.fx.flash_fx.opacity` | number range 0..1 | `0.85` | flash peak opacity | bulk/render/fx.py |
| `render.fx.grade.enabled` | bool | `false` | whole-clip colour grade (eq contrast / saturation / gamma) | bulk/edl.py |
| `render.fx.grade.contrast` | number range 0.5..2 | `1.08` | grade contrast | bulk/render/fx.py |
| `render.fx.grade.saturation` | number range 0..3 | `1.15` | grade saturation | bulk/render/fx.py |
| `render.fx.grade.gamma` | number range 0.3..3 | `1.0` | grade gamma | bulk/render/fx.py |
| `render.sfx.enabled` | bool | `false` | library sound effects (mixing built; no sound library yet -> spec_unhonoured); planner sfx cues are always mixed | bulk/edl.py |
| `render.sfx.library` | string | `""` | sound library manifest (none yet) | bulk/edl.py |
| `render.sfx.gain_db` | number range -40..6 | `-14` | library sfx gain | bulk/edl.py |
| `qa.checks.caption_ocr` | required \| advisory | `required` | EDL hook (repo renderer): caption band OCR vs EDL cue text | bulk/qa_output.py |
| `qa.checks.edge_text` | required \| advisory | `required` | EDL hook (repo renderer, facecam_screen): no text line cut by a cam / window crop edge left in view (REVIEW) | bulk/qa_output.py |
| `qa.checks.output_format` | required \| advisory | `required` | repo renderer: a non-9:16 output is REVIEW (QA geometry is 9:16) | bulk/qa_output.py |
| `qa.checks` | object | `{"face_in_cam": "required", "no_black_gap": "required", "...` | per output check: required / advisory (FAIL -> REVIEW, never PASS); face_in_cam, no_black_gap, caption_layer, screen_text locked required | qa_output.apply_policy |


### Caption style entry (`caption_styles.json` -> `styles.<name>`)

`font` (engine or a fonts.json id), `size` (css px; the page shrinks to `max_width_px`, default 940, measured with the
real font), `case` (upper/lower/sentence/asis), `max_words`, `max_chars`, `highlight` (word/fill/box/wordbox/none),
`colours` {text, highlight, key, outline, box_text} as palette names, `outline_px`, `shadow_y`, `shadow_blur` (only with
an outline; libass would blur the fill), `box` (null or {colour, alpha, pad}: opaque box behind the page), `plate`
({colour, alpha, radius, pad_x, pad_y}: rounded plate behind the page), `animation` (none/pop/bounce/fade/karaoke),
`pop` [start%, peak%, ms], `emoji` (inline_png/none), `position` (hint), `engine: true` = drawn by the engine's gfx_ass
(seam_highlight; only y, red words and the emoji map are honoured). Ids: see "Fonts and text styles".
Emoji: libass has no colour emoji, so caption and title emoji are PNG overlays (engine `emoji.png`), title emoji sit in
spaces reserved at the end of the title's last line.


## Fonts and text styles (2026-12-23)

The owner picks the look per campaign (`presets/<campaign>/campaign.json`) or per run (bulk.yml input `overrides`).
Previews (real render path, c5 zoom-to-focus stand-in frame): `docs/style_library/title_styles_sheet.jpg`,
`docs/style_library/caption_styles_sheet.jpg`, `docs/style_library/fonts_sheet.jpg`.

### Override syntax

| what | per run (`overrides`) | campaign.json |
|---|---|---|
| title style | `title.style=mrbeast` | `"title": {"style": "mrbeast"}` |
| caption style | `captions.style=word_box` (tjr: also `captions.enabled=true`) | `"captions": {"enabled": true, "style": "word_box"}` |
| font on any style | `title.font=anton`, `captions.font=bebas_neue` | `"title": {"font": "anton"}` |
| weight (sibling file) | `title.weight=black` | `"title": {"weight": "black"}` |
| size (em px, 0 = style) | `title.size=60`, `captions.size=90` | `"captions": {"size": 90}` |
| colours (palette names) | `title.colour.text=yellow`, `title.colour.box=navy`, `title.colour.stroke=black`, `title.highlight.colour=red`, `captions.colour.text=white`, `captions.colour.stroke=black`, `captions.highlight.word=green` | same keys nested |
| highlight words (title) | `title.highlight.words=longest` | |
| case | `title.case=upper`, `captions.case=lower` | |
| background | `title.background=card` (or shadow, outline, none), `captions.background=none` (or box) | |
| allow same family | `title.distinct_from_captions=false` | |

Example: `overrides = title.style=punchy_caps,title.font=bebas_neue,captions.enabled=true,captions.style=word_box,captions.highlight.word=yellow`.
Unknown style or font id -> validation error before the render (with a did-you-mean). Font ids also accept the family
spelling (`Inter Black`) and a bare family id (`inter` = its default weight). Swapping a condensed font (anton,
bebas_neue, barlow_condensed_*, instrument_serif) onto a style sized for a wide font keeps the style size: raise `title.size`.
CLI: `python -m bulk.spec styles [campaign]`, `python -m bulk.spec fonts`.

Palette: yellow, green, red, white, black, cyan, pink, orange, purple, ink, grey, lime, blue, cream, navy, mint, coral.

### Title styles (20, `presets/_default/text_styles.json`)

| id | font | look |
|---|---|---|
| `clean_card` | `montserrat_bold` | default 2026-12-23: clean bold sans, sentence case, white on a dark rounded card |
| `soft_shadow` | `montserrat_bold` | white bold sans, no box, soft dark shadow + thin outline |
| `white_box` | `montserrat_bold` | reference look (observed 7/7): white rounded box, black sentence-case text |
| `tiktok_stroke` | `poppins_extrabold` | TikTok look: white, thick black stroke, no box |
| `punchy_caps` | `anton` | uppercase condensed impact, black stroke, the longest word in yellow |
| `mrbeast` | `archivo_black` | MrBeast-style: heavy caps, very thick black stroke, hard shadow, names / numbers in yellow |
| `yellow_keyword` | `inter_black` | clean sentence case, one keyword pops in yellow |
| `two_tone` | `bebas_neue` | gradient-ish two-tone: tall caps, line 1 white, line 2 yellow |
| `lowercase_clean` | `outfit_bold` | all lowercase, no stroke, soft shadow (calm, modern) |
| `minimal` | `dm_sans_bold` | minimal: small sentence case, hairline shadow, no box |
| `editorial_serif` | `dm_serif_display` | editorial serif on a dark card (news / story clips) |
| `serif_light` | `instrument_serif` | tall editorial serif on a cream card, names in coral |
| `fraunces_bold` | `fraunces_black` | soft heavy serif, white with shadow, names in yellow |
| `marker_note` | `permanent_marker` | hand-written marker on a yellow sticky-note card |
| `comic_burst` | `bangers` | comic caps: yellow with thick black outline, names in white |
| `outline_card` | `sora_extrabold` | white card with a thick black border, black text (sticker look) |
| `news_bar` | `barlow_condensed_black` | breaking-news bar: condensed caps, white on red, square corners |
| `podcast_lower` | `manrope_extrabold` | podcast / interview: sentence case on a translucent dark card |
| `terminal` | `jetbrains_mono_extrabold` | mono terminal: lime lowercase on black (tech / coding clips) |
| `rounded_pop` | `fredoka_bold` | rounded friendly font on a purple pill card, names in yellow |

### Caption styles (22, `presets/_default/caption_styles.json`)

| id | font | look |
|---|---|---|
| `seam_highlight` | `engine` | engine default, drawn by gfx_ass itself (pages of 3, spoken word yellow, red key words, one inline emoji, dark plate). Honoured from the spec: position (y), red words, emoji map. Not honoured: font, case, words_per_page, animation, highlight colour. |
| `karaoke_pop` | `engine` |  |
| `boxed` | `engine` |  |
| `clean_white` | `plus_jakarta_sans_extrabold` | sentence case, white text, black outline, soft shadow; no highlight |
| `bold_box_pop` | `poppins_black` | upper case, the spoken word sits in a thick coloured outline box and pops |
| `minimal_lower` | `inter_bold` | small sentence-case lower third on a translucent dark plate |
| `comic_bangers` | `bangers` | playful gameplay / IRL look: Bangers, yellow spoken word, bounce |
| `tiktok_white` | `poppins_extrabold` | TikTok classic: sentence case, white, thick black stroke, no highlight |
| `yellow_pop` | `archivo_black` | uppercase, spoken word yellow and pops (keyword pop) |
| `word_box` | `outfit_black` | box per word: the spoken word sits on a green rounded box, white caps |
| `karaoke_fill` | `nunito_black` | karaoke fill: words turn cyan as they are spoken |
| `reveal_two_tone` | `inter_extrabold` | two-tone reveal: upcoming words grey, spoken words white (sentence case) |
| `mrbeast_caps` | `luckiest_guy` | MrBeast-style: chunky caps, very thick black stroke, spoken word green, bounce |
| `podcast_sub` | `plus_jakarta_sans_bold` | podcast subtitle: small sentence case on a dark translucent rounded plate, no highlight |
| `lowercase_soft` | `fredoka_semibold` | lowercase, hairline dark stroke, soft blurred shadow (calm vlog look) |
| `minimal_clean` | `sora_bold` | minimal: sentence case, hairline stroke, no box, no highlight |
| `impact_yellow` | `anton` | tall condensed impact caps, spoken word yellow |
| `bebas_cyan` | `bebas_neue` | Bebas tall caps, spoken word cyan |
| `marker_pop` | `permanent_marker` | hand-written marker caps, spoken word yellow |
| `serif_quote` | `dm_serif_display` | editorial serif sentence case, cream text, soft shadow, spoken word yellow |
| `plate_highlight` | `inter_black` | modern seam_highlight: heavy caps on a dark rounded plate, spoken word yellow |
| `terminal_type` | `jetbrains_mono_bold` | mono lowercase, lime spoken word on a black plate (tech clips) |

### Fonts (42 files, 26 families, 6.6 MB, `presets/_default/fonts.json`, files `fonts/`, licences `fonts/licenses/`)

| id | family | category | licence |
|---|---|---|---|
| `montserrat_bold` | Montserrat Bold | clean_sans | OFL-1.1 |
| `montserrat_extrabold` | Montserrat ExtraBold | clean_sans | OFL-1.1 |
| `montserrat_black` | Montserrat Black | clean_sans | OFL-1.1 |
| `inter_bold` | Inter Bold | clean_sans | OFL-1.1 |
| `inter_extrabold` | Inter ExtraBold | clean_sans | OFL-1.1 |
| `inter_black` | Inter Black | clean_sans | OFL-1.1 |
| `poppins_bold` | Poppins Bold | clean_sans | OFL-1.1 |
| `poppins_extrabold` | Poppins ExtraBold | clean_sans | OFL-1.1 |
| `poppins_black` | Poppins Black | clean_sans | OFL-1.1 |
| `dm_sans_bold` | DM Sans Bold | clean_sans | OFL-1.1 |
| `dm_sans_black` | DM Sans Black | clean_sans | OFL-1.1 |
| `manrope_bold` | Manrope Bold | clean_sans | OFL-1.1 |
| `manrope_extrabold` | Manrope ExtraBold | clean_sans | OFL-1.1 |
| `plus_jakarta_sans_bold` | Plus Jakarta Sans Bold | clean_sans | OFL-1.1 |
| `plus_jakarta_sans_extrabold` | Plus Jakarta Sans ExtraBold | clean_sans | OFL-1.1 |
| `outfit_bold` | Outfit Bold | clean_sans | OFL-1.1 |
| `outfit_black` | Outfit Black | clean_sans | OFL-1.1 |
| `sora_bold` | Sora Bold | clean_sans | OFL-1.1 |
| `sora_extrabold` | Sora ExtraBold | clean_sans | OFL-1.1 |
| `anton` | Anton | display | OFL-1.1 |
| `bebas_neue` | Bebas Neue | display | OFL-1.1 |
| `oswald` | Oswald | display | OFL-1.1 |
| `archivo_black` | Archivo Black | display | OFL-1.1 |
| `bricolage_grotesque` | Bricolage Grotesque | display | OFL-1.1 |
| `barlow_condensed_bold` | Barlow Condensed Bold | display | OFL-1.1 |
| `barlow_condensed_black` | Barlow Condensed Black | display | OFL-1.1 |
| `nunito_extrabold` | Nunito ExtraBold | rounded | OFL-1.1 |
| `nunito_black` | Nunito Black | rounded | OFL-1.1 |
| `fredoka_semibold` | Fredoka SemiBold | rounded | OFL-1.1 |
| `fredoka_bold` | Fredoka Bold | rounded | OFL-1.1 |
| `baloo_2` | Baloo 2 | rounded | OFL-1.1 |
| `instrument_serif` | Instrument Serif | serif | OFL-1.1 |
| `dm_serif_display` | DM Serif Display | serif | OFL-1.1 |
| `fraunces_bold` | Fraunces Bold | serif | OFL-1.1 |
| `fraunces_black` | Fraunces Black | serif | OFL-1.1 |
| `permanent_marker` | Permanent Marker | handwritten | Apache-2.0 |
| `caveat_brush` | Caveat Brush | handwritten | OFL-1.1 |
| `kalam` | Kalam | handwritten | OFL-1.1 |
| `bangers` | Bangers | comic | OFL-1.1 |
| `luckiest_guy` | Luckiest Guy | comic | Apache-2.0 |
| `jetbrains_mono_bold` | JetBrains Mono Bold | mono | OFL-1.1 |
| `jetbrains_mono_extrabold` | JetBrains Mono ExtraBold | mono | OFL-1.1 |

Variable Google fonts were cut to static weights with fontTools (`fonts/tools/build_fonts.py`; each entry's `made`
names the axes). OFL fonts that reserve their name are used only unmodified (Playfair Display was left out for that
reason; Instrument Serif instead). libass selects each file by `\fn<ass_family>\b<weight>`; checked 2026-12-23 with
the libass fontselect log for every font and every style (no fallback).

## On-screen switches (2026-12-23: nothing is permanent)

Every element the renderer can draw has its own switch; `overlays.enabled=false` removes all of them at once. Set them
in `presets/<campaign>/campaign.json` (campaign default) or per run in the bulk.yml input `overrides` (comma separated,
no spaces needed):

| element | campaign.json | per-run override | QA when off |
|---|---|---|---|
| everything on the picture | `"overlays": {"enabled": false}` | `overlays.enabled=false` | caption_layer, title_text, engine captions SKIPPED |
| speech captions | `"captions": {"enabled": false}` | `captions.enabled=false` | caption_layer SKIPPED; engine OCR `captions` SKIPPED (not PASS) |
| caption emoji | `"captions": {"emoji": {"enabled": false}}` | `captions.emoji.enabled=false` | - |
| hook title | `"title": {"enabled": false}` | `title.enabled=false` (or `title.text_source=none`) | title_text SKIPPED |
| title emoji | `"title": {"emoji": {"enabled": true}}` (off by default) | `title.emoji.enabled=true` | - |
| progress bar | `"progress_bar": {"enabled": false}` | `progress_bar.enabled=false` | - |
| name tag | `"name_tag": {"enabled": true}` (off by default) | `name_tag.enabled=true` | - |
| meter | `"meter": {"enabled": false}` | `meter.enabled=false` | - |
| number pop | `"number_pop": {"enabled": true}` (off by default) | `number_pop.enabled=true` | - |
| quote line | `"quote_line": {"enabled": true}` (off by default) | `quote_line.enabled=true` | - |
| end card | `"end_card": {"enabled": true}` (off by default) | `end_card.enabled=true` | - |
| stand-alone emoji graphic | `"emoji_inline": {"enabled": false}` | `emoji_inline.enabled=false` | - |
| flash | `"flash": {"enabled": false}` | `flash.enabled=false` | - |
| punch zoom | `"zoom_punch": {"enabled": false}` | `zoom_punch.enabled=false` | - |
| splash insert | `"splash_insert": {"enabled": false}` | `splash_insert.enabled=false` | - |
| watermark / CTA | RESERVED (not built; nothing is drawn; switching on is listed in spec_unhonoured) | `watermark.enabled=true` | - |

Example run: `overrides = captions.enabled=false,progress_bar.enabled=false`. JSON works too:
`{"captions.enabled": false, "title.style": "soft_shadow"}`. A switched-off element is removed from the plan before the
render (spec_apply), so its filter / ASS line is never built. Its QA checks report SKIPPED with the reason, never PASS.
Only a campaign whose compliance render_checks list `captions_required` turns captions-off into REVIEW (`captions_exact`
means "shown captions must be exact" and does not require captions).

## Title vs captions style (2026-12-23)

Title and captions never share a typeface family: validation fails when they resolve to the same family (Montserrat
Bold vs Montserrat Black counts as the same; `title.distinct_from_captions=false` lifts it). Defaults: title = `clean_card`
(montserrat_bold, sentence case, white on a dark rounded card, ASS vector card + text on its own layers); captions = the
campaign's caption style (tjr: captions OFF by default since 2026-12-23; when switched on, engine `seam_highlight`, heavy
caps karaoke in The Bold Font, unless `captions.style` says otherwise). Every font is vendored in the repo (`fonts/`) and
installed by `bulk.fonts` from the checkout (no download); a missing title font falls back to DejaVu Sans bold (system),
listed in spec_unhonoured, never the caption font. Every look key (`font`, `weight`, `size`, `case`, `colour.*`,
`stroke_px`, `background`, `highlight.*`) exists for both `title.` and `captions.` (engine caption style: listed unhonoured).

## Hook titles (2026-12-23)

`bulk/titles.py` + `presets/_default/titles.json` (generic hype words, empty phrases, writing prompt) +
`presets/<campaign>/titles.json` (names / vocabulary that count as concrete). Gate (`title.rules.*`): length, emoji,
empty phrase, generic hype without 2 specific words, no concrete who / what / number, every number and name said or shown,
specific-word support >= `support_min`. Used by plan.py (automatic heading), spec_apply (render gate, `on_reject`),
qa_output `title_text` (support against spoken words + screen OCR with the title band masked + meta `title_evidence`)
and the agent: `python -m bulk.titles prompt --campaign tjr`, `python -m bulk.titles check "<title>" --spoken "..."
--screen "..." --campaign tjr`, `python -m bulk.titles suggest ...`.

## How to add a new campaign

1. `mkdir presets/<campaign>`; write `campaign.json` with only what differs (`"version": "ucl-campaign-1"`), e.g.
   captions style, hashtags, `by_footage.<type>.framing`. Never put campaign values in `presets/_default`.
2. Compliance: `presets/<campaign>/discovery.json` (`compliance`: hashtags, negative/banned patterns, banned_screen,
   render_checks) - discovery reads it, the spec maps it.
3. Optional: `caption_styles.json` (extra styles), `emoji_map.json` (extra keywords).
4. `python -m bulk.spec validate <campaign>`, then run the unit tests; dispatch with `campaign=<campaign>`.

## How to add a new feature or style

- Caption style: add an entry to `presets/_default/caption_styles.json` (generic) or the campaign file; title style:
  `presets/_default/text_styles.json` or `presets/<campaign>/text_styles.json`; colours from the palette; a new font =
  the TTF + licence in `fonts/` and a fonts.json entry (OFL/Apache, sha256, id, ass_family, weight; see fonts/README.md).
  Tests: `bulk/tests/test_style_library.py` (every id resolves, every font file + licence present).
- Graphic: a function `fn(g, G, W) -> [ass lines]` in `bulk/caption_styles.py` `GRAPHICS` (+ `GRAPHIC_OVERLAYS` for
  PNGs), registered with the engine by render_bridge; a spec section `<feature>: {enabled, ...}` in
  `_default/campaign.json`; the plan edit in `spec_apply.apply`.
- Spec key: add it with its default to `_default/campaign.json`, constraints to `CHOICES` / `RANGES` in bulk/spec.py,
  a row here (regenerate the table), and either a reader or a `NOT_IMPLEMENTED` entry.
- Layout (footage method): `framing/methods/<name>.py` with `frame(shot, footage_type, **ctx)` (ctx `cfg` = spec framing;
  its settings `cfg["layouts"][<name>]`, helpers in `framing/follow.py`), an entry in `bulk/layouts.py` LAYOUTS and
  `framing/registry.py LAYOUT_FUNCS`, a `framing.layouts.<name>` section (with `enabled`) in `_default/campaign.json`,
  mapped per type in `presets/_types/<type>/campaign.json` `framing.layout_for`; tests in framing/tests/test_layouts.py.
- QA check: a function in `bulk/qa_output.py` returning `c(id, PASS|REVIEW|FAIL, ...)`, an entry in
  `bulk/qa_registry.py` (CHECKS order), its lambda in qa_output.main's table, and `_default/campaign.json qa.checks`.
- Overlay: an entry in `bulk/overlays.py` (switch, kind, built, QA checks), its spec section, its drawing code.
- Moment signal: `bulk/moments/signals/<name>.py` (fetch / parse, registered), a `moments.signals.<name>` section, a
  fixture test (docs/ARCHITECTURE.md).
- After any switch change: `python -m bulk.switches --write` (a test fails while docs/SWITCHES.md is stale).
