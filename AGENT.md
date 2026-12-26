# AGENT.md — operating UCL bulk clipping (any AI or human; no source reading needed)

Everything runs on GitHub Actions (`.github/workflows/bulk.yml`). You dispatch, read JSON, answer only what is asked.
Inputs/outputs are encrypted with the repo secret `UCL_KEY` (AES-256-CBC, PBKDF2 200 000, salted:
`openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass env:UCL_KEY -in X.enc`). Nothing is ever published.

## 1. Job
`jobs/<job>.json.enc` = `{"job_id", "sources": [{"id", "kind": "ytdlp", "url", "requirements", "brand"}]}` and an evidence
pack `packs/pack-<source>.enc` (analyze workflow output: transcript words, timeline, media map). Campaign style, features
and rules = the campaign spec (docs/CAMPAIGN_SPEC.md): `presets/_default/campaign.json` <- `presets/<campaign>/`
(`campaign.json`, legacy `discovery.json` / `<footage_type>.json`) <- `by_footage.<type>` <- the run input `overrides`.
A new campaign = `presets/<campaign>/campaign.json` with only what differs + `discovery.json` compliance (hashtags,
negative/banned patterns); check with `python -m bulk.spec validate <campaign>`.

## 2. Discover (one run per source)
Dispatch `bulk.yml` with `stage=discover job=<job> source=<id> campaign=<campaign> [profile=profiles/<x>.json] max_clips=20`.
Artifact `discovery` -> `discovery/candidates.json` (ranked moments: span, score, category, signals, cues, reason,
compliance, confidence), `discovery/bulkplans.json` (render plans, one per clip, plus `meta`: candidate, post caption
with hashtags and exact money amounts), `signals.json`, `logs/times.txt`.
If `discovery/agent_request.json` exists: answer each question in `agent_response.json`
(`{"version":"ucl-agent-response-1","request_id":...,"operator":{...},"answers":[{"id","action":"accept|reject_clip","why"}]}`),
then rebuild plans without the rejected candidates: drop the clips whose `meta[].candidate` you rejected from
`bulkplans.json` (or rerun `python -m bulk.plan ... --response agent_response.json` with the pack). Uncertain = near the
score floor, a single signal family, or a campaign flag (e.g. possible negative portrayal).

## 2b. Moments (moment-first ingest, optional; no video download)
Dispatch `bulk.yml` with `stage=moments job=<job> source=<id> campaign=<campaign>` (needs `moments.enabled` for the
campaign: on for every campaign type, off in `_default`). One job: metadata / Most replayed / comment timestamps /
chapters / captions, chat replay, viewer clips (each signal a switch with a weight: `python -m bulk.moments signals
--campaign <c>`) -> artifact `moments-summary` (summary.json: counts, seconds, scores, window times, cache keys; no
text, no url) + `moments.enc` (moments.json, fetch_plan.json with seg-v1 keys, fetch_answer.json = the input
`ucl/sections.py fetch` takes, fetch_sections.sh, candidates.json in the discover format, agent_request.json).
Offline: `python -m bulk.moments run <inputs_dir> <out_dir> --source <id> --campaign <c>`. stage=moments renders nothing.

