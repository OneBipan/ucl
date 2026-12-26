# UCL architecture (2026-12-24; text layer, output formats, repo-renderer fixes 2026-12-25)

Long VOD (Kick / Twitch / YouTube) -> short vertical clips 1080x1920 with audio (repo renderer: also 16:9 / 1:1 / 4:5,
spec `output.aspect`). GitHub Actions (`.github/workflows/bulk.yml`)
does the heavy work; an agent (any AI or a human, `AGENT.md`) only answers what the system asks (uncertain moments, hook
titles, REVIEW stills). Everything a stage needs is a file; every stage can be re-run alone from its input files.
Secrets: `UCL_KEY` lives only as a repo secret on the runner. `*.enc` = AES-256-CBC PBKDF2 200 000 (job specs, packs,
plans, results, the engine). Public artifacts are verdict-style only (verdict.json, summary.json, PASS clips, one still
per REVIEW clip, for a FAIL clip one still at its middle + one inside each failing freeze / black span (max 3), frames
only); everything else is uploaded encrypted.

Which switch is on where: `docs/SWITCHES.md` (generated). One campaign's health: `python -m bulk.doctor <campaign>`.
Every spec key: `docs/CAMPAIGN_SPEC.md`.

## 1. Stages and their JSON contracts

| # | stage | code | input | output | runs where |
|---|---|---|---|---|---|
| 0 | analyze | analyze.yml + engine `ucl/analyze.py` | `jobs/<job>.json.enc` `{"job_id","sources":[{"id","kind":"ytdlp","url",...}]}` | `packs/pack-<src>.enc` (tar: `decisions/analysis_<src>.json` {dur, ...}, `cache/<src>_words.json` [{w,s,e}], `cache/timeline_<src>.json`) | analyze.yml |
| 1a | discover (whole source) | `bulk/signals.py`, `bulk/discover.py` | low-res proxy of the whole VOD, chat replay, viewer clips, pack words | `signals.json` (`ucl-signals-1`: per-second series + sources), `discovery/candidates.json` (`ucl-discover-2`), `agent_request.json` (`ucl-agent-request-1`, only when uncertain) | bulk.yml stage=discover |
| 1b | **moments (moment-first, no video)** | `bulk/moments/` | url (from the encrypted job), spec `moments.*`, optional pack words + duration | `inputs/` (info.json, chat.json, clip_spans.json, captions.json3 / words.json, audio_db.json, collect.json), `moments.json` (`ucl-moments-1`), `fetch_plan.json` (`ucl-moments-fetch-1`), `fetch_answer.json`, `fetch_sections.sh`, `candidates.json` (`ucl-moments-candidates-1` = discover format), `agent_request.json`, `summary.json` | bulk.yml stage=moments |
| 1c | **winpack (moments -> render, `from_moments=true`)**; sharded 2026-12-24: moments job `bulk.moments shards` -> `shards.json` (`ucl-winshards-1`, LPT), job matrix `winpack (k)` -> `winshard-<k>` (`winrows_<k>.json`), join + plan + clamp in the `matrix` job (`bulk.moments winpack-join`) | `bulk/moments/winpack.py`, `bulk/moments/shards.py` + engine `ucl/sections.fetch_section`, `mediamap.coarse`, `universal.get_words` (ASR), `ucl.analyze._job_files` | this run's `moments.enc` (moments.json, fetch_plan.json), job.json | window-only pack in the analyze layout (`decisions/analysis_<src>.json` version `ucl-winpack-1`, dur = whole source, `coverage`; `cache/<src>_words.json` source time; `cache/media_map_<src>.json` + `coverage`; `cache/timeline_<src>.json`; rules / job_state / understanding), `candidates_win.json` (candidates rebuilt on the window words; compliance-flagged dropped), `signals_win.json` (audio_db, None outside windows), `winpack.json` (verdict-style), then `bulkplans.json` (bulk/plan.py + `bulk.moments clamp`) -> artifact `winpack.enc` | bulk.yml stage=render from_moments=true, job `winpack` |
| 2 | agent (only if asked) | `AGENT.md` | `agent_request.json` | `agent_response.json` (`ucl-agent-response-1`: accept / reject_clip) | any agent |
| 3 | plan | `bulk/plan.py` + engine planner | candidates.json, pack, spec (`resolve <c> any`) | `bulkplans.json` {items:[{source, fid, answer:{clips:[{beats:[{span:"a-b"}], title, ...}]}}], meta:[...]} -> `jobs/<job>_bulkplans.json.enc` | bulk.yml discover (Plan step) |
| 4 | render matrix | bulk.yml `matrix` (+ `bulk.refinish`) | bulkplans (from_moments=true: from this run's winpack.enc) | one item per clip {i, j, n, source, fid, seg} | bulk.yml stage=render |
| 5 | fetch | engine `ucl/sections.py fetch` | job.json, answer.json (the clip) | `sections.json` {windows:[{a,b,path,bytes}], clips:[index]} | render job |
| 6 | render | `bulk/render_bridge.py` (framing router + spec_apply + caption styles) -> engine produce + verify | spec.json, plan, sections, words | `clips/<fid>_c<n>.mp4`, `.plan.json`, `framing/framing.json`, engine `produce_<fid>.json` | render job |
| 6b | EDL + repo render (`render.engine=repo`) | `bulk/edl.py` + `bulk/render` (ffmpeg) replacing the engine's `editplan.compile_plan` per clip | the plan as rendered, framing record, spec | `clips/<fid>_c<n>.edl.json` (`ucl-edl-1`, docs/EDL.md), the mp4; engine-only content -> engine compile for that clip, reason in framing.json `render_engine` | render job |
| 6c | picture pass (repo only, 2026-12-25; edge pass 2026-12-26; window frame / crop border / whole-frame drift 2026-12-26b) | `bulk/render/border.py` (whole-frame layouts), `bulk/winframe.py` + `bulk/edgetext.py` via `bulk/render.edge_pass` (one 4 fps decode), then `bulk/render/avoid.py` via `bulk/render.picture_pass` | the EDL (canvas, layout, text elements, `render.static_motion`, `render.edge_text`) | edge pass first: source at 4 fps measured at the cam / window crop rects; a text line cut by a crop edge -> cam crop trimmed past it (`layout.cam.edge_trim`), window moved while the line is there (`layout.edge_moves`); then one probe of the drawn layout (no text) -> `text.resolved` (title / captions / items moved clear of faces, focus, page text, charts when `auto_avoid`), `effects` static_motion spans (still panels drift), after the encode the drawn clip measured as the engine freeze rule does (whole frame, every frame: `render.static_motion_whole`), runs left -> bigger steps / new spans, up to `max_rounds` renders, then `render.static_uncleared` -> render_bridge.still_trim cuts the plan at word gaps and renders once more; EDL rewritten as drawn, positions copied to framing.json `spec_applied[].placement` | render job |
| 7 | output QA | `bulk/qa_output.py` (checks in `bulk/qa_registry.py` order) | mp4, plan, framing.json, words, meta, spec | `<fid>_c<n>.qa_output.json` {overall, checks:[{id,status,evidence}], reasons, advisory} | render job |
| 8 | verdict | bulk.yml inline (explicit settle rules only) | engine checks + output QA | `verdict.json` {final PASS/REVIEW/FAIL, reasons, spec_sha256, spec_unhonoured, output_checks, engine_checks}; public: verdict, PASS mp4, REVIEW still, FAIL stills (middle + failing spans) | render job |

The spec (`bulk/spec.py resolve`) is resolved once per job, written to `spec.json`, its sha256 logged and stored in every
verdict / moments.json. `spec_unhonoured` lists every key the run could not honour (nothing pretends to work).

### Moment-first ingest (bulk/moments)
`collect` (network) -> `series` (one 0..1 series per switched-on signal) -> `score` (weighted fusion over the signals that
have data, peaks >= `min_score` and `peak_gap_s` apart, support bonus, window = peak - `pad_before_s` .. + `pad_after_s`
grown to a covering viewer clip, held in `min_window_s..max_window_s`, fetch budget `max_fetch_share` x duration, windows
closer than `merge_gap_s` merged) -> `fetchplan` (seg-v1 keys, sections-fetch input, yt-dlp lines, candidates).
Signals (`bulk/moments/__init__.py SIGNALS`, each `moments.signals.<name>.enabled` + `weight` + its settings):
viewer_clips, youtube_heatmap, chat_velocity, comment_timestamps (+ loose description timestamps), chapters,
transcript_keywords (platform captions or pack words), audio_energy (audio-only, off by default).
`python -m bulk.moments signals --campaign <c>` shows them on/off with weights.

## 2. Cache keys (actions/cache)

| key | holds | made by |
|---|---|---|
| `seg-v1-<sha1("<source>:<a:.2f>-<b:.2f>")[:12]>` | one clip's footage section(s) + sections.json | render job (a, b = min / max of the clip's beat spans after refinish); `bulk.util.seg_key` is the same formula; moments `fetch_plan.json` writes it per window |
| `ucl-tools-v2-<hash requirements.lock>` | ffmpeg static, engine models | render / discover |
| `sp-venv-v1-py312-<torch>-<ultralytics>-<SP_REV>-<hash constraints>` | ScreenParser venv + weights | warm job, restored by every render job |
| `ced-<CED_TAG>` | CED-tiny audio-tag model | discover |
| pip cache (`requirements.lock`) | engine venv wheels | setup-python |
Cache entries expire after 7 days unused. A moment window is the render cache entry only when a clip's beats span exactly
that window; endings / finish_thought usually change the span, so render then fetches its own (smaller) section.

