"""Fallback for every footage type without its own method yet (talking_head, podcast_multi, gameplay, irl, vertical,
slides, unknown). CLEARLY MARKED: fallback=True, confidence 0.5 (< handoff threshold, so an agent reviews it).
Uses reelsaw's layout decision when one was computed for the shot (shot.hints["reelsaw_layout"], from
ci/oss/ucl-frame.ts), else the engine's existing auto framing (ucl/framing.py)."""
from ..interface import FramingResult


def frame(shot, footage_type="unknown", **ctx):
    rl = shot.hints.get("reelsaw_layout")
    layout = f"reelsaw:{rl}" if rl else "existing:engine_auto"
    return FramingResult(f"fallback:{footage_type}", footage_type, layout, 0.5, fallback=True,
                         reasons=[f"no proper {footage_type} method yet; using {layout}"])
