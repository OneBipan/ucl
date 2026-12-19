# BULK bench 1 (2026-12-19 21:15-21:44 NPT) — TJR Kick VOD (75 min), job tjr5, campaign preset tjr
Commits on OneBipan/ucl ucl-v1: 225627d (bulk system), a245a40 (compliance handoff fix + tjr5 plans), e293ff6 (render_bridge path fix); main c1469c1 (registers bulk.yml).

## Discovery run 50505176782 (success): wall 206 s, runner 197 s, 5 billed min (estimate was ~10-12 min)
steps s: decrypt 4, install 15, CED install 2, proxy fetch 8 (160p, 133.5 MB, deleted after signals), signals 144 (audio 8.3, visual 15.3, CED-tiny 20.5, Kick chat 100.1: 899 pages, 3 failed, 5,456 msgs), discover 0, plan 1
signals used: audio_db, shout, laugh, shout_tag, cheer, scene, motion, chat_msgs, chat_spam, chat_emote, cue
peaks 165 -> after de-dupe 119 -> selected 38 (30.5/h; target 13, cap 38); per hour {'h1': 34, 'h2': 4}
uncertain -> agent: 0 by the code (bug: a compliance flag on D030 did not hand off; fixed in a245a40); agent (Hark) rejected D030 (banned content) -> 19 plans.

## Top 20 (rank, id, start mm:ss, length, category, score, families, compliance, reason)
1. D024 39:37.9 29s shock 14.27 audio+chat+transcript+visual OK money=[] | laugh z=4.0; shout_tag z=4.0; cheer z=4.0 | cues: shock(oh my god)
2. D005 17:39.7 27s reaction 14.245 audio+chat+visual OK money=[] | laugh z=4.0; shout_tag z=4.0; shout z=4.0
3. D030 51:09.6 23s money 13.64 audio+chat+transcript+visual FLAG banned content (slur) money=['1 million'] | laugh z=4.0; shout_tag z=4.0; cheer z=4.0 | cues: money(1 million, million)
4. D007 21:47.8 22s reaction 11.409 audio+chat+visual OK money=[] | laugh z=4.0; shout_tag z=4.0; shout z=4.0
5. D031 51:49.7 25s roast 11.237 audio+chat+visual OK money=[] | shout_tag z=4.0; laugh z=2.72; cheer z=4.0 | cues: roast(dumb), spend(order)
6. D004 16:33.6 36s shock 9.946 audio+chat+visual OK money=[] | laugh z=4.0; shout_tag z=4.0; cheer z=4.0 | cues: shock(crazy)
7. D012 27:56.9 22s shock 9.265 audio+chat+transcript+visual OK money=[] | laugh z=4.0; chat_msgs z=2.7; cue z=1.6 | cues: shock(crazy, insane)
8. D006 18:53.0 36s trade 8.898 audio+chat+visual OK money=[] | laugh z=4.0; shout z=4.0; chat_spam z=4.0 | cues: trade(red)
9. D028 44:14.9 26s shock 8.841 audio+chat+transcript+visual OK money=[] | laugh z=4.0; shout z=3.75; chat_spam z=4.0 | cues: shock(crazy), hot_take(honestly)
10. D018 36:12.0 22s shock 8.398 audio+chat+visual OK money=[] | shout z=4.0; chat_emote z=2.15; chat_spam z=1.89 | cues: shock(holy)
11. D033 58:58.4 28s shock 8.177 audio+chat+visual OK money=[] | shout z=4.0; chat_spam z=2.7; chat_emote z=2.15 | cues: shock(insane)
12. D016 34:43.6 29s clip_request 8.117 audio+chat+transcript+visual OK money=[] | laugh z=4.0; cue z=3.0; chat_msgs z=2.02 | cues: clip_request(clip the, clippers)
13. D002 9:14.6 27s clip_request 8.082 audio+chat+transcript+visual OK money=[] | laugh z=3.02; chat_msgs z=2.7; shout_tag z=1.85 | cues: clip_request(clippers)
14. D009 24:12.0 23s hype 8.052 audio+chat+transcript+visual OK money=[] | chat_msgs z=3.37; shout z=4.0; cue z=2.6 | cues: hype(yes)
15. D025 40:58.7 25s money 7.659 audio+chat+transcript OK money=['12 million', '50 million'] | laugh z=4.0; shout_tag z=4.0; cue z=2.6 | cues: money(12 million, 50 million, million), shock(insane)
16. D038 72:22.1 26s money 7.614 audio+chat+transcript+visual OK money=['$2 m'] | cue z=2.5; chat_msgs z=2.02; shout z=2.25 | cues: money($2, million), spend(buying), hype(massive)
17. D036 69:55.1 25s shock 7.547 audio+chat+transcript+visual OK money=[] | shout_tag z=2.0; chat_emote z=2.15; chat_msgs z=1.35 | cues: shock(insane)
18. D019 36:50.8 22s shock 7.542 audio+chat+transcript+visual OK money=[] | shout z=4.0; chat_msgs z=2.02; cue z=2.4 | cues: shock(crazy, unbelievable), spend(gifted)
19. D037 71:49.1 24s hype 7.401 audio+chat+transcript+visual OK money=[] | chat_msgs z=2.02; cue z=2.3; shout_tag z=2.54 | cues: hype(we did it), trade(longer), hot_take(honestly)
20. D029 47:01.6 25s trade 7.253 audio+chat+visual OK money=[] | chat_spam z=4.0; shout_tag z=2.45; chat_emote z=2.15 | cues: trade(es, liquidity, nasdaq)

