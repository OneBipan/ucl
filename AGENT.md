# AGENT.md — operating UCL bulk clipping (any AI or human; no source reading needed)

Everything runs on GitHub Actions (`.github/workflows/bulk.yml`). You dispatch, read JSON, answer only what is asked.
Inputs/outputs are encrypted with the repo secret `UCL_KEY` (AES-256-CBC, PBKDF2 200 000, salted:
`openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass env:UCL_KEY -in X.enc`). Nothing is ever published.

## 1. Job
`jobs/<job>.json.enc` = `{"job_id", "sources": [{"id", "kind": "ytdlp", "url", "requirements", "brand"}]}` and an evidence
pack `packs/pack-<source>.enc` (analyze workflow output: transcript words, timeline, media map). Campaign style and
discovery rules live in `presets/<campaign>/` (`discovery.json`, `<footage_type>.json`); missing files fall back to
`presets/_default/`. A new campaign = copy `_default`, set `compliance` (hashtags, negative/banned patterns).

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
job/source/campaign. Artifacts `clip-<n>` -> `verdict.json` (`final` PASS/REVIEW/FAIL = worst of engine QA and output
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
