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

## 3. Render (one run, one job per clip)
Encrypt the (edited) `bulkplans.json` to `jobs/<job>_bulkplans.json.enc`, commit, dispatch `stage=render` with the same
job/source/campaign (optional `overrides`, e.g. `captions.enabled=false`; every render job resolves the spec once and logs
its sha256; verdict.json carries `spec_sha256` and `spec_unhonoured`). Artifacts `clip-<n>` -> `verdict.json` (`final` PASS/REVIEW/FAIL = worst of engine QA and output
QA, with reasons), `clips/<fid>_c<n>.mp4` (+ `.phone.jpg`, `.plan.json`, `.qa_output.json`), `framing/framing.json`
(router decision per shot), `logs/times.txt` (seconds per step). Deliver only PASS without review; REVIEW needs a look.

## 4. Feedback -> style preset (reused automatically next time)
Owner verdict as `{"verdict":"approve|reject|revise","reasons":["framing:pan_too_fast", ...],"preserve":["captions"],"clip":"c3","job_id":"..."}`.
`python -m bulk.presets feedback <campaign> <footage_type> feedback.json [--clip-style framing.json]`, commit the changed
`presets/<campaign>/<footage_type>.json`. Tags and bounded effects: `python -m bulk.presets` (help text).
Free-text reasons are kept in `history[]`. Approved styles are listed in `approved[]` and used by every later job.

## 5. Rules
No automatic retries; a failed stage is diagnosed before one more run. Campaign compliance wins over ranking. A clip
whose framing confidence is < 0.6 is rendered but marked REVIEW (`framing_handoff`). Do not edit code to fix one clip.

## 6. Architecture (2026-12-22, universal campaign spec)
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
`bulk/presets.py` legacy presets + owner feedback.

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

NOT built yet (reserved keys, listed in spec_unhonoured when switched on): proper framing methods for talking_head,
podcast_multi (speaker switching), gameplay (HUD avoidance), irl, vertical, slides (all use the marked engine fallback);
per-shot spec by footage type inside one clip (render resolves facecam_screen); output aspects 1:1 / 16:9; watermark,
CTA, intro hook card, music bed, spec control of sfx, peak punch-in; caption translation / language choice; spoken
banned-word bleeping from the spec, required on-screen text, logo blur; LLM emoji tags beyond what the planner already
writes; number_pop / quote_line generation (drawn only when a plan carries them); per-platform length targets;
`feedback` (bulk.presets) still writes the legacy `<footage_type>.json`, which the spec maps.