## Render runs
1) 50505659678 success (jobs), 206 s wall, 2,122 runner-s, 45 billed min: all 19 mp4 rendered, engine QA crashed (ModuleNotFoundError evidence_sheet: bridge path) -> all FAIL. Fixed e293ff6.
2) 50506226108 success, 225 s wall, 2,453 runner-s, 52 billed min (tests 7 s, warm 20 s, matrix 15 s, 19 clip jobs 76-150 s).
per-step s (min/avg/max): decrypt 3/5/6, install 12/14/16, screenparser install 0 (cache), fetch 0 (segment cache hit; run 1 fetch 1/2/3), render 38/77/111, qa_output 3/3/4
verdicts: 1 PASS, 17 REVIEW, 1 FAIL
c01 D002 REVIEW: engine:captions=REVIEW; output:window_edges: REVIEW; output:framing_handoff: REVIEW
c02 D004 REVIEW: output:framing_handoff: REVIEW
c03 D005 REVIEW: engine:cut_edges=REVIEW
c04 D006 REVIEW: engine:cut_edges=REVIEW
c05 D007 REVIEW: engine:freeze=REVIEW; engine:captions=REVIEW
c06 D009 REVIEW: engine:captions=REVIEW; engine:frame_check=REVIEW; output:window_edges: REVIEW; output:framing_handoff: REVIEW
c07 D012 REVIEW: engine:freeze=REVIEW
c08 D016 REVIEW: engine:captions=REVIEW; engine:cut_edges=REVIEW; output:window_edges: REVIEW; output:framing_handoff: REVIEW
c09 D018 REVIEW: engine:cut_edges=REVIEW
c10 D019 REVIEW: engine:cut_edges=REVIEW; output:framing_handoff: REVIEW
c11 D024 PASS: all checks PASS
c12 D025 REVIEW: engine:captions=REVIEW
c13 D028 REVIEW: engine:captions=REVIEW; engine:cut_edges=REVIEW; output:framing_handoff: REVIEW
c14 D029 REVIEW: engine:captions=REVIEW; output:window_edges: REVIEW; output:framing_fallback: REVIEW
c15 D031 REVIEW: engine:captions=REVIEW; engine:cut_edges=REVIEW; output:framing_handoff: REVIEW
c16 D033 REVIEW: engine:captions=REVIEW; output:window_edges: REVIEW; output:framing_handoff: REVIEW
c17 D036 REVIEW: engine:captions=REVIEW; output:window_edges: REVIEW; output:framing_handoff: REVIEW
c18 D037 REVIEW: engine:captions=REVIEW; output:window_edges: REVIEW; output:framing_handoff: REVIEW
c19 D038 FAIL: engine:captions=FAIL; output:window_edges: REVIEW; output:framing_handoff: REVIEW

## Findings / next (not done: one-run rule)
- framing: 'target N px wider than window' penalises 1-px overruns (1081 vs 1080) -> handoff on 12/19 clips; add a 5 % tolerance (crop by <=54 px of page margin).
- 'no content region' on chart/full-page shots (13 samples): needs a chart/large-panel target rule (gameplay/chart type method).
- D031 (IRL video inside the page) framed as facecam: classifier needs a 'video-in-page with face' guard.
- planner shortens clips below preset min_len (9-14 s on c01-c03): planner must respect presets cuts.min_len.
- engine captions REVIEW on 12 clips (OCR of page text behind band, known), cut_edges REVIEW 7, freeze REVIEW 2.
- discovery fills to the 30/h cap: floor too low for a hype-heavy stream; tune floor in presets/tjr/discovery.json from owner verdicts.
