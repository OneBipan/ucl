"""Overlay registry: every on-screen element (and the audio extras that sit beside them), its switch, who draws it and
whether it is built. Pure data (stdlib). bulk/spec.py derives GRAPHIC_SWITCHES and the reserved NOT_IMPLEMENTED switches
from it, docs/SWITCHES.md lists it (python -m bulk.switches), python -m bulk.doctor shows which are on.

kind:  text      drawn by bulk/caption_styles.py (ASS) through bulk/spec_apply.py
       graphic   an engine graphic the planner may add; spec_apply removes it from the plan when <switch> is false
       extra     not drawn yet (reserved): switching it on lists it in spec_unhonoured, nothing pretends to work
Order matters: GRAPHIC_SWITCHES keeps the order spec_apply has always used.
Add an overlay: an entry here, a section with `enabled` in presets/_default/campaign.json, the drawing code (caption_styles
or the engine), the QA check that measures it (bulk/qa_registry.py) and a test."""

MASTER = "overlays.enabled"       # false removes every on-screen element

OVERLAYS = (
    {"id": "captions", "switch": "captions.enabled", "kind": "text", "built": True, "by": "bulk/caption_styles.py",
     "qa": ("caption_layer", "text_placement"), "doc": "speech captions (style registry presets/_default/caption_styles.json)"},
    {"id": "caption_emoji", "switch": "captions.emoji.enabled", "kind": "text", "built": True, "by": "bulk/caption_styles.py",
     "qa": (), "doc": "keyword / planner emoji inside caption pages"},
    {"id": "title", "switch": "title.enabled", "kind": "text", "built": True, "by": "bulk/caption_styles.py + bulk/titles.py",
     "qa": ("title_text", "text_placement"), "doc": "hook title for the whole clip (gate bulk/titles.py)"},
    {"id": "title_emoji", "switch": "title.emoji.enabled", "kind": "text", "built": True, "by": "bulk/caption_styles.py",
     "qa": (), "doc": "emoji image beside the title"},
    {"id": "name_tag", "switch": "name_tag.enabled", "kind": "graphic", "built": True, "by": "engine", "qa": (), "doc": "streamer name badge"},
    {"id": "meter", "switch": "meter.enabled", "kind": "graphic", "built": True, "by": "engine", "qa": (), "doc": "label + % bar"},
    {"id": "number_pop", "switch": "number_pop.enabled", "kind": "graphic", "built": True, "by": "engine (drawn only when a plan carries one)",
     "qa": (), "doc": "big number pop"},
    {"id": "quote_line", "switch": "quote_line.enabled", "kind": "graphic", "built": True, "by": "engine (drawn only when a plan carries one)",
     "qa": (), "doc": "short quote line"},
    {"id": "end_card", "switch": "end_card.enabled", "kind": "graphic", "built": True, "by": "engine", "qa": (), "doc": "end card"},
    {"id": "progress_bar", "switch": "progress_bar.enabled", "kind": "graphic", "built": True, "by": "engine", "qa": ("edge_band",),
     "doc": "progress bar"},
    {"id": "emoji_inline", "switch": "emoji_inline.enabled", "kind": "graphic", "built": True, "by": "engine", "qa": (),
     "doc": "stand-alone emoji graphic"},
    {"id": "flash", "switch": "flash.enabled", "kind": "graphic", "built": True, "by": "engine", "qa": (), "doc": "white flash at a cut"},
    {"id": "zoom_punch", "switch": "zoom_punch.enabled", "kind": "graphic", "built": True, "by": "engine", "qa": (), "doc": "punch zoom at a beat"},
    {"id": "splash_insert", "switch": "splash_insert.enabled", "kind": "graphic", "built": True, "by": "engine", "qa": (),
     "doc": "Remotion splash overlay"},
    {"id": "watermark", "switch": "watermark.enabled", "kind": "extra", "built": False, "by": "-", "qa": (), "doc": "watermark not built"},
    {"id": "cta", "switch": "cta.enabled", "kind": "extra", "built": False, "by": "-", "qa": (), "doc": "CTA overlay not built"},
    {"id": "intro_hook", "switch": "intro_hook.enabled", "kind": "extra", "built": False, "by": "-", "qa": (), "doc": "intro hook card not built"},
    {"id": "music", "switch": "music.enabled", "kind": "extra", "built": False, "by": "-", "qa": (), "doc": "music bed not built"},
    {"id": "sfx", "switch": "sfx.enabled", "kind": "extra", "built": False, "by": "-", "qa": (), "doc": "spec control of engine sfx not built"},
    {"id": "punch_in", "switch": "punch_in.enabled", "kind": "extra", "built": False, "by": "-", "qa": (), "doc": "punch-in not built"},
)

# reserved switches outside the overlay list (framing / compliance), same 'not built' contract
OTHER_RESERVED = (("framing.hud_avoid.enabled", "HUD avoidance not built"), ("compliance.logo_blur", "logo blur not built"))


def graphic_switches():
    """Spec sections whose `enabled` removes an engine graphic (spec_apply), in the historical order."""
    return tuple(o["id"] for o in OVERLAYS if o["kind"] == "graphic")


def not_implemented():
    """{switch path: why} for every reserved (not built) switch."""
    d = {o["switch"]: o["doc"] for o in OVERLAYS if not o["built"]}
    d.update(dict(OTHER_RESERVED))
    return d


def by_id(i):
    return next((o for o in OVERLAYS if o["id"] == i), None)
