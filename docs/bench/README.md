# Bench summaries (sanitized: no keys, no footage, no clip media)

All work below ran on GitHub Actions (`produce.yml`); results are encrypted 1-day artifacts. Nothing was published.

## Bench 1 — 2026-12-19, engine `ucl-arch1b` (engine_inc/016), job `tjr4`
- Runs: sheets 50469273202 (87 s wall, 123 runner-s), render 50469672941 (390 s wall, 629 runner-s, per_worker 2). 16 billed min.
- Planner: 5 candidates, 40 decisions, 18 below confidence 0.6 asked to the agent. Agent rejected 1 candidate, answered
  14 decisions on the other 4 (beats, headings, lower-panel crops) using AGENT.md only.
- Result: 4 rendered, 4 REVIEW / 0 PASS. Reasons: caption OCR also read source-page text behind the caption band;
  cut_edges heuristic (clip ends right before the next word).
- Defect found by looking at frames: lower-panel crops were given in 1280x720 evidence pixels but applied to 1920x1080
  footage, so 3 of 4 lower panels showed the site sidebar instead of the post/video.

## Bench 2 — 2026-12-19, engine `ucl-arch2` (engine_inc/017), job `tjr4`, render stage only
Engine changes: crops declared in a basis (`basis: "norm"` fractions; bare pixel crops rejected); renderer reads the real
source size; panel-shaped window at <=1:1 (no zoom), never over the facecam; facecam detected per clip (YuNet + overlay
edges, profile box only a hint); activity follow with dead zone and smoothing; pre-render still check per beat
(`frame_check` REVIEW + `<clip>.frames.jpg`); beat edges padded to silence (<=250 ms).
Plans: the bench 1 agent answer with crops converted to normalised fractions (`jobs/tjr4_plans.json.enc`).
Known open: caption OCR mask for the source page behind the band (not done); small post text may be hard to read without zoom.
Results: see the section added after the run.

### Bench 2 results — run 50491216390 (render stage, per_worker 2)
- success; wall 470 s, runner 769 s, 15 billed min. All rendering, facecam detection, follow and frame checks ran on the runner.
- 4 clips: 0 PASS, 3 REVIEW, 1 FAIL. FAIL = caption OCR read source-page text behind the band (one critical number missed);
  REVIEW = cut_edges heuristic on all 4, caption OCR on 2, upper-panel freeze on 1.
- Crop-basis defect from bench 1 is gone. New defects found by looking at frames: (1) one clip's facecam was detected on an
  image in the page instead of the streamer's camera (overlay-edge detection trusted over the profile hint); (2) the
  no-zoom window avoids the facecam only horizontally, so it starts right of the camera column: post text is cut at the
  left and the page's right sidebar fills ~40 % of the panel; the agent's normalised crop was not used by the window;
  (3) the pre-render frame check passed all of these.
