# OSS framing trial — 2026-12-19 (run 50499095722)

Workflow `.github/workflows/framing-trial.yml` (manual), helpers `ci/oss/`. One ubuntu-24.04 job, 4 CPU, CPU only, no paid API,
no LLM, no database. Footage fetched on the runner exactly as `produce.yml` (pack + `ucl/sections.py fetch`); results left
the runner only as the encrypted 1-day artifact. Bench: the 4 TJR clips of job `tjr4` (X/Twitter page, facecam bottom-left).
Wall 394 s, 390 runner-s, 7 billed min (estimate before dispatch ~12). Installs: ScreenParser 37 s, reelsaw 24 s (first run,
caches then saved). ScreenParser 1.4 s/still (20 stills, 30 s). reelsaw decision+render 238 s for 240 s of footage.

## What ran
- **ScreenParser** (docling-project, Apache-2.0 weights, HF rev f029e565, sha256 checked) via ultralytics 8.4.249 on
  torch 2.14.1+cpu, imgsz 1280, conf 0.10, iou 0.10 (model-card settings), 1 still per beat.
- **reelsaw** v0.60.2 (4a7b438, AGPL-3.0) from source: its own `sampleFaces` (YuNet, tile/inset/divider probes),
  `sampleClipText` (PP-OCRv4 det), `detectScenes`, `segmentLayouts` + `holdFaceThroughStacks`, render with its own
  `layoutFilter` per segment (`ci/oss/ucl-frame.ts`, modelled on reelsaw's `src/eval/tools/sample-shot.ts`).
  reelsaw's CLI / MCP need the full stack (Postgres, workers, transcription + language model for projects/clip prep), and the
  GHCR image ships only the minified bundle without the eval tools, so neither was usable standalone. The render here is
  framing only (no captions, no active-speaker pass, no `fitTextHeavy` post-pass).

## Findings
ScreenParser (20 stills):
- Facecam: boxed as `Image` at the right bounds (x 0-617, y 730-1080) in 18/20 stills (conf 0.19-0.46). Class is generic
  `Image`, not "webcam": it needs a face check to tell the cam from other pictures.
- Left nav / right sidebar: **never detected** (0 `Side Bar`, 0 `Navigation Bar` in 20 stills).
- Post: the post column boxed once (c2 b03, `Image` 616-1189 x full height, conf 0.11); other boxes are over-wide
  (e.g. 283-1564 = post + sidebar) or missing.
- Embedded video: the reply GIF in c1 boxed as `Video` (0.18-0.23); c2's embedded plane video and c1's post image never
  boxed as Video/Image. Domain gap: trained on rendered web screenshots, not a scaled browser inside a stream with overlays.
reelsaw (4 clips):
- Facecam: picks the right person every time (largest live face at x 0.1-0.2, y 0.7-0.8); the GIF face was dropped as a
  static/looping face in c1 (98 frames) and another page face in c4 (217 frames). **No webcam tile found** (tile=null), so it
  has no cam box, only a face point.
- Layout: alternates `stack` ("small webcam in a corner over screen content": whole frame shrunk on top, face-sized speaker
  crop below that includes nav text) and `fit` ("square video inside the frame 18-82 %": the X page's white margins read as a
  pillarboxed video, centre 18-82 % fitted over blur, sidebars included). c1 4 segments, c2 2, c3 7, c4 5. Neither layout
  shows the post legibly. reelsaw's own docs record the same failure classes (`shots-screencast-corner-webcam`,
  `shots-couch-multicam-guest-story` tweet-card case).

## Owner rules vs the tools
1. Facecam anywhere, per shot: reelsaw detects faces per frame and segments per shot (good), drops static faces (good), but its
   stack trigger is corner/size based and its tile box failed here. ScreenParser gives a tight box per still. Usable together:
   YuNet face inside a ScreenParser `Image` box, per shot.
2. Fixed cam on top, lower window pans only: not in reelsaw (stack puts the whole frame on top and the speaker below; panel
   regions are static; its tripod path follows faces, not screen content). Must stay ours (framing.py follow path).
3. Watched/discussed content fully visible: neither tool links transcript words to regions. ScreenParser's Video/Image recall
   on stream frames is too low to guarantee "whole video in window"; reelsaw has no concept of it.
4. Universal: reelsaw rules are general but tuned on podcasts/interviews; ScreenParser on web pages. Both fail on this
   common streamer layout.

Phone-frame still rule tested (owner, native scale): cam panel on top (ScreenParser cam box scaled to 1080 wide), lower
1080-wide source window at native scale starting at the post's left edge. With a 573-px post this always shows ~340 px of the
right sidebar; c1's own ScreenParser boxes gave the edge from the reply GIF (x 629, clips ~13 px of post text), the c2 post
box edge (616) was correct.

## Licences
reelsaw AGPL-3.0: running it privately (Actions, own footage) creates no obligation; distributing it or offering a modified
version as a network service does. `ci/oss/ucl-frame.ts` only imports reelsaw modules at run time; do not copy reelsaw code
into the engine. ScreenParser weights Apache-2.0, but **ultralytics is AGPL-3.0** too; an ONNX export
(christianengel/ScreenParser-ONNX, onnxruntime only, third party, unverified) would avoid ultralytics.

## Recommendation
- reelsaw: do not adopt as the framing engine. Keep only as reference for ideas (static-face drop, per-shot segmentation,
  tripod dead zone) re-implemented from the description, not code.
- ScreenParser: adopt only as one signal (facecam/picture boxes, conf >= 0.15, confirmed by a face). Not for sidebar/post/
  video regions. If kept, test the ONNX export to drop ultralytics/torch.
- Post/video window: keep our own detection (page columns from vertical edges/whitespace + OCR text + motion for playing
  video), transcript words to pick the target, window at native scale per the owner rule, fixed cam panel on top.

## Router added after the run (committed, tests 13/13 locally, NOT yet run on GitHub)
`framing/` (see `framing/README.md`): per-shot classifier -> method registry (one `frame()` interface) -> FramingResult ->
agent handoff below 0.6. Only `facecam_screen` is a real method; all other types route to a marked fallback
(`reelsaw:<layout>` or `existing:engine_auto`). Replayed locally on this run's boxes/decisions (no footage re-fetched):
7 shots, all classified facecam_screen; c1 window at x 629 (reply GIF kept whole, post text edge clipped ~13 px, conf 1.0 —
a known blind spot), c2 shot 5 at x 616 (post column, conf 0.77), c2 shots 1/3, c3, c4 handed off (ScreenParser gave no
post box or an over-wide one; no zoom allowed). Next run of framing-trial.yml runs the tests + router on the runner.