## 2c. Moments -> clips in one run (from_moments; default off)
Dispatch `stage=render job=<job> source=<id> campaign=<campaign> profile=<as the campaign's plans use> max_clips=<n>
from_moments=true`. Jobs: tests -> moments -> winpack (fetch + analyse ONLY the moment windows: ASR + coarse map, a pack
in the analyze layout, candidates rebuilt on the window words, compliance-flagged ones dropped, bulk/plan.py, clamp to the
analysed windows) -> warm / matrix / render / output QA / verdict unchanged. No whole-source analyze pack and no committed
`jobs/<job>_bulkplans.json.enc` are needed. Since 2026-12-24 winpack runs as a MATRIX of shard jobs: the moments job
plans the shards (`python -m bulk.moments shards`: cost 3 s + 0.125 s per analysed second per window, N = ceil(total /
40 s) <= 20, longest-first LPT; public `moments-summary/shards.json`), each `winpack (k)` job analyses its windows with the
next one prefetched and uploads `winshard-<k>` (encrypted rows), and the existing `matrix` job joins them
(`winpack-join`), plans, clamps and uploads `winpack.enc` / `winpack-summary` as before. A failed shard does not stop
the run: its windows are listed as missing in winpack.json `shards.missing_windows`. Artifacts: `winpack-summary` (winpack.json: windows, seconds analysed,
words count, candidates, clips planned, times; no text, no url), `winpack.enc` (pack, plans, moments, logs; encrypted),
then the usual `public-<n>` / `clip-<n>`. Uncertain-but-compliant candidates are planned; their questions are in
winpack.enc `moments/agent_request_win.json` for a later look. With from_moments=false (default) render is unchanged.

## 3. Render (one run, one job per clip)
Encrypt the (edited) `bulkplans.json` to `jobs/<job>_bulkplans.json.enc`, commit, dispatch `stage=render` with the same
job/source/campaign (optional `overrides`, e.g. `captions.enabled=false`; every render job resolves the spec once and logs
its sha256; verdict.json carries `spec_sha256` and `spec_unhonoured`). Artifacts `clip-<n>` -> `verdict.json` (`final` PASS/REVIEW/FAIL = worst of engine QA and output
QA, with reasons), `clips/<fid>_c<n>.mp4` (+ `.phone.jpg`, `.plan.json`, `.qa_output.json`), `framing/framing.json`
(router decision per shot), `logs/times.txt` (seconds per step). Deliver only PASS without review; REVIEW needs a look.

## 3b. Who makes the final video (render.engine; 2026-12-24 owner option B)
Default `render.engine=engine`: the encrypted engine compiles each plan (unchanged). `render.engine=repo` (spec, overrides, or
the bulk.yml input `render_engine=repo` for one run): the engine still plans, frames, transcribes and verifies, but the
final video is made by visible repo code: `bulk/edl.py` writes `clips/<fid>_c<n>.edl.json` (docs/EDL.md: spans, layout
geometry, title, exact caption cues, graphics, effects, sfx, audio target) and `bulk/render` executes it with ffmpeg (all
cores, two-pass loudness). It also draws the layouts full_frame, podcast_split, gaming_facecam, passthrough, sports_follow.
A clip with engine-only content (meter, end card, name tag, splash, region layers) keeps the engine; framing.json
`render_engine` and verdict `spec_unhonoured` say which and why. Effects (`render.fx.*`) and library SFX (`render.sfx.*`):
switches + renderer ops only, off; no trigger planner / sound library yet (listed in spec_unhonoured when on).
Repo renderer only (2026-12-25, offline-tested, not run on GitHub yet): output formats `output.aspect` = 9:16 / 16:9 / 1:1
/ 4:5 (a non-9:16 clip is always REVIEW: QA `output_format`); text auto-avoid; `render.static_motion` (a still panel, e.g. a
static page while the creator talks, drifts slowly inside a 1.03 zoom; TJR type on; it settles no QA check, the freeze
rule measures the drawn clip); `cuts.ending.snap` (start / end moved to a clean pause, TJR type on); `framing.zoom.min_fit`
(a too-wide chart / column shown whole down to x0.8, TJR type); engine layouts face_crop / blur_fit drawn with the source
border cut; `render.edge_text` (2026-12-26, default on: a text line cut by the cam / window crop edge is trimmed / moved
out of the cut; QA `edge_text` REVIEWs any left). 2026-12-26b (after run 51925749778, offline-tested only):
`render.window_frame` (window segments re-framed on the real source picture with QA content_centered's own measurement:
content centred, sidebar / watchlist / divider out or page-coloured, a big text line cut at the window's left / right edge
taken wholly in by a shift or a wider crop, never below x0.8; kept only when the QA view improves); `render.crop_border`
(flat source band in the columns a face_crop / blur_fit shows is cut); `render.static_motion` v2 (still spans also on the
whole frame = the engine freeze rule's own panel, every panel drifts, the step sized so one step clears the threshold,
the drawn clip re-measured as the freeze rule does, up to 3 renders, then a cut at word gaps when nothing else clears it;
the numbers in verdict `edl.static_motion`); title placement ignores faces in still pictures / page media (tweet avatars)
by QA face_in_window's rule; QA `edge_text` also reads the window's left / right edges (text >= 24 px on screen) and
content_centered no longer reads a chart crosshair as a divider. On the engine path none of these act.

