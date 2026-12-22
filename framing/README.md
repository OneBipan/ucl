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
  `ctx["cfg"]`: `zoom.mode fit_content` (owner approved 2026-12-22) makes the window the content target + author header +
  margin in the panel's aspect, scaled up to 1080 wide (scale <= zoom.max, constant per shot; `window` gains `panel_h`,
  `scale`, `zoom`; `cam_h + panel_h = 1920`); `content_priority`, `include_header`, `follow.mode none`, pan/hold/cam frac.
  `ctx["force_window"] = (w, h, cam_h)` gives every shot of a clip one geometry. Mode `none` = the native rule above.
- `methods/fallback.py`: every other type, **marked** `fallback=True`, layout `reelsaw:<layout>` when reelsaw decided the
  shot, else `existing:engine_auto` (engine `ucl/framing.py`); confidence 0.5, so it always goes to an agent.
- `handoff.py`: `framing_review` request (files in/out, agent-agnostic; answer `accept | fix_cam | fix_window | reject_shot`).
- `run.py`: glue on a framing-trial run (trial plan + beat stills + ScreenParser boxes + reelsaw decisions + words) ->
  `<clip>.framing.json`, `handoff/<shot>.json`, one 1080x1920 phone still per beat. Needs Pillow (engine venv).
- `tests/`: `python -m unittest discover -s framing/tests -t .` (stdlib only; run in framing-trial.yml before installs).

Adding a type: write `methods/<type>.py` with `frame()`, register it in `METHODS`, add tests. Never change the interface
shape without updating this file and the tests.
