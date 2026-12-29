# framing/ — universal framing router (interface doc)

```
shot ──► classify.py ──► registry.METHODS[type] ──► FramingResult ──► confidence < 0.6 ? handoff.request() : render
```
- `interface.py`: the common contract. **Input** `Shot` = span on the clip clock, source size W x H, time-ordered `Sample`s
  (ScreenParser regions as `Box(label, conf)`, live faces as `Box`), transcript `words` [{w,s,e}] on the clip clock, optional
  `hints` (e.g. `reelsaw_layout`). **Output** `FramingResult` = method, footage_type, layout, confidence 0-1, `cam` box +
  `cam_h` (fixed top panel), `window` {w,h} (source px, native scale, constant = no zoom), `path` [Keyframe t,x,y] (eased
  between keys, max 600 px/s), `targets` (what the window keeps whole, and why), `fallback` flag, `reasons`, `handoff`.
- `classify.py`: per-shot footage type, rule-based and explainable: `facecam_screen`, `talking_head`, `podcast_multi`,
  `gameplay`, `irl`, `vertical`, `slides`, `unknown`. A facecam is "a live face inside a smaller picture box", anywhere.
- `registry.py`: `METHODS` maps every type to a method `frame(shot, footage_type=..., **ctx) -> FramingResult`;
  `route(shot)` classifies, runs the method, caps confidence by the classifier's, attaches a handoff when < 0.6.
- `methods/facecam_screen.py`: the only proper method this round (owner rules 2026-12-19: cam detected per shot, cam panel
  fixed on top, lower window pans only, native scale, window starts at the target's left edge, an embedded video in view is
  kept whole, transcript cue words pick video vs post/text, nav List Items are not content). Spec `framing` arrives as
  `ctx["cfg"]`: `zoom.mode fit_content` = zoom-to-focus (2026-12-23, `framing/focus.py`): per sample the target the
  streamer is focused on (playing video > picture / media block > post column > panel; never a page-wide box or one over
  the sidebar), crop = target + author line + margin in the panel's aspect, zoom per SEGMENT (<= zoom.max); segments
  split on a target change (cut at a sentence end / word gap), < focus.min_seg_s merged. `window` = {w, h (segment 0),
  panel_h, scale, zoom "focus", cam_h_need, segments [{t0, t1, w, h, scale, kind, focus, content, path, cut,
  sidebar_x, sidebar_in_window, target_whole, video_cut}]}; targets carry the crop per sample. `ctx["force_cam_h"]` =
  the clip's cam panel height. Samples may carry `pix` / `pix_next` (grey frames 0.4 s apart) for pixel layout + motion.
  `content_priority`, `include_header`, `follow.mode none`, pan/hold/cam frac still drive zoom mode none.
  `ctx["force_window"] = (w, h, cam_h)` gives every shot of a clip one geometry. Mode `none` = the native rule above.
- `methods/fallback.py`: every other type, **marked** `fallback=True`, layout `reelsaw:<layout>` when reelsaw decided the
  shot, else `existing:engine_auto` (engine `ucl/framing.py`); confidence 0.5, so it always goes to an agent.
- `handoff.py`: `framing_review` request (files in/out, agent-agnostic; answer `accept | fix_cam | fix_window | reject_shot`).
- `run.py`: glue on a framing-trial run (trial plan + beat stills + ScreenParser boxes + reelsaw decisions + words) ->
  `<clip>.framing.json`, `handoff/<shot>.json`, one 1080x1920 phone still per beat. Needs Pillow (engine venv).
- `cam_border.py` (PROTOTYPE, not routed): facecam box from static borders + a persistent live face (YuNet), no
  ScreenParser; idea from NeonClipping (AGPL, idea only, own code). Results: finders-v2 REPORT / docs/SOURCES_FINDERS.md.
- `tests/`: `python -m unittest discover -s framing/tests -t .` (stdlib only; run in framing-trial.yml before installs).

Adding a type: write `methods/<type>.py` with `frame()`, register it in `METHODS`, add tests. Never change the interface
shape without updating this file and the tests.