## 3c. Text on the clip (2026-12-25; full guide docs/TEXT.md)
Title on/off (`title.enabled`), your own title (`title.text_source=fixed,title.text="..."`), text per clip
(`presets/<campaign>/texts.json` or `text.clips.c3.title.text=...`), extra lines (`text.items`), positions
(`title.position` / `captions.position` = auto / top / upper_third / center / lower_third / bottom / custom + `x_pct`,
`y_pct`; per format `*.position_by_format.<aspect>`), caption modes (`captions.mode` = style / word_highlight / phrase /
plain), keep text off faces / tweets / charts (`title.auto_avoid=true`, repo renderer). Captions are always the spoken
words (QA `caption_layer`); your own words go in the title or a text item. TJR: captions off by default, title on at the
automatic place, title auto-avoid on (repo renderer). Check a campaign after a text change: `python -m bulk.doctor <c>`.
An owner-written title is not judged by the hook-title gate (QA `title_text` SKIPPED, says why).
Public results: PASS clip, REVIEW still, and for FAIL one still at the middle + one inside each failing freeze / black
span (at most 3); verdict.json for every clip.

## 4. Feedback -> style preset (reused automatically next time)
Owner verdict as `{"verdict":"approve|reject|revise","reasons":["framing:pan_too_fast", ...],"preserve":["captions"],"clip":"c3","job_id":"..."}`.
`python -m bulk.presets feedback <campaign> <footage_type> feedback.json [--clip-style framing.json]`, commit the changed
`presets/<campaign>/<footage_type>.json`. Tags and bounded effects: `python -m bulk.presets` (help text).
Free-text reasons are kept in `history[]`. Approved styles are listed in `approved[]` and used by every later job.

## 5. Rules
No automatic retries; a failed stage is diagnosed before one more run. Campaign compliance wins over ranking. A clip
whose framing confidence is < 0.6 is rendered but marked REVIEW (`framing_handoff`). Do not edit code to fix one clip.

## 6. Architecture (2026-12-22, universal campaign spec; 2026-12-24 types, registries, moments)
Full picture: docs/ARCHITECTURE.md (stages + JSON contracts, cache keys, re-run one stage alone, registries, real vs stub,
how to add a campaign / type / layout / signal / QA check). Every switch and where it is on: docs/SWITCHES.md (generated,
`python -m bulk.switches --write`; a test fails when stale). Check a campaign before a run: `python -m bulk.doctor <campaign>`
(validates every layer for every footage type; lists switches on/off, reserved ones switched on, layouts and their
render status, QA policies, moment signals). Campaign types: `presets/_types/<type>/` (`python -m bulk.spec types`);
a campaign sets `"type"` and only what differs.
Data flow: job -> **discover** (bulk/signals.py, bulk/discover.py: ranked candidates) -> **plan** (bulk/plan.py: engine
planner, length restore, finish_thought, hashtags; spec `resolve <campaign> any`) -> **spec resolve** per render job
(bulk/spec.py -> spec.json, sha logged) -> **render_bridge** (bulk/render_bridge.py: router framing + zoom, spec_apply,
caption styles, fonts) -> **engine** (encrypted ucl/produce.py: render + engine verify) -> **qa_output** (bulk/qa_output.py,
spec QA policy) -> **verdict** (bulk.yml: worst of engine + output QA, explicit settle rules, public results).

