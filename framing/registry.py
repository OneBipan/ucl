"""Method registry and router. One method module per footage type behind frame(shot, **ctx) -> FramingResult.
Only facecam_screen is a proper method this round; the rest route to a clearly marked fallback."""
from .interface import HANDOFF_BELOW, TYPES
from .classify import classify
from .methods import facecam_screen, fallback
from . import handoff

METHODS = {"facecam_screen": facecam_screen.frame}
for _t in TYPES:
    METHODS.setdefault(_t, fallback.frame)          # talking_head, podcast_multi, gameplay, irl, vertical, slides, unknown


def route(shot, **ctx):
    ftype, cconf, cwhy = classify(shot)
    res = METHODS[ftype](shot, footage_type=ftype, **ctx)
    res.footage_type = ftype
    res.reasons = [f"classifier: {ftype} ({cconf}): " + "; ".join(cwhy)] + res.reasons
    res.confidence = round(min(res.confidence, max(cconf, 0.0) + 0.3), 2)   # a shaky type caps the method
    if res.confidence < HANDOFF_BELOW:
        res.handoff = handoff.request(shot, res)
    return res
