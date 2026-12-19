"""Method registry and router. One method module per footage type behind frame(shot, **ctx) -> FramingResult.
Only facecam_screen is a proper method this round; the rest route to a clearly marked fallback."""
from .interface import HANDOFF_BELOW, TYPES
from .classify import classify
from .methods import facecam_screen, fallback
from . import handoff

METHODS = {"facecam_screen": facecam_screen.frame}
for _t in TYPES:
    METHODS.setdefault(_t, fallback.frame)          # talking_head, podcast_multi, gameplay, irl, vertical, slides, unknown


def drop_static_faces(shot, tol=4):
    """A face that sits on the same pixels (<= tol px) in 3+ samples is a picture (GIF, photo, thumbnail, avatar), not a
    live person: removed from the samples (2026-12-19 corpus case tjr_xpage_c1: a GIF beside the cam was taken as the cam).
    -> number of faces removed. Needs >= 3 samples; a shot with only static faces keeps them (nothing better to go on)."""
    if len(shot.samples) < 3: return 0
    allf = [(i, f) for i, s in enumerate(shot.samples) for f in s.faces]
    def same(a, b): return max(abs(a.x1 - b.x1), abs(a.y1 - b.y1), abs(a.x2 - b.x2), abs(a.y2 - b.y2)) <= tol
    static = [f for i, f in allf if len({j for j, g in allf if j != i and same(f, g)}) >= 2]
    live = [f for _, f in allf if not any(f is g for g in static)]
    if not static or not live: return 0
    for s in shot.samples: s.faces = [f for f in s.faces if not any(f is g for g in static)]
    return len(static)


def route(shot, **ctx):
    nstatic = drop_static_faces(shot)
    ftype, cconf, cwhy = classify(shot)
    if nstatic: cwhy = cwhy + [f"{nstatic} static face(s) dropped (picture, not a live person)"]
    res = METHODS[ftype](shot, footage_type=ftype, **ctx)
    res.footage_type = ftype
    res.reasons = [f"classifier: {ftype} ({cconf}): " + "; ".join(cwhy)] + res.reasons
    res.confidence = round(min(res.confidence, max(cconf, 0.0) + 0.3), 2)   # a shaky type caps the method
    if res.confidence < HANDOFF_BELOW:
        res.handoff = handoff.request(shot, res)
    return res
