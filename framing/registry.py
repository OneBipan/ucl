"""Method registry and router. One layout module per footage kind behind frame(shot, footage_type, **ctx) -> FramingResult.

Route per shot: footage-type classifier -> layout. The layout comes from the spec (ctx cfg = spec `framing` section):
`framing.layout_for.<footage_type>` names a layout of bulk/layouts.py whose `framing.layouts.<name>.enabled` is true.
A type the spec does not map (or no cfg at all) keeps the old route: facecam_screen -> its method, every other type ->
the clearly marked fallback (engine framing). TJR maps only facecam_screen -> facecam_screen, so its route is unchanged."""
from .interface import HANDOFF_BELOW, TYPES
from .classify import classify
from .methods import facecam_screen, fallback, full_frame, podcast_split, gaming_facecam, passthrough, sports_follow
from . import handoff

METHODS = {"facecam_screen": facecam_screen.frame}
for _t in TYPES:
    METHODS.setdefault(_t, fallback.frame)          # talking_head, podcast_multi, gameplay, irl, vertical, slides, unknown

# layout name (bulk/layouts.py) -> function; test_layouts checks the two lists match
LAYOUT_FUNCS = {"facecam_screen": facecam_screen.frame, "full_frame": full_frame.frame, "podcast_split": podcast_split.frame,
                "gaming_facecam": gaming_facecam.frame, "passthrough": passthrough.frame, "sports_follow": sports_follow.frame,
                "fallback": fallback.frame}


def layout_for(ftype, cfg):
    """Spec-selected layout for this footage type, or None (old route). Disabled or unknown layouts -> None (the spec
    validation already rejects those; this guard keeps a hand-made cfg from routing to a switched-off layout)."""
    if not cfg: return None
    name = (cfg.get("layout_for") or {}).get(ftype)
    if not name or name not in LAYOUT_FUNCS: return None
    if name != "fallback" and not ((cfg.get("layouts") or {}).get(name) or {}).get("enabled"): return None
    return name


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
    lay = layout_for(ftype, ctx.get("cfg"))
    fn = LAYOUT_FUNCS[lay] if lay else METHODS[ftype]
    res = fn(shot, footage_type=ftype, **ctx)
    res.footage_type = ftype
    res.reasons = [f"classifier: {ftype} ({cconf}): " + "; ".join(cwhy)] + ([f"layout: {lay} (spec framing.layout_for.{ftype})"] if lay and lay != "facecam_screen" else []) + res.reasons
    res.confidence = round(min(res.confidence, max(cconf, 0.0) + 0.3), 2)   # a shaky type caps the method
    if res.confidence < HANDOFF_BELOW:
        res.handoff = handoff.request(shot, res)
    return res
