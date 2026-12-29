# Campaign card, card-1 (core-v2, 2026-12-28)

One campaign = one card file `campaigns/cards/<slug>.json` (or a `.md` brief holding one ```json block). No code per
campaign. JSON Schema: `campaigns/card_schema.json`. Engine defaults: `presets/_default/card_defaults.json` (generic, no
creator names), layered: defaults <- `by_type.<type>` <- the card. Owner of this contract: core (bulk/card.py).

```
python -m bulk.card validate campaigns/cards/*.json        # errors block a card; warnings list gaps / unknown keys
python -m bulk.card resolve  campaigns/cards/x.json        # the full card the engine uses
python -m bulk.card render   campaigns/cards/x.json --moments m.json --source ID=PATH[@VOD_OFFSET] --out DIR [--max N]
python -m bulk.card queue-plan campaigns/cards/a.json ... --moments-dir moments   # matrix for .github/workflows/queue.yml
python -m bulk.card post-caption campaigns/cards/x.json --hook "..."
python -m bulk.qa_card clip.mp4 --card x.json --edl clip.edl.json
```

## Fields (every field optional except `slug`, `type`)

| field | values | engine use |
|---|---|---|
| `card_version` | `card-1` | |
| `slug` * | `^[a-z0-9][a-z0-9_-]{1,63}$` | file / clip names |
| `type` * | creator_clips, music_edit, brand_footage, gaming, movie_tv, podcast, logo_overlay, slideshow, sports, repost, ugc | picks the `by_type` defaults (layout, captions, audio) |
| `platform`, `url`, `title`, `pay`, `notes` | free | not read by the renderer |
| `post_to` | tiktok, instagram, youtube, x, facebook, snapchat | post caption blocks, platform safe zones |
| `source` | `{kind: channel\|vod_list\|drive\|frame_io\|provided_files\|search, items[], channel, filter{must[], not[], newer_than}}` | finders |
| `finder` | chat_heat, laughs, speech, replay_heat, visual_scenic, beats, whole_file, manual | finders |
| `length` | `{min_s, max_s, fixed_s, lead_in_s, reaction_s, follow: moment\|song}` | span sizing; QA hard fail outside min..max (fixed_s +- 0.5 s) |
| `frame.layout` | facecam_screen, center_crop, subject_track, blur_fill, bars, two_speaker, speaker_switch (-> two_speaker, gap), filler_split, square_box, as_is, auto | layout toolbox (below) |
| `frame` other | `fallback` (center_crop\|blur_fill\|bars\|as_is), `filler_asset`, `filler_share` 0.2-0.6, `cam_box` [x,y,w,h] source px, `cam_share`, `crop_x` 0..1, `bar_colour`, `sharpen` | |
| `text.hook` | `{on, required, style (title style, e.g. white_box), text, examples[], position: auto\|top\|upper_third\|center\|bars, show_s}` | title_box (existing title system); hook = moment.hook, else text, else examples[k] |
| `text.captions` | `{on, style (caption style or word_pop\|karaoke), emoji, words_per_page 1-5, position, model (whisper size)}` | faster-whisper word timings -> caption_styles (ASS) |
| `text.fixed_lines[]` | `{text*, when: all\|start\|end, position: top\|upper_third\|center\|lower_third\|bottom, required, style, secs}` | text_item; required ones hard-fail when not drawn |
| `text.cta` | `{text, when, secs, required}` (required without text = card error) | text_item |
| `text.lyrics` | `{on, source_text, lines: [{t, e, text}], align: given\|asr\|even, style}` | karaoke (ASS \kf); official text only |
| `text.no_text_over` | faces, product, subtitles, hud | faces: text bands avoid detected faces; subtitles: a crop that cuts burned-in text switches to `frame.fallback` |
| `brand.logo` | `{file, place: corner\|corner_tl\|corner_tr\|corner_bl\|corner_br\|bottom_banner\|midroll_freeze\|template, loop, width_px, opacity, freeze_at_s, freeze_s}` | PNG / looping GIF / clip overlay; corner avoids faces + text; midroll = a held frame with the logo |
| `brand.ban_logos[]`, `ban_watermarks` | words | QA OCR: hard fail when read on >= 2 frames |
| `brand.ban_logo_files[]` | image files (png / jpg, alpha respected; may come from `asset_urls`) | QA visual: hard fail when the logo picture is seen on >= 2 of 8 sampled frames (bulk/logo_match.py: ORB homography or template match, both colour-checked; our own drawn areas masked) |
| `brand.ban_ai_content` | bool | gap: nothing AI-generated is added; footage not AI-checked |
| `audio` | `{mode: original\|song_replace\|music_bed\|mute_for_in_app_sound, song_file, song_files[], snippet_offset_s, snippet_len_s, song_gain_db, bed_gain_db, duck, beat_sync, export_mute_copy, lufs}` | audio modes (below) |
| `edit.beat_cuts` | `{on, beats_per_shot, min_shot_s, max_shot_s}`, `edit.fades` | music_edit recipe |
| `rules` | `{no_swearing, no_negativity_about[], no_repeat_moments, disclosure: require_#ad\|forbid_#ad\|none}` | post caption #ad; others = agent judgment (gap warnings) |
| `post_caption` | `{required_first_line, required_text, tags{platform or "all": "@x" or "@x in title"}, hashtags[], unique_line: hook\|none}` | post_caption.txt |
| `qa` | `{extra_banned_text[], rank_weights{motion, detail, loud, length, finder}}` | qa_card |
| `asset_urls` | `{relative path: url \| {url, sha256}}` | fetched on the runner by `python -m bulk.card assets --require-sha` (bulk/assets.py): Google Drive share links (file/d/<id>, open?id=, uc?id=) -> public direct download, Dropbox dl=1, any direct http(s) file; sha256 must be pinned for the queue (refused otherwise), a mismatch is refused and removed; an HTML page (not public) refused; cached by sha256. `python -m bulk.card asset-pin <card>` downloads once and writes the sha256s into the card. Song files for song_replace / music_bed / music_edit come this way |
| `gaps[]` | strings | carried as warnings |

Unknown keys are kept and reported as warnings (forward compatible). Paths in a card are relative to the card, then the
repo root.

## Layout toolbox (bulk/render/layouts.py, all exactly 1080x1920)

| layout | drawing | measured by |
|---|---|---|
| facecam_screen (EDL `card_facecam`) | cam box cut to the panel aspect on top (seam = cam_share x 1920), a window of the frame beside the cam at native scale below; the window never holds the cam box | `frame.cam_box` or YuNet: the face at a constant place (overlay cam) |
| center_crop | canvas-aspect crop of the full height at crop_x, lanczos + light unsharp | burned-text guard |
| subject_track | crop following the largest face: median smoothing, dead zone (inner 70 %), <= 0.25 crop widths / s, reset at hard cuts, last good x kept when the face is lost | YuNet 3 fps |
| blur_fill | whole frame at canvas width over a quarter-size gblur copy (cheap path) | |
| bars | whole frame on flat bars; hook in the top bar, other text in the bottom bar | |
| square_box | centre square 1080x1080 on flat colour, hook above | burned-text guard |
| two_speaker | two face crops stacked (1080x960 each), top face low / bottom face high in its panel | YuNet faces clustered into two people (fallback when < 2) |
| filler_split | content top (60 %), a SUPPLIED filler clip below (looped, muted); never without `filler_asset` | |
| as_is | whole frame fitted on flat colour (a 9:16 source just scaled) | |

Text placement (bulk/card_edl.py): per layout a list of candidate bands; the first one clear of the UI zones (top 150,
bottom 430 px), detected faces and text already placed is used; the EDL `placement` records every band tried.

## Audio modes (bulk/render/graph.py)

original (source spans, two-pass loudness to `lufs`), song_replace (the snippet only; the edit is cut to it; fade out
0.35 s), music_bed (song under the source, `sidechaincompress` ducking by the speech when `duck`), mute_for_in_app_sound
(silent stereo track; `export_mute_copy` also writes clip_nosound.mp4 beside a song version for posting with the
official in-app sound).

## Finder output (moments.json, unchanged contract)

`[{source_id, start_s, end_s, peak_s, score 0..1, signals{}, why, hook?, url?}]` (or `{"moments": [...]}`), times on the
source (VOD) clock. A local section file is passed as `--source ID=PATH@OFFSET` (OFFSET = VOD second the file starts at);
on runners `--fetch` downloads only the section around the moment (bulk/fetch.py). For a `music_edit` card the moments
are the footage pool.

## Per-clip outputs

`clip.mp4` (1080x1920, audio), `clip.edl.json` (what was drawn, notes, placement), `verdict.json`, `post_caption.txt` +
`.json`, `report.json`, (`clip_nosound.mp4`), and `summary.json` per run ranked by `rank_score` (hard fails last).

## Verdict (bulk/qa_card.py; owner rule 2026-12-27 23:21 NPT)

`hard_fail` only for: broken_file, black (>= 40 %), silent (unless mute mode), wrong_size, length (outside the card
window), required_text (not drawn), banned_logo (OCR on >= 2 frames). Everything else is `rank_score` + `notes`. The owner
picks the final clips; nothing loops.

## Queue (.github/workflows/queue.yml)

input `cards` (list) -> tests -> plan (validate; `moments/<slug>.json`; one item per clip) -> render matrix (max-parallel
<= 20 shared by all cards, fail-fast false, no automatic retry) -> summary (ranked table). Bundles are encrypted with the
`UCL_KEY` secret; only hard-fail ids + rank scores are public.