Module map: `bulk/spec.py` schema/layers/overrides/validation/CLI; `bulk/spec_apply.py` spec -> plan (captions, title,
graphics on/off, unhonoured list); `bulk/placement.py` free-space text placement + platform safe zones;
`bulk/caption_styles.py` data-driven caption styles (presets/_default/caption_styles.json), title box + emoji overlays,
graphics; title styles in presets/_default/text_styles.json; `bulk/fonts.py` installs the vendored font library (fonts/, ids in presets/_default/fonts.json, lookups `bulk/fontlib.py`); `framing/` router (classify, registry,
methods/facecam_screen.py incl. zoom-to-focus with framing/focus.py: per-segment crops, render_bridge.segments_filter); `bulk/qa_output.py` output checks (incl. `ending`, `zoom`);
`bulk/presets.py` legacy presets + owner feedback; `bulk/overlays.py`, `bulk/qa_registry.py`, `bulk/layouts.py` registries;
`bulk/moments/` moment-first ingest; `bulk/util.py` shared helpers; `bulk/doctor.py`, `bulk/switches.py`.

Extension points: new footage method -> `framing/methods/<type>.py` + `framing/registry.py METHODS`; new caption style ->
`caption_styles.json` (campaign file for campaign-only styles); new graphic -> `bulk/caption_styles.py GRAPHICS` (+
`GRAPHIC_OVERLAYS`) + spec section + `spec_apply`; new QA check -> `bulk/qa_output.py` + `qa.checks`; new spec key ->
`_default/campaign.json` + `CHOICES/RANGES` + docs/CAMPAIGN_SPEC.md + a reader or `NOT_IMPLEMENTED`.

Hook titles (2026-12-23 owner: "THIS IS CRAZY" is not a title): write them with `python -m bulk.titles prompt --campaign
<c>`: the specific who / what / surprising detail of THIS clip, names and exact numbers from the transcript or the screen,
no hype words, no claim that is not said or shown, 4-12 words, <= 60 chars. Write 3 candidates and keep the best that
passes `python -m bulk.titles check "<title>" --spoken "<transcript>" --screen "<post text>" --campaign <c>`; none passes
-> no title. Put the screen text you used in the plan clip's `title_evidence` (plan.py moves it to meta; qa_output
`title_text` checks support against it + spoken words + screen OCR). The render gate (spec_apply) replaces or drops a
generic title (`title.rules.on_reject`). Title and captions have separate looks (`title.*` vs `captions.*`; default title
clean_card = Montserrat Bold sentence case on a dark rounded card) and may never share a font. Every on-screen element
has an on/off switch; table with override syntax in docs/CAMPAIGN_SPEC.md "On-screen switches". Style library
(2026-12-23): 20 title styles, 22 caption styles, 42 OFL/Apache fonts; pick with title.style / captions.style / title.font /
captions.font (docs/CAMPAIGN_SPEC.md "Fonts and text styles", previews docs/style_library/*.jpg). TJR: captions off by default.

NOT built yet (reserved keys, listed in spec_unhonoured when switched on): rendering of the layouts full_frame,
podcast_split, gaming_facecam, passthrough, sports_follow on the ENGINE path (geometry in framing.json, engine framing +
REVIEW framing_fallback; render.engine=repo draws them, not yet run on GitHub); slides and unmapped footage types use the marked engine fallback; HUD avoidance;
moments -> render ran once on GitHub (run 51808525751, from_moments=true render_engine=repo: 5 clips, 0 PASS; fixes
2026-12-25 not yet run);
per-shot spec by footage type inside one clip (render resolves facecam_screen); output aspects 1:1 / 16:9 / 4:5 on the
ENGINE path (repo renderer draws them); watermark,
CTA, intro hook card, music bed, spec control of sfx, peak punch-in; caption translation / language choice; spoken
banned-word bleeping from the spec, required on-screen text, logo blur; LLM emoji tags beyond what the planner already
writes; number_pop / quote_line generation (drawn only when a plan carries them); per-platform length targets;
`feedback` (bulk.presets) still writes the legacy `<footage_type>.json`, which the spec maps.
