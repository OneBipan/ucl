"""whole_file: for provided cuts (brand footage, a trailer, an owner-made edit): the file itself is the moment.
If it is longer than the card's max length the combiner cuts it to its best window (using whatever other finders
scored); if it is shorter than min it is still returned (flagged) -- the card decides (loop, slow-down, or skip)."""
from .common import cand


def run(ctx, cfg=None):
    d = ctx.dur
    if d <= 0: return {"candidates": [], "series": {}, "info": {"skipped": "unknown duration"}}
    return {"candidates": [cand("whole_file", "whole", ctx.t0 + d / 2, (cfg or {}).get("score", 0.7), ctx.t0, ctx.t0 + d,
                                why=f"provided cut, {d:.1f} s used whole", whole_s=float(d))],
            "series": {}, "info": {"duration": d}}
