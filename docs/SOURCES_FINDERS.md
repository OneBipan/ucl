# Sources + moment finders (finders-v2)

Code: `bulk/sources/` (where footage comes from) and `bulk/finders/` (where the moments are). Tests:
`bulk/tests/test_finders_v2.py` (offline: fixtures + synthetic signals, no network). Zero paid services: yt-dlp
(Unlicense), TwitchDownloaderCLI (MIT), gdown (MIT), faster-whisper (MIT) + Whisper base.en (MIT), CED-tiny via
sherpa-onnx (Apache-2.0), OpenCV / PySceneDetect (BSD), ffmpeg, YuNet face model (OpenCV Zoo, MIT; facecam prototype),
WeSpeaker CAM++ speaker embedding `wespeaker_en_voxceleb_CAM++.onnx` (Apache-2.0, 29 MB, sha256 00eddc01af58afef..., from
github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models; voice_gate).

Borrowed ideas (2026-12-29 OSS bake-off, `CLIPPING-system/02_work/oss_bakeoff/REPORT.md`):
- `bulk/finders/audio_transient.py`: scoring design adapted from **highlight-detector** (github.com/uralozden/highlight-detector,
  commit 92bcdfd, **MIT License, Copyright (c) 2026 uralozden and highlight-detector contributors**): loudness vs a
  rolling 120 s median, spectral-flux transients at ~3 robust SDs, weighted quadratic-mean blend. Re-implemented (no
  source lines copied); attribution kept in the file header because the design and its constants come from there.
- Round 3 (2027-01-01, `REPORT_round2.md` / `REPORT_round3_moments.md` / `REPORT_round3_edit.md`), ideas only, our own code:
  `bulk/finders/action_windows.py` from **ShortsFlow** `game` mode (github.com/ghost1412/shortsflow, MIT);
  chat "clip it" calls in `chat_heat.py` from **Hypeline** (github.com/Angel-Casas/Hypeline, MIT); the spectral-flatness
  noise weight in `audio_transient.py` (cfg `flatness`, off by default) from **clipforge-audio** (github.com/X3KLE/clipforge-audio,
  MIT); `viewer_clips.py` from **clip-origins** (github.com/SuperSonicHub1/clip-origins, Unlicense). `beats.py` uses
  **beat_this** small0 (github.com/CPJKU/beat_this, MIT code + weights, checkpoint sha256 6074be2c... pinned in
  ci/finder_models.sh `--beats`) when torch is installed, else its numpy tracker.
- `framing/cam_border.py` (prototype): facecam = static border + live face, idea from **NeonClipping** (AGPL-3.0).
  Idea only, written from scratch; no NeonClipping code read into or copied into this repo.
- Merge of adjacent candidates in `combine.py`: our own code.

## 1. Sources: one interface

```python
from bulk.sources import open_source
src = open_source(url, workdir)          # first matching adapter wins
src.meta()                               # id, title, duration, platform, published, channel
src.list_items(filter, limit)            # channel / folder / profile -> [Item]; filter = card source.filter (must / not / newer_than)
src.fetch_span(a, b, out_mp4, height)    # only [a, b] is downloaded where the platform allows it
src.fetch_audio(out_wav, a, b)           # 16 kHz mono
src.fetch_proxy(out_mp4, 144, fps, a, b) # small video for visual finders
src.fetch_chat(a=, b=)                   # [(t_s, user, text)]
src.fetch_heatmap()                      # YouTube "most replayed"
```

| Adapter | URL | Works (sandbox, 2026-12-27/28) | Notes |
|---|---|---|---|
| KickVOD | kick.com/<ch>/videos/<uuid> | meta, list, span, audio windows, proxy, chat | chat = web.kick.com history (75 min VOD: 5,492 msgs, 183 s). Audio windows ~1 s each over HLS. |
| TwitchVOD | twitch.tv/videos/<id> | meta, list, span, audio (Audio_Only), proxy, chat | chat via TwitchDownloaderCLI (1 h: 9.6 s). 1 h audio 61 s wall; 30 min 144p proxy 55-71 s. |
| YouTube | watch / shorts / @channel | list (flat / RSS), title, heatmap (watch page) | **media blocked from datacenter IPs** (sign-in / bot check on every client, also with PO-token server). See section 4. |
| SocialPost | tiktok.com, x.com / twitter.com, instagram.com | TikTok yes, X yes (74 s post, 10 s), **Instagram no** | IG reel: "Main webpage is locked behind the login page"; the embed page has no video URL. Needs cookies (UCL_YTDL_COOKIES) or the browser path. |
| DriveSource | drive.google.com file / folder | folder listing (5 files, 6 s), file download + span + audio (1.7 MB 5 s, 49 s clip 10 s) | public files only; file name from the view page `<title>`; whole file downloaded once. |
| DirectFile | http(s) media URL, local path, file:// | yes | ffmpeg seeks (range requests). The owner-upload path. |