## 3. Re-running one stage alone (local or runner)

- spec: `python -m bulk.spec resolve <campaign> <footage|any> [--overrides S] --out spec.json`; `validate <c>`; `keys`.
- health: `python -m bulk.doctor <campaign> [--overrides S] [--json]`; switches doc: `python -m bulk.switches --write|--check`.
- moments: `python -m bulk.moments collect <url|-> <inputs> [--url-file F]` (network) then `python -m bulk.moments run <inputs> <out> --source <id> --campaign <c>` (pure, seconds).
- discover: `python -m bulk.discover <words.json> <dur> <signals.json|-> <preset.json> <out_dir>`.
- plan: `python -m bulk.plan <engine_dir> <job_dir> <fid> <candidates.json> <work> <plans_out.json> --spec spec.json` (engine needed).
- endings on old plans: `python -m bulk.refinish <plans.json> <words_dir> <spec.json>`.
- output QA on a rendered clip: `python -m bulk.qa_output <engine> <mp4> <plan.json> <framing.json> <words> <meta> <out> --spec spec.json`.
- feedback -> preset: `python -m bulk.presets feedback ...`.
- window pack (runner, engine venv): `python -m bulk.moments winpack <engine> <job.json> <moments_dir> <job_dir> --source <id> --campaign <c>`;
  after plan: `python -m bulk.moments clamp <bulkplans.json> <job_dir> <src>`.
