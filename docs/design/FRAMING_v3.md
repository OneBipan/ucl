# UCL Framing v3: design before build (2026-12-19 19:55 Asia/Kathmandu)

Status: DESIGN ONLY. Nothing is built or run until the owner says go.

## 1. Why the last three rounds kept breaking

Each fix was a single heuristic patched into the renderer, and each one was checked only by a QA test that measured something else:

| Round | Fix | What broke next | Root cause |
|---|---|---|---|
| arch1b | crops in px | wrong basis 1280 vs 1920, so the sidebar was shown | no coordinate contract |
| arch2 | norm crops, facecam auto-detect, follow | window dodges the cam sideways only, so the post is cut on the left; a GIF was taken for the facecam | decisions from one signal each; no model of the page |
| arch2 QA | frame_check (blank/uniform/enlarged) | passed all 4 defective clips | QA tested "is the frame empty", not "is the content inside" |

The lesson: **no single detector decides, every decision is checked against an explicit goal, and QA checks the same goal independently on the output.** And: **test on a corpus before spending render minutes.**

## 2. Target architecture (universal: any creator, source, layout, aspect ratio)

Pipeline per clip, all on the GitHub runner, CPU only, free:

1. **Shot split.** Scene-cut and layout-change detection. Every later decision is per shot, never per clip (cams move, streamers switch scenes, full-screen cam moments).
2. **Region map per shot** (sampled frames, temporal voting):
   - faces (YuNet), each with confidence and persistence over time
   - overlay rectangles (stable edges over time)
   - text blocks (OCR boxes) and their size in px
   - media blocks (embedded video/game: high motion inside a stable rect)
   - UI chrome (sidebars, nav, menus: static, low change, at the edges, repeated text)
   - burned-in captions, chat overlays, logos/watermarks (campaign: no logos)
   - cursor/activity (frame difference)
3. **Role classifier.** The regions become roles: `facecam`, `content` (what the person is looking at: post + its media, game, chart), `chrome`, `noise`. Rules:
   - facecam = overlay rect that contains a real face in most samples (not one frame, which is how the GIF got through); a profile box is only a prior.
   - content = the union of text and media blocks the activity points at, minus chrome.
4. **Layout solver** (constraint scoring, not if/else). Candidates: split cam/content, content only, face only, full frame with pads, guest split. Each candidate is scored on:
   - content coverage: the share of the content block inside the window (target 100%, no text box clipped at an edge)
   - cam exclusion in 2D: the window may sit above, right or left of the cam, anywhere it does not overlap the cam
   - chrome share in the panel (target < 15%)
   - legibility: OCR text x-height in phone pixels (target threshold, see open decision A)
   - stability: no more than N layout switches per clip
   - Best candidate wins. If the best score is under threshold, an **agent handoff** gets the stills plus the top 2 to 3 candidates (structured request, any AI can answer). The answer is saved as a source-profile prior, so the same source does not ask again.
5. **Follow inside the allowed area.** The target is the content block's center, not raw motion; hysteresis, smoothing, reset at shot changes, never leaves the allowed rect.
6. **Captions.** Captions are rendered as their own layer. QA checks that layer, not OCR of the final frame, so source page text can never pollute the caption check again. Detect source burned-in captions and avoid double captions.
7. **Cut edges.** The planner snaps start/end to sentence ends from ASR punctuation + silence (≤250 ms pad), as a hard constraint before rendering.
8. **Output QA = the same goals measured on the rendered frames, independently:**
   - face present and centred in the cam panel (detector run on the output)
   - content text clipped at a panel edge → FAIL
   - chrome share, legibility at phone size, blank/frozen panel (frozen = the c1 GIF case)
   - caption layer vs plan, cut edges vs sentence boundaries

## 3. Problems this is designed for in advance

Facecam in any corner, or moved mid-stream; cam hidden or full-screen; two or more people (guest/podcast); no face (gameplay, screen only); vertical, 4:3, letterboxed or pillarboxed sources; black bars; dark scenes where faces fail; GIFs, avatars and thumbnails with faces; scrolling pages and popups; chat overlays; burned-in captions; source logos and watermarks; tiny text; IRL camera footage (no screen at all); scene switches inside one clip.

## 4. Regression corpus in CI (stops the fix, break, fix loop)

- `tests/framing_corpus/`: short stills and 3 s clips per layout type: TJR X page (cam bottom-left), Kai GTA, BC.GAME vertical, Karma Lake, a podcast/guest case, IRL, plus synthetic layouts (every corner, 4:3, letterbox, two faces, GIF face, scrolling).
- Each case has expected roles and boxes, and an expected layout.
- A cheap GitHub job (`framing-tests.yml`, about 2 to 3 runner-min, no render) runs on every engine push. **No render benchmark is dispatched until it is green.**
- Every owner rejection or QA miss becomes a new corpus case, so the same bug cannot come back.
- Footage for the corpus is fetched by the GitHub job from authorized sources, never into the sandbox. Only derived stills (no audio) are kept, privately, in the encrypted pack.

## 5. Build order (each step has its own tests; one render only at the end)

1. Corpus + framing-tests job (expected results written first, so they fail at the start).
2. Region map + role classifier.
3. Layout solver + agent handoff + profile priors.
4. Follow v2.
5. Caption layer QA, sentence-snapped cuts.
6. Output QA v2.
7. Corpus green → ONE render bench on TJR plus ONE non-TJR source (universality), with runner-minutes stated first.

Estimate: build is mostly local CPU and agent work; GitHub cost about 2 to 3 min per test run plus about 15 billed min per render bench.

## 6. Open decisions for the owner

- **A. Legibility vs "no zoom".** Without any enlargement, post text in a 1920-wide source shown 1080 wide is unreadable on a phone. Proposal: allow a static fit of the content block to the panel width (no animated zoom, no zoom past the content edges). Yes or no.
- **B. Uncertain layouts.** Ask the agent (default, as above), or always fall back to the safest layout with no question.

## 7. Existing open-source parts to install on GitHub instead of hand-building (found 2026-12-19 20:05)

- **osbytes/reelsaw** (AGPL-3.0, Docker image on GHCR, self-hosted free): layouts face / split / stack with webcam tile / content region / inset / fit; YuNet + tracker; drops static and printed faces (our GIF case); tripod camera; PP-OCR text; scene cuts; LR-ASD active speaker; framing eval fixtures. Gap: a corner webcam over a screen share puts the whole frame on top (sidebars stay). docs/LAYOUTS.md.
- **docling-project/ScreenParser** (Apache-2.0, YOLO11-L, IBM/ETH): detects 55 web UI classes incl. Side Bar, Navigation Bar, Video, Image, Text, Avatar, Logo. Solves sidebar/chrome vs content. Ultralytics runtime, CPU ok.
- **lrvaka/reel-maker** (Apache-2.0): OCR + saliency per-shot crop; README documents our exact failure (trading stream sharing a social feed framed the nav sidebar), no chrome concept.
- Others: pyautoflip, FrameShift, Dynamic-Facial-Framing (gaming facecam mode), vertix, VerticalMaker, AutoFrame (LR-ASD).
Plan: reelsaw (or its framing logic) for faces/tile/tracking + ScreenParser for content region, inside our produce.yml. Needs license and CPU-time check before adoption.