Environment (all optional): `UCL_YTDL_COOKIES` = Netscape cookies.txt passed to yt-dlp (module and CLI),
`UCL_YTDL_PROXY` = proxy URL for yt-dlp, `UCL_POT_URL` = bgutil PO-token HTTP server, `UCL_CED_DIR` = CED model dir,
`UCL_SPK_MODEL` = speaker model file or the dir holding wespeaker_en_voxceleb_CAM++.onnx (voice_gate; without it the gate is skipped),
`HF_HOME` = where the Whisper model is cached.

## 2. Finders

A card lists finders (`finder: [...]`). `run_all` runs them in a fixed order on one `Context` that fetches audio /
proxy / chat / heatmap **once** and shares it. Earlier finders' candidates (`ctx.prior`) and curves (`ctx.series`)
are visible to later ones.

| Finder | Signal | Cost (CPU s per source hour, 2 cores shared) |
|---|---|---|
| chat_heat | unique chatters per 10 s vs a 10 min rolling median (z, lift); bots / !commands dropped; spam = one user, ignored. **Laugh density**: distinct senders laughing (KEKW, LMAO, emote names containing KEK / LUL / laugh) even when total volume does not jump. Peak = burst onset - 6 s. Classifies laugh / hype / shock / sad. **"Clip it" calls**: >= 3 distinct senders typing clip it / clip that / clipped / CLIP per 10 s lift the burst they fall in (+0.05 per sender, max +0.15) or become a chat_clipcall candidate (<= 0.8, peak 10 s before the first call); `clip_calls: false` turns it off. | ~0 |
| audio_tags (laughs / screams / cheers) | CED-tiny AudioSet tags, 2 s windows. Scope `all` or `around` earlier candidates. | 17 (around) - 39 (all, 1 thread) |
| speech | faster-whisper base.en int8, word timestamps + VAD. Timed words for edges and text; punchline candidates from reaction phrases x loudness, plus **agreement**: a line followed (within -2..+12 s) by a chat burst, chat laughter or a laugh / cheer tag. | 127-214 (around); ~0.2 CPU s per transcribed second |
| audio_transient (= impacts / crashes) | sound hits with no words or laugh: spectral flux + loudness vs the TRAILING 120 s median, and an impact check (level step >= 6 dB vs the 3 s before; a step out of near-silence, i.e. an unmute, is skipped). Weight 0.55 in the combiner: it lifts a moment another finder backs (crash + scream tag). Never passes alone unless run with `solo: true` (cutscene sound effects are hits too). | <1 (0.2 s per 10 min) |
| action_windows (opt-in) | gameplay action with few words: 10 s windows (2 s stride) scored by loudness + frame motion (64x36 grey proxy diff) as robust z vs the source, minus words/s when a transcript exists; both loud AND moving required. Peak = strongest level step in the window; evidence runs 5 s past it. Weight 0.5; never alone unless `solo: true`. voxy crash 566-578: with audio_transient it went from missed to rank 5. | ~4 (0.6 s per 10 min, needs the proxy) |
| viewer_clips (opt-in) | clips viewers made on this VOD: Twitch GQL `video.clips` (public web client id), Kick channel clips API (created_at - VOD start - duration). Score 0.45 + 0.13 log10(views). Skips cleanly with no clips / another platform / HTTP error. None of our 3 test windows had any. | ~0 (1 s HTTP per VOD) |
| replay_heat | YouTube most-replayed peaks | ~0 |
| voice_gate (after the finders, on whenever speech ran; `voice_gate: {"on": false}` in card or cfg turns it off) | streamer vs game / video audio: speaker embedding (CAM++) per sentence, streamer enrolled without labels as the cluster spread over the most distinct minutes; laughter / cheer tags, speech lines and tag-based speech agreement re-weighted by p(streamer). Screams and sound hits are not gated. See section 2b. | 17 (around, 291 sentences) - 58 (all) |
| visual_scenic | 144p 4 fps proxy: cuts (PySceneDetect), optical flow, clean-frame score, overlay boxes (facecam / HUD) | 46 |
| beats | song tempo / bars / drop (helper for montage cards) | <1 per song |
| whole_file | the whole short post is the moment | 0 |