On GitHub one run = one stage (`stage=discover|render|moments`; `render` + `from_moments=true` runs moments -> winpack ->
render in one run); no automatic retries.

## 4. Registries (one list each; everything else derives from them)

| registry | file | used by |
|---|---|---|
| spec schema + defaults | `presets/_default/campaign.json` (a key not there is an error) | bulk/spec.py, doctor, switches |
| campaign types | `presets/_types/<type>/campaign.json` (react_facecam_screen, irl, podcast, gaming, talking_head, sports) | spec layer between _default and the campaign |
| on-screen elements | `bulk/overlays.py` OVERLAYS (switch, kind, built, QA checks) | spec GRAPHIC_SWITCHES / NOT_IMPLEMENTED, spec_apply, switches |
| QA checks | `bulk/qa_registry.py` CHECKS (run order), LOCKED_REQUIRED | qa_output.main, spec validation, switches, doctor |
| layouts | `bulk/layouts.py` LAYOUTS (render status) + `framing/registry.py` LAYOUT_FUNCS | framing router, spec validation |
| moment signals | `bulk/moments/__init__.py` SIGNALS + `series.BUILDERS` | bulk/moments, switches, doctor |
| caption / title styles, fonts, emoji | `presets/_default/caption_styles.json`, `text_styles.json`, `fonts.json`, `emoji_map.json` | spec `_registry`, caption_styles |
| shared helpers | `bulk/util.py` (robust_z, smooth, seg_key, timestamps, platform) | discover, moments |

Layer order: `_default` <- `_types/<type>` <- legacy campaign files <- `presets/<campaign>/campaign.json` <- `by_footage.<ft>`
(default, type, campaign) <- run `overrides`. TJR = type react_facecam_screen (resolved values identical to before the
type layer, frozen in `bulk/tests/test_types.py`).

## 5. Real vs stub (2026-12-24)

