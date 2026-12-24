"""Layout registry (catalogue): pure data, stdlib only. Lives in bulk/ because every runner job checks out bulk/ (the
matrix job resolves the spec without framing/); bulk/spec.py validates layout names against it without loading numpy.

One entry per framing layout (a method that turns a shot into output geometry). framing/registry.py binds each name to
its function; spec `framing.layout_for.<footage_type>` picks the layout per footage type and `framing.layouts.<name>`
holds its switch + settings. `render` says how far the layout reaches today:
  bridge       rendered by bulk/render_bridge.py (real output geometry)
  geometry     the layout's geometry is computed and written to framing.json, but the bridge does not render it yet:
               the engine's own framing is used and the clip is marked REVIEW (framing_fallback) + spec_unhonoured
  engine       the engine's own auto framing (marked fallback)
  repo: True   drawn by the repo renderer (bulk/render/layouts.py) when spec render.engine=repo (2026-12-24); with
               render.engine=engine the `render` status above still holds
Add a layout: framing/methods/<name>.py with frame(shot, footage_type, **ctx) -> FramingResult, an entry here, a
`framing.layouts.<name>` section in presets/_default/campaign.json, and tests (docs/ARCHITECTURE.md "Add a layout")."""

LAYOUTS = {
    "facecam_screen": {"module": "framing.methods.facecam_screen", "render": "bridge", "repo": True, "status": "real",
                       "footage": ("facecam_screen",),
                       "doc": "streamer cam cut out and fixed on top, screen window below (native scale or zoom-to-focus)"},
    "full_frame": {"module": "framing.methods.full_frame", "render": "geometry", "repo": True, "status": "real geometry",
                   "footage": ("irl", "talking_head", "unknown"),
                   "doc": "9:16 crop of a landscape frame that follows the main live face (IRL, talking head)"},
    "podcast_split": {"module": "framing.methods.podcast_split", "render": "geometry", "repo": True, "status": "real geometry",
                      "footage": ("podcast_multi",),
                      "doc": "two speakers stacked (split) or the active speaker full height (active_speaker)"},
    "gaming_facecam": {"module": "framing.methods.gaming_facecam", "render": "geometry", "repo": True, "status": "real geometry",
                       "footage": ("gameplay", "facecam_screen"),
                       "doc": "facecam panel on top, gameplay crop below centred on the action (no-cam shots: gameplay only)"},
    "passthrough": {"module": "framing.methods.passthrough", "render": "geometry", "repo": True, "status": "real geometry",
                    "footage": ("vertical", "talking_head"),
                    "doc": "vertical-native source scaled to 1080 wide (fit, blurred pad when the aspect differs)"},
    "sports_follow": {"module": "framing.methods.sports_follow", "render": "geometry", "repo": True, "status": "real geometry",
                      "footage": ("unknown", "irl", "gameplay"),
                      "doc": "9:16 crop that follows the action (activity points / motion), slower pans, wider hold"},
    "fallback": {"module": "framing.methods.fallback", "render": "engine", "status": "marked fallback",
                 "footage": ("talking_head", "podcast_multi", "gameplay", "irl", "vertical", "slides", "unknown"),
                 "doc": "engine auto framing, marked fallback (confidence 0.5 -> agent handoff)"},
}


def names():
    return tuple(LAYOUTS)


def rendered(name, engine="engine"):
    """Drawn for real: by render_bridge (engine path), or by bulk/render when render.engine=repo."""
    d = LAYOUTS.get(name) or {}
    return d.get("render") == "bridge" or (engine == "repo" and bool(d.get("repo")))