`audio_segments(scope="around")`: windows run from `around_s` before a candidate's start to `1.5 x around_s` after its
end (capped at peak + 60 s), so the follow-up line after a chat burst is transcribed too.

## 2b. voice_gate (bulk/finders/voice_gate.py)

Problem: CED and Whisper hear the game too (cutscene laughter, applause, NPC dialogue) and scored it as the streamer's
reaction. The gate asks, per candidate, "is this the streamer's mic voice?" with CPU only:

1. Embed every transcribed sentence (>= 1 s; short lines padded around their centre) with the CAM++ speaker model
   through sherpa-onnx (~0.06 CPU s per sentence, 1 thread).
2. Enroll the streamer without labels: average-linkage cosine clustering (>= 0.45) of the sentence embeddings, at most
   400 sentences (even sample over time); the streamer is the cluster spread over the most distinct minutes (NPC /
   video voices come in scenes, the streamer talks all stream), ties by seconds; needs >= 3 sentences and >= 8 s or the
   gate is skipped (info says why). `enroll_spans` [[a, b], ...] (e.g. the stream's opening talk) override the clustering.
3. p = (cosine to the centroid - 0.12) / (0.30 - 0.12), clipped; score x (0.2 + 0.8 p) for speech lines and laughter /
   cheer tags. A line "agreed with" by a laughter / cheer tag keeps only p(that laughter) of its agreement (the tag
   curve's peak in the agreement window, embedded over [peak - 1, peak + 2] s). Signals: voice_sim, voice_p,
   voice_gate, speech_agree_gated_from; `why` gets "voice: streamer / not the streamer (sim x)". report.json
   `voice_gate` has the enrollment (top clusters), counts and CPU.
4. Not gated: screams (a game scream in a crash is event evidence, like a sound hit) and audio_transient.

Measured (voxy GTA 6 window, 48 sentences labelled from facecam + burned game subtitles): CAM++ AUC 0.998 (game <=
0.16, streamer >= 0.15 cosine), 3D-Speaker ERes2Net 0.926 (2.5x the CPU), facecam mouth motion (YuNet landmarks) 0.944
at ~23x the CPU (720p decode), so mouth motion is not wired. Source separation (Demucs / MDX) was not needed and would
not help the core case: a vocals stem keeps NPC dialogue too. Before / after numbers: CLIPPING-system/02_work/finders_v2/REPORT.md.

Limits: a laugh window that mixes the streamer laughing with game applause scores as the streamer (correct when they
do laugh, voxy 273-278 s); a lone 0.3 s word is padded to 1 s and is less reliable; two streamers / a duo on one mic
enroll as one voice only if one dominates; a stream that is mostly video watching with the streamer silent could
enroll the video's narrator (check report.json voice_gate.top). Thresholds come from one GTA window (+ Kai, TJR as
checks): needs more labelled windows before tightening.

## 3. Combiner (bulk/finders/combine.py)

1. Reaction candidates within `join_s` (12 s) are one moment; fused score = noisy-OR of finder score x weight
   (chat 1.0, audio 0.9, replay 0.9, speech 0.6). Peak = strongest time-precise signal (audio / speech).
2. Edges from the card: start = peak - lead_in_s, moved **earlier** to a sentence start / shot cut within 5 s (sentence
   start gets 0.3 s pre-roll, a cut none); end = max(peak + reaction_s, end of the evidence), moved later to a sentence end
   within 5 s; then held in [min_s, max_s] (lead-in cut first, down to 6 s).
3. Quality bar, no quota: fused >= 0.5 and (>= 2 finders, or one finder >= 0.72). Speech alone gets two ways through:
   (a) the audience agrees (speech_agree >= 0.25 and its score >= 0.6) or (b) a strong reaction phrase said loud
   (cue weight >= 0.9, >= 6 dB over the local median, score >= 0.8). Either sets fused = max(fused, 0.8 x score).
4. Topics: the clip's words and chat (>= 3 different senders) are matched against gambling / drugs / alcohol / sexual
   word lists -> `flags`. If the card bans the topic (`rules.banned_topics`, `source.niches_banned`, `rules.no_gambling`)
   or a banned brand logo name (`brand.ban_logos`, e.g. stake / rainbet) is said, the moment is dropped with reason
   `card bans <topic> (...)` and stays visible in moments_dropped.json. Word lists flag figurative uses too
   ("gamble trade" on a trading stream): flags are for review, a ban drops conservatively.
5. **Merge adjacent** (after the bar, before dedupe; `merge: false` turns it off): passing reaction moments whose edges
   touch (next start - previous end <= `merge_gap_s` 3 s, overlap included) and that **share support** (both have chat
   evidence — a chat burst / laugh density or a line the chat agreed with — or both have audio-reaction evidence — a laugh
   / scream / cheer tag, a sound hit, or a line a tag agreed with; loud speech alone is not support) become one moment:
   setup of the first through reaction of the last. Held to the card's max_s (fixed_s when set): tail cut first while
   >= 3 s stays after the last member peak, else the head while lead_min_s stays before the first peak; if neither fits,
   they stay separate. Score and peak = the strongest member's (no inflation); members in `merged_from`, originals in
   moments_dropped.json as `merged into A-B`. A merge that would pull a banned topic into the clip is not made.
6. Dedupe: IoU >= 0.35 or peaks within join_s keep the stronger. Zero moments is a valid answer.

Speech cue `omg` also matches "my god" / "my gosh" without "oh" (Whisper drops the "oh": Kai "who put that lake there"
line was missed once because of it).

## 4. CLI

```
python -m bulk.finders run --url URL --out DIR [--card card.json] [--range A B] [--audio wav --chat json --proxy mp4]
                           [--cache DIR] [--sheet N] [--cfg '{"speech":{"scope":"around"},"_combine":{...}}']
python -m bulk.finders recombine --out DIR --card card.json [--chat json]   # re-rank a run offline (no fetch, no models)
python -m bulk.finders list --url CHANNEL --must "GTA 6" --not "GTA 5"
python -m bulk.finders caps
```

Outputs in DIR: moments.json (CARD_SCHEMA rows + kind, finders, edges, flags, speech_pass, text), moments_dropped.json
(with the reason), candidates.json, words.json, series.json, report.json (per finder counts, wall / CPU s, CPU per
source hour, fetch timings), contact_sheet.jpg (4 frames per top moment: start, peak-2, peak+1, end-1).

## 5. YouTube on runners

Datacenter IPs (this sandbox; GitHub-hosted runners are the same class) get "Sign in to confirm you're not a bot" on
the player for every yt-dlp client, also with deno + yt-dlp-ejs + a bgutil PO-token server. What still works without
the player: channel listing, RSS, watch-page title and heatmap (until HTTP 429). Mitigation order (cheapest / safest
first):

1. Avoid YouTube media when the creator also streams on Twitch / Kick (same content, chat as a bonus signal).
2. Owner upload / Drive folder of the source (DriveSource / DirectFile) — no platform risk at all.
3. yt-dlp with a PO-token provider (bgutil) on the runner — cheap, sometimes enough on fresh IPs; failed here.
4. Cookies of a throwaway account (`UCL_YTDL_COOKIES`) — works today on most IPs; account can be flagged; never the
   owner's main account.
5. A home / residential connection (`UCL_YTDL_PROXY`, or a self-hosted runner at home) — most reliable; costs nothing if
   it is the owner's own machine, otherwise a paid service (not used).

## 6. Known gaps

- Streamer vs game audio: voice_gate (2b) now down-weights game laughter / NPC lines; it needs the speaker model file
  and timed words. Game SOUND EFFECTS still count as hits (audio_transient is not gated: crashes are game sounds
  too); a hit plus a real streamer line still passes (voxy elevator 156-168 s: the streamer's own joke + elevator sound).
- Facecam: `framing/cam_border.py` is a prototype, not wired into the router. On 30 frames each of Kai / TJR / voxy it
  found the cam box with IoU 0.95 / 0.99 (bordered / borderless corner cam) and a low-confidence face-only box (IoU 0.72)
  for voxy's cut-out cam; the router's classifier without ScreenParser gives no cam box at all on these (faces only).
  Tuned on those same three windows (GT boxes drawn by hand): needs a held-out check before wiring.
- Instagram single posts need cookies or the browser path.
- Topic word lists are English only and literal.