Real and proven on runs: discover (Kick chat replay, CED-tiny tags, scene / motion), plan, facecam_screen layout with
zoom-to-focus + centred content, caption / title styles, endings, output QA (13 checks + 2 conditional), verdict + public
results.
Real, tested offline only (no run yet): bulk/moments (parsers, scoring, budget, fetch plan, candidates; `collect` network
path never run on GitHub; YouTube comments / captions, Twitch chat inside the moments job (needs the engine `chat` module,
not decrypted there -> recorded as failed) untested); layouts full_frame, podcast_split, gaming_facecam, passthrough,
sports_follow compute geometry into framing.json but render_bridge does not draw them (engine framing + REVIEW
framing_fallback).
Wired 2026-12-24; ran once on GitHub 2026-12-25 (run 51808525751, from_moments=true render_engine=repo: success, 5 clips,
0 PASS; the defects it showed are the 2026-12-25 fixes below): moments -> render, behind the bulk.yml input `from_moments`
(default `false` = the jobs/<job>_bulkplans.json.enc path, unchanged). `stage=render from_moments=true`: tests -> moments
-> winpack (fetch ONLY the moment windows at the analysis format, coarse map + ASR on those windows only, pack in the
analyze layout, candidates rebuilt on the window words, compliance-flagged candidates not planned, bulk/plan.py, clamp
beats to the analysed windows) -> warm / matrix / render / output QA / verdict exactly as before (plans + pack read from
the encrypted winpack artifact). The moments job still reads pack words as a signal when `packs/pack-<src>.enc` exists;
the plans never need it. Faces / OCR are not measured in winpack (the render job's router and output QA measure them).
Offline: `bulk/tests/test_winpack.py` (fake fetch / coarse / ASR; engine planner + sections subjob when importable) and a
local CI simulation with the real engine fetch (file source), coarse map, Parakeet ASR, planner and sections fetch.
Reserved (switch exists, listed in spec_unhonoured when on): watermark, CTA, intro hook, music, sfx control, punch-in,
HUD avoidance, logo blur, translation, required text, spoken-word bleeping, non-9:16 output on the ENGINE path
(docs/SWITCHES.md RESERVED).

Built 2026-12-25, offline-tested only (unit tests + local render-job simulation; no runner run yet):
- Text layer (docs/TEXT.md, `bulk/textspec.py`): title / captions / extra text items on-off, owner text (`title.text_source
  fixed`, `title.text`), per-clip text (`text.clips`, `presets/<campaign>/texts.json`), named positions per output format
  (`text.positions`, `*.position`, `*.position_by_format`, custom x / y %), caption modes (`captions.mode`, `max_lines`,
  `max_words`). Both renderers draw positions / items / modes; auto-avoid (`title.auto_avoid`, `captions.auto_avoid`, item
  `auto_avoid`) needs the repo renderer (bulk/render/avoid.py).
- Output formats (repo renderer): `output.aspect` 9:16 / 16:9 / 1:1 / 4:5; facecam_screen stack or full_source per format
  (`output.facecam_screen_by_format`, `output.cam_max_share`); other layouts re-cut. Non-9:16 clips are always REVIEW
  (QA `output_format`).
- Repo-renderer fixes from run 51808525751: chart / wide column shown whole down to `framing.zoom.min_fit` (TJR type 0.8;
  page-colour or blurred fill; framing/focus.crop_for `fit_wide`); QA content_centered skips light price charts
  (`qa_output.is_chart`, pages still measured); start / end snapped to a clean pause (`cuts.ending.snap`, TJR type on);
  still panels drift (`render.static_motion`, TJR type on); the engine layouts face_crop / blur_fit drawn by bulk/render
  with the measured source border cut (render_bridge.frame_border); FAIL clips get public stills. 2026-12-26: text lines
  cut by a panel crop edge (`render.edge_text`, bulk/edgetext.py: cam crop trimmed, window moved while the line is there;
  QA `edge_text` REVIEW for any left). 2026-12-26b (run 51925749778): window framing on the source picture
  (`render.window_frame`, bulk/winframe.py, QA's own bulk/pagecols.py measure: centring, neighbours out, side-cut text in);
  border inside the crop columns (`render.crop_border`, bulk/render/border.py); static_motion on the whole frame with a
  calibrated step, re-measured with the freeze rule's metric (rounds) and a word-gap cut as last resort (bulk/stilltrim.py
  via render_bridge.still_trim); picture faces (avatars) out of the title blockers (placement.tag_picture_faces). All of these are
  repo-renderer only: `render.engine=engine` plans and EDL-free engine renders are unchanged (min_fit forced to 1.0,
  snap / static_motion / auto-avoid / border not applied, engine EDL text = null).

### Renderer ownership (2026-12-24, owner option B)
`render.engine=engine` (default): the encrypted engine compiles the plan; an EDL is still written (reference only, no QA
effect). `render.engine=repo`: `bulk/render` executes the EDL: same facecam_screen filter text as render_bridge, the five
geometry layouts drawn, title / captions / text graphics from bulk/caption_styles.py + bulk/render/text.py at the plan's
positions, progress bar / flash / zoom punch / layer zoom as the engine draws them, planner sfx cues mixed, two-pass
loudness to the plan target, ffmpeg threads = all cores, the 2026-12-26 edge pass (cut text lines at panel crop edges), the 2026-12-25 picture pass (text auto-avoid, static_motion),
output formats, face_crop / blur_fit / full_source. QA hooks read repo EDLs (docs/EDL.md). Local parity on decrypted
older plans + a synthetic source: SSIM 1.000 vs the engine path (captions off / on / zoom segments). First GitHub run:
51808525751 (2026-12-25).

## 6. How to add ...

- **a campaign**: `presets/<campaign>/campaign.json` with `"type": "<type>"` and only what differs, plus `discovery.json`
  compliance; `python -m bulk.doctor <campaign>`; `python -m bulk.switches --write` (adds its column); tests.
- **a campaign type**: `presets/_types/<type>/campaign.json` (`_doc`, the keys every campaign of that kind shares: captions,
  lengths, `moments.signals.*` weights, `framing.layout_for` + enabled layouts); `python -m bulk.spec validate-types`;
  `python -m bulk.switches --write`; a case in `bulk/tests/test_types.py`.
- **a layout**: `framing/methods/<name>.py` `frame(shot, footage_type, **ctx) -> FramingResult`, entry in `bulk/layouts.py`
  (render: geometry until render_bridge draws it, then bridge), `LAYOUT_FUNCS` in `framing/registry.py`,
  `framing.layouts.<name>` {enabled, settings} in `_default/campaign.json`, map it in a type's `framing.layout_for`;
  tests in `framing/tests/test_layouts.py`; regenerate SWITCHES.md.
- **a moment signal**: builder `b_<name>(inputs, dur, sig_cfg, spec) -> (series 0..1 | None, reason)` in
  `bulk/moments/series.py` + `BUILDERS`, entry in `SIGNALS` (family, platforms, needs, status), fetch in `collect.py` if it
  needs network, `moments.signals.<name>` {enabled, weight, ...} in `_default/campaign.json` + RANGES in spec.py + a row in
  CAMPAIGN_SPEC.md; a fixture test in `bulk/tests/test_moments.py`; regenerate SWITCHES.md.
- **a QA check**: function in `bulk/qa_output.py` returning `c(id, status, **evidence)`, entry in `bulk/qa_registry.py` CHECKS
  (run position), its lambda in qa_output.main's table, `qa.checks.<id>: "required"` in `_default/campaign.json`, a test;
  regenerate SWITCHES.md. Checks are never weakened to reach PASS; advisory only turns FAIL into REVIEW.
- **an on-screen element**: entry in `bulk/overlays.py`, `<id>.enabled` section in `_default/campaign.json`, drawing code
  (caption_styles or engine), the QA check that measures it, a test.
- **a text position / output format**: named positions in `text.positions.<format>` (`_default/campaign.json`), formats in
  `bulk/textspec.FORMATS` + spec CHOICES `output.aspect` + `edl_schema.json` canvas enums + `bulk/render/layouts.adapt*`;
  tests in `bulk/tests/test_text_system.py`; docs/TEXT.md.
- **a spec key**: `_default/campaign.json` + CHOICES / RANGES in `bulk/spec.py` + a row in CAMPAIGN_SPEC.md + a reader (or
  NOT_IMPLEMENTED); `python -m bulk.switches --write` when it is a switch.

Tests (stdlib + optional numpy/cv2): `python -m unittest discover -s bulk/tests -t .` and `-s framing/tests`; the bulk.yml
`tests` job runs both before any other job. `bulk/tests/test_switches.py` fails when docs/SWITCHES.md is stale.
