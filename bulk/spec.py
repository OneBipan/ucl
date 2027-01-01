#!/usr/bin/env python3
"""Campaign spec: one schema, layered (stdlib only). Docs: docs/CAMPAIGN_SPEC.md.

Layers, later wins (dicts merge key by key, lists are replaced):
  1. presets/_default/campaign.json            every key with its generic default (this file IS the schema's type source)
  1b. presets/_types/<type>/campaign.json      campaign TYPE preset (react_facecam_screen, irl, podcast, gaming, talking_head,
                                               sports): what every campaign of that kind shares; <type> = the campaign's
                                               "type" key (or a run override type=<t>)
  2. legacy presets of the campaign            presets/<campaign>/discovery.json and presets/<campaign>/<footage_type>.json,
                                               mapped to spec keys (old files keep working; the new file wins where it sets a key)
  3. presets/<campaign>/campaign.json          only what differs for the campaign
  4. <layer 1, 1b and 3>.by_footage.<footage_type> per footage type sections (default, type, then campaign)
  5. run overrides                             "captions.enabled=false,framing.zoom.max=1.6" or JSON
The resolved spec also carries _registry (caption styles, emoji map, fonts) and _meta (layers, overrides, sha256).

usage: python -m bulk.spec resolve <campaign> <footage_type> [--overrides S | --overrides-env VAR] [--out spec.json]
       python -m bulk.spec validate <campaign>          (every layer and every by_footage type)
       python -m bulk.spec keys                        (flat key list with type and default)
       python -m bulk.spec styles [campaign]           (title + caption style ids)
       python -m bulk.spec fonts                       (font ids)
       python -m bulk.spec types                       (campaign type presets)
       python -m bulk.spec validate-types              (every type preset, alone on _default)
Switches (every enabled flag, generated): docs/SWITCHES.md (python -m bulk.switches). Health check: python -m bulk.doctor.
"""
import copy, difflib, hashlib, json, os, re, sys
from . import fontlib as FL
from . import overlays as OV, qa_registry as QR, layouts as LY

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "presets")
TYPES_DIR = "_types"            # presets/_types/<type>/campaign.json
FOOTAGE_TYPES = ("facecam_screen", "talking_head", "podcast_multi", "gameplay", "irl", "vertical", "slides", "unknown")
LOCKED_REQUIRED = QR.LOCKED_REQUIRED     # never advisory (compliance / hard faults); one list: bulk/qa_registry.py

CHOICES = {
    "output.aspect": ("9:16", "16:9", "1:1", "4:5"),
    "captions.case": ("style", "upper", "lower", "sentence", "asis"),
    "captions.position": ("auto", "seam", "top", "upper_third", "center", "lower_third", "bottom", "custom"),
    "captions.mode": ("style", "word_highlight", "phrase", "plain"),
    "title.position": ("auto", "top", "upper_third", "center", "lower_third", "bottom", "custom"),
    "output.facecam_screen_by_format.*": ("stack", "full_source"),
    "captions.emoji.source": ("keywords", "llm_tag", "none"),
    "captions.animation": ("style", "none", "pop", "bounce", "fade", "karaoke"),
    "title.text_source": ("hook", "auto", "fixed", "none"),
    "title.case": ("style", "as_is", "upper", "lower", "sentence", "title"),
    "title.weight": ("style", "regular", "medium", "semibold", "bold", "extrabold", "black"),
    "captions.weight": ("style", "regular", "medium", "semibold", "bold", "extrabold", "black"),
    "title.background": ("style", "card", "shadow", "outline", "none"),
    "captions.background": ("style", "none", "box"),
    "title.highlight.words": ("style", "none", "numbers", "concrete", "longest", "last_word"),
    "title.rules.on_reject": ("replace", "drop", "keep"),
    "title.emoji.source": ("keywords", "none"),
    "title.placement": ("auto_free_space", "seam", "fixed"),
    "title.duration": ("whole_clip", "intro"),
    "cuts.finish_thought.when": ("unfinished", "always"),
    "cuts.ending.style": ("clean", "fade", "loop"),
    "framing.method": ("auto", "facecam_screen", "fallback"),
    "framing.zoom.mode": ("none", "fit_content"),
    "framing.content_priority[]": ("Video", "Image", "TextColumn", "Panel"),
    "framing.follow.mode": ("targets", "activity", "none"),
    "framing.cam.position": ("top",),
    "framing.multi_speaker.mode": ("none", "active_speaker", "split"),
    "watermark.position": ("top_left", "top_right", "bottom_left", "bottom_right"),
    "cta.at": ("start", "end"),
    "qa.checks.*": ("required", "advisory"),
    "language.captions": ("source",),
    "framing.layouts.podcast_split.mode": ("split", "active_speaker"),
    "framing.layouts.passthrough.fit": ("blur_pad", "black_pad", "crop"),
    "framing.layouts.gaming_facecam.cam_position": ("top", "bottom"),
    "render.engine": ("engine", "repo"),
    "moments.v2_speech_scope": ("around", "all"),
    "moments.v2_finders[]": ("chat_heat", "laughs", "screams", "cheers", "audio_transient", "impacts", "crashes", "speech", "replay_heat",
                              "visual_scenic", "whole_file", "beats", "action_windows", "viewer_clips"),
}
RANGES = {
    "output.width": (240, 4096), "output.height": (240, 4096),
    "cuts.min_len": (1, 600), "cuts.max_len": (3, 900), "cuts.edge_pad_s": (0, 2),
    "cuts.finish_thought.max_extend_s": (0, 60), "cuts.finish_thought.continue_gap_s": (0, 5), "cuts.finish_thought.stop_gap_s": (0.1, 10),
    "cuts.ending.max_extend_s": (0, 30), "cuts.ending.max_trim_s": (0, 15), "cuts.ending.tail_s": (0, 3), "cuts.ending.min_tail_s": (0, 1),
    "cuts.ending.guard_s": (0.02, 0.5), "cuts.ending.audio_fade_s": (0, 2), "cuts.ending.video_fade_s": (0, 3), "cuts.ending.reaction_max_s": (0, 6),
    "cuts.ending.sentence_gap_s": (0.1, 2), "cuts.ending.long_pause_s": (0.2, 5), "cuts.ending.topic_gap_s": (0.3, 10), "cuts.ending.loop_min_sim": (0.5, 1),
    "captions.words_per_page": (1, 12), "captions.red_cap": (0, 10), "captions.emoji.per_page_max": (0, 3),
    "title.max_lines": (1, 4), "title.emoji.max": (0, 3), "title.fixed_y": (0, 1920),
    "title.size": (0, 200), "captions.size": (0, 250), "title.stroke_px": (-1, 20), "captions.stroke_px": (-1, 30),
    "title.rules.max_chars": (10, 120), "title.rules.min_words": (1, 10), "title.rules.max_words": (2, 25),
    "title.rules.min_score": (-20, 50), "title.rules.support_min": (0, 1),
    "number_pop.hold_s": (0.3, 10), "quote_line.max_words": (1, 20), "watermark.opacity": (0, 1), "hashtags.max": (0, 30),
    "music.volume_db": (-60, 0),
    "framing.zoom.max": (1.0, 3.0), "framing.zoom.min": (1.0, 3.0), "framing.zoom.margin_px": (0, 200), "framing.zoom.min_fit": (0.5, 1.0),
    "captions.x_pct": (0, 100), "captions.y_pct": (0, 100), "captions.max_lines": (1, 3), "captions.max_words": (0, 12),
    "title.x_pct": (0, 100), "title.y_pct": (0, 100), "output.cam_max_share": (0.15, 0.7),
    "text.margin_pct": (0, 20), "text.avoid.probe_frames": (2, 24), "text.avoid.busy_max": (0.0, 0.6), "text.avoid.step_px": (2, 64),
    "render.static_motion.zoom": (1.005, 1.2), "render.static_motion.speed_px_s": (4, 80), "render.static_motion.min_static_s": (0.3, 5),
    "render.static_motion.diff_max": (0.05, 2), "render.edge_text.fps": (1, 10), "render.edge_text.max_trim_frac": (0.0, 0.4), "render.edge_text.max_move_frac": (0.0, 0.3),
    "render.static_motion.max_step_px": (1, 24), "render.static_motion.max_rounds": (1, 5), "render.static_motion.max_trim_s": (0, 10),
    "render.window_frame.min_scale": (0.5, 1.0), "render.window_frame.max_scale": (1.0, 3.0), "render.window_frame.margin_pct": (0, 0.2),
    "render.window_frame.min_margin_out_px": (0, 100), "render.window_frame.max_spread_px": (0, 200),
    "cuts.ending.snap.max_move_s": (0.1, 6), "cuts.ending.snap.quiet_db": (3, 40),
    "framing.header_max_px": (0, 600), "framing.header_pad_px": (0, 400),
    "framing.focus.page_wide_frac": (0.3, 1.0), "framing.focus.image_max_frac": (0.2, 1.0), "framing.focus.margin_frac": (0, 0.3),
    "framing.focus.header_px": (0, 400), "framing.focus.header_min_px": (0, 400), "framing.focus.header_max_px": (0, 400),
    "framing.focus.header_search_px": (0, 600), "framing.focus.iou_same": (0.05, 0.95), "framing.focus.min_seg_s": (0, 30),
    "framing.focus.motion_min_frac": (0, 1), "framing.focus.scroll_frac": (0, 1),
    "framing.margin_pct": (0, 0.2), "framing.min_margin_px": (0, 100),
    "framing.follow.pan_px_s": (50, 3000), "framing.follow.hold_px": (0, 300), "framing.cam.max_frac": (0.15, 0.7),
    "discovery.floor": (0, 10), "discovery.target_per_hour": (0, 200), "discovery.max_per_hour": (0, 500),
    "moments.max_moments": (1, 200), "moments.min_score": (0, 10), "moments.peak_gap_s": (5, 600), "moments.pad_before_s": (0, 120),
    "moments.pad_after_s": (0, 120), "moments.min_window_s": (5, 600), "moments.max_window_s": (10, 1200), "moments.merge_gap_s": (0, 120),
    "moments.max_fetch_share": (0.01, 1), "moments.support_bonus": (0, 2),
    "moments.signals.youtube_heatmap.top_share": (0.01, 1), "moments.signals.chat_velocity.lag_s": (0, 30),
    "moments.signals.comment_timestamps.max_comments": (0, 20000), "moments.signals.comment_timestamps.spread_s": (0, 60),
    "moments.signals.chapters.spread_s": (0, 60), "moments.signals.audio_energy.max_abr_kbps": (8, 320),
    "framing.layouts.full_frame.pan_px_s": (20, 3000), "framing.layouts.full_frame.hold_frac": (0, 0.5),
    "framing.layouts.podcast_split.switch_min_s": (0.5, 30), "framing.layouts.gaming_facecam.cam_frac": (0.15, 0.5),
    "framing.layouts.sports_follow.pan_px_s": (20, 3000), "framing.layouts.sports_follow.hold_frac": (0, 0.5),
    "render.threads": (0, 64), "render.fx.punch_in.scale": (1.0, 1.6), "render.fx.punch_in.ease_ms": (0, 1000),
    "render.fx.shake.amp_px": (0, 120), "render.fx.shake.freq_hz": (1, 60), "render.fx.shake.decay": (0, 30),
    "render.fx.flash_fx.dur_s": (0.02, 1), "render.fx.flash_fx.opacity": (0, 1), "render.fx.grade.contrast": (0.5, 2),
    "render.fx.grade.saturation": (0, 3), "render.fx.grade.gamma": (0.3, 3), "render.sfx.gain_db": (-40, 6),
}
WILD_RANGES = ((re.compile(r"moments\.signals\.[a-z_]+\.weight"), (0, 5)),)
OPEN = ("compliance", "discovery.extra_cues", "platform.safe_zones", "platform.length_targets", "qa.checks", "framing.layout_for",
        "text.clips", "text.positions")      # text.*: checked by bulk/textspec.py validate()
# keys the renderer cannot do yet: enabled -> listed in spec_unhonoured (never silently pretended)
NOT_IMPLEMENTED = OV.not_implemented()          # bulk/overlays.py (one list)


# every element the renderer can draw, by spec section (spec_apply removes the plan graphic when <section>.enabled=false)
GRAPHIC_SWITCHES = OV.graphic_switches()        # bulk/overlays.py kind=graphic, historical order


def effective_font(S, what):
    """Font family the title / captions will be drawn in: spec key unless 'style', else the registry style's font
    ('engine' = the engine caption font)."""
    sec = S.get(what) or {}; R = S.get("_registry") or {}
    st = ((R.get("title_styles") if what == "title" else R.get("caption_styles")) or {}).get(sec.get("style")) or {}
    f = sec.get("font")
    return f if f not in (None, "", "style") else st.get("font")


def effective_family(S, what):
    """Typeface family of the title / captions font (fonts.json typo_family; 'engine' for the engine font): the unit of
    the 'title and captions never share a font' rule (Montserrat Bold vs Montserrat ExtraBold = same family)."""
    f = effective_font(S, what)
    return FL.typo_family(f, (S.get("_registry") or {}).get("fonts")) if f else f


class SpecError(ValueError):
    pass


def _strip(d):
    """Drop comment keys (leading _) recursively."""
    if isinstance(d, dict): return {k: _strip(v) for k, v in d.items() if not str(k).startswith("_")}
    if isinstance(d, list): return [_strip(x) for x in d]
    return d


def merge(a, b):
    """Deep merge: b wins; dicts merge key by key, everything else (lists too) is replaced."""
    out = copy.deepcopy(a)
    for k, v in (b or {}).items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else copy.deepcopy(v)
    return out


def _load(p):
    try:
        with open(p, encoding="utf-8") as f: return json.load(f)
    except FileNotFoundError: return None
    except json.JSONDecodeError as ex: raise SpecError(f"{p}: not valid JSON ({ex})")


def default_spec(root=ROOT):
    d = _load(os.path.join(root, "_default", "campaign.json"))
    if d is None: raise SpecError(f"{root}/_default/campaign.json missing")
    return d


# ------------------------------------------------------------------ validation
def _kind(v):
    if isinstance(v, bool): return "bool"
    if isinstance(v, (int, float)): return "number"
    if isinstance(v, str): return "string"
    if isinstance(v, list): return "list"
    if isinstance(v, dict): return "object"
    return "null"


def _open(path): return any(path == o or path.startswith(o + ".") for o in OPEN)


def check_layer(layer, schema, where, path="", errors=None):
    """Unknown keys, wrong types, out-of-range numbers, bad choices of one (partial) layer -> list of error strings."""
    errors = [] if errors is None else errors
    for k, v in (layer or {}).items():
        if str(k).startswith("_"): continue
        p = f"{path}.{k}" if path else str(k)
        if k == "by_footage" and not path:
            if not isinstance(v, dict): errors.append(f"{where}: by_footage must be an object"); continue
            for ft, sec in v.items():
                if ft not in FOOTAGE_TYPES: errors.append(f"{where}: by_footage.{ft}: unknown footage type (known: {', '.join(FOOTAGE_TYPES)})"); continue
                if isinstance(sec, dict) and "by_footage" in sec: errors.append(f"{where}: by_footage.{ft} may not nest by_footage")
                check_layer({x: y for x, y in (sec or {}).items() if x != "by_footage"}, schema, f"{where} [by_footage.{ft}]", "", errors)
            continue
        if not isinstance(schema, dict) or k not in schema:
            if _open(path) and path:
                if path == "qa.checks" and v not in CHOICES["qa.checks.*"]:
                    errors.append(f"{where}: {p} = {v!r}: must be one of {CHOICES['qa.checks.*']}")
                continue
            near = difflib.get_close_matches(str(k), [x for x in (schema or {}) if not str(x).startswith("_")], 1) if isinstance(schema, dict) else []
            errors.append(f"{where}: unknown key '{p}'" + (f" (did you mean '{(path + '.') if path else ''}{near[0]}'?)" if near else ""))
            continue
        d = schema[k]; kd, kv = _kind(d), _kind(v)
        if kd != "null" and kv != kd and not (kd == "object" and kv == "null" and k == "box"):
            errors.append(f"{where}: {p} must be {kd} (default {json.dumps(d, ensure_ascii=False)[:40]}), got {kv} {json.dumps(v, ensure_ascii=False)[:40]}")
            continue
        if kv == "object": check_layer(v, d, where, p, errors); continue
        rg = RANGES.get(p) or next((r for rx, r in WILD_RANGES if rx.fullmatch(p)), None)
        if kv == "number" and rg:
            lo, hi = rg
            if not lo <= v <= hi: errors.append(f"{where}: {p} = {v} out of range [{lo}, {hi}]")
        if p in CHOICES and v not in CHOICES[p]: errors.append(f"{where}: {p} = {v!r}: must be one of {CHOICES[p]}")
        wc = (path + ".*") if path else None
        if wc in CHOICES and wc != "qa.checks.*" and v not in CHOICES[wc]: errors.append(f"{where}: {p} = {v!r}: must be one of {CHOICES[wc]}")
        if kv == "list":
            ch = CHOICES.get(p + "[]")
            for x in v:
                if ch and x not in ch: errors.append(f"{where}: {p} item {x!r}: must be one of {ch}")
                elif d and _kind(x) != _kind(d[0]): errors.append(f"{where}: {p} items must be {_kind(d[0])}, got {_kind(x)}")
    return errors


def check_resolved(S):
    """Cross-key rules on the merged spec -> list of error strings."""
    e = []
    c = S.get("cuts", {})
    if c.get("min_len", 0) >= c.get("max_len", 1e9): e.append(f"cuts.min_len {c.get('min_len')} must be < cuts.max_len {c.get('max_len')}")
    en = c.get("ending") or {}
    if en.get("enabled") and en.get("min_tail_s", 0) > en.get("tail_s", 0.5):
        e.append(f"cuts.ending.min_tail_s {en.get('min_tail_s')} must be <= cuts.ending.tail_s {en.get('tail_s')}")
    if en.get("enabled") and en.get("audio_fade_s", 0) > en.get("tail_s", 0.5) + 0.5:
        e.append(f"cuts.ending.audio_fade_s {en.get('audio_fade_s')} must be <= tail_s + 0.5 (a longer fade eats the last word)")
    z = S.get("framing", {}).get("zoom", {})
    if z.get("min", 1) > z.get("max", 2): e.append(f"framing.zoom.min {z.get('min')} must be <= framing.zoom.max {z.get('max')}")
    R = S.get("_registry", {})
    st = (R.get("caption_styles") or {})
    if st and S.get("captions", {}).get("style") not in st:
        e.append(f"captions.style '{S['captions'].get('style')}' is not a registered style (known: {', '.join(sorted(st))})")
    ts = (R.get("title_styles") or {})
    if ts and S.get("title", {}).get("style") not in ts:
        e.append(f"title.style '{S['title'].get('style')}' is not a registered title style (known: {', '.join(sorted(ts))})")
    pal = R.get("palette") or {}
    fonts = R.get("fonts")
    for what in ("title", "captions"):
        f = (S.get(what) or {}).get("font")
        if fonts and f not in (None, "", "style") and not FL.known(f, fonts):
            near = difflib.get_close_matches(str(f).lower(), FL.ids(fonts), 3)
            e.append(f"{what}.font {f!r} is not a font id in presets/_default/fonts.json" + (f" (did you mean {', '.join(near)}?)" if near else "")
                     + " - ids: python -m bulk.spec fonts")
    if fonts:
        for kind, reg in (("caption style", st), ("title style", ts)):
            for n, t in (reg or {}).items():
                if t.get("font") and not FL.known(t["font"], fonts): e.append(f"{kind} '{n}': font {t['font']!r} not in fonts.json")
    if ts:
        for n, t in ts.items():
            for k in ("font", "size", "case", "colours", "background"):
                if k not in t: e.append(f"title style '{n}': missing '{k}'")
            for ck, cv in (t.get("colours") or {}).items():
                if pal and cv not in pal: e.append(f"title style '{n}': colour {ck}={cv!r} not in the palette")
    for p in ("captions.highlight.word", "captions.highlight.key", "captions.colour.text", "captions.colour.stroke",
              "title.colour.text", "title.colour.box", "title.colour.stroke", "title.highlight.colour"):
        v = get(S, p)
        if pal and v not in pal and v != "style": e.append(f"{p} = {v!r}: must be 'style' or a palette colour ({', '.join(sorted(pal))})")
    T, Cp = S.get("title") or {}, S.get("captions") or {}
    if T.get("distinct_from_captions", True) and T.get("enabled", True) and Cp.get("enabled", True) and (S.get("overlays") or {}).get("enabled", True):
        tf, cf = effective_family(S, "title"), effective_family(S, "captions")
        if tf and cf and tf == cf:
            e.append(f"title and captions share the font family {tf!r} (title {effective_font(S, 'title')!r}, captions {effective_font(S, 'captions')!r}): "
                     f"set title.font / captions.font or another title.style / captions.style "
                     f"(owner rule 2026-12-23: title and captions never share a font/style; title.distinct_from_captions=false lifts it)")
    zones = S.get("platform", {}).get("safe_zones", {})
    for t in S.get("platform", {}).get("targets", []):
        if t not in zones: e.append(f"platform.targets '{t}' has no platform.safe_zones entry")
    for t, z_ in zones.items():
        if not (isinstance(z_, dict) and all(isinstance(z_.get(k), (int, float)) for k in ("top", "bottom", "left", "right"))):
            e.append(f"platform.safe_zones.{t} needs numeric top, bottom, left, right")
    for k, v in (S.get("qa", {}).get("checks") or {}).items():
        if k in LOCKED_REQUIRED and v != "required": e.append(f"qa.checks.{k} must stay 'required' (compliance / hard fault; cannot be advisory)")
    e += check_layouts(S) + check_moments(S)
    from . import textspec as TS
    e += TS.validate(S)
    return e


def check_layouts(S):
    """framing.layout_for (footage type -> layout) against bulk/layouts.py and framing.layouts switches."""
    e = []; fr = S.get("framing") or {}; lays = fr.get("layouts") or {}
    for ft, name in (fr.get("layout_for") or {}).items():
        if ft not in FOOTAGE_TYPES:
            e.append(f"framing.layout_for.{ft}: unknown footage type (known: {', '.join(FOOTAGE_TYPES)})"); continue
        if name not in LY.LAYOUTS:
            near = difflib.get_close_matches(str(name), list(LY.LAYOUTS), 1)
            e.append(f"framing.layout_for.{ft} = {name!r}: not a layout in bulk/layouts.py" + (f" (did you mean '{near[0]}'?)" if near else "")
                     + f" - known: {', '.join(LY.LAYOUTS)}"); continue
        if name != "fallback" and not (lays.get(name) or {}).get("enabled"):
            e.append(f"framing.layout_for.{ft} = {name!r} but framing.layouts.{name}.enabled is false (switch it on or map {ft} elsewhere)")
    return e


def check_moments(S):
    m = S.get("moments") or {}; e = []
    if not m: return e
    if m.get("min_window_s", 0) > m.get("max_window_s", 1e9):
        e.append(f"moments.min_window_s {m.get('min_window_s')} must be <= moments.max_window_s {m.get('max_window_s')}")
    sig = {k: v for k, v in (m.get("signals") or {}).items() if isinstance(v, dict)}
    if m.get("enabled") and not any(v.get("enabled") for v in sig.values()):
        e.append("moments.enabled is true but every moments.signals.<name>.enabled is false (no signal to score moments with)")
    return e


# ------------------------------------------------------------------ legacy presets -> spec
def from_legacy(style=None, discovery=None):
    """Old preset files -> partial spec. style = presets/<c>/<type>.json, discovery = presets/<c>/discovery.json."""
    out = {}
    if discovery:
        for k in ("min_len", "max_len"):
            if k in discovery: out.setdefault("cuts", {})[k] = discovery[k]
        dd = {k: discovery[k] for k in ("target_per_hour", "max_per_hour", "floor", "extra_cues") if k in discovery}
        if dd: out["discovery"] = dd
        if isinstance(discovery.get("compliance"), dict): out["compliance"] = copy.deepcopy(discovery["compliance"])
    if style:
        fr = style.get("framing") or {}; f = {}
        if "method" in fr: f["method"] = fr["method"]
        if "pan_px_s" in fr: f.setdefault("follow", {})["pan_px_s"] = fr["pan_px_s"]
        if "hold_px" in fr: f.setdefault("follow", {})["hold_px"] = fr["hold_px"]
        if "max_cam_frac" in fr: f.setdefault("cam", {})["max_frac"] = fr["max_cam_frac"]
        if f: out["framing"] = f
        cp = style.get("captions") or {}
        c = {k: cp[k] for k in ("style", "red_cap", "words_per_page") if k in cp}
        if c: out["captions"] = c
        cu = {k: v for k, v in (style.get("cuts") or {}).items() if k in ("min_len", "max_len", "edge_pad_s", "sentence_edges")}
        if cu: out["cuts"] = merge(out.get("cuts", {}), cu)
        for g in style.get("graphics_off") or []:
            if g in GRAPHIC_SWITCHES: out[g] = {"enabled": False}
            elif g in ("title_box", "headline"): out["title"] = {"enabled": False}
        if (style.get("hook") or {}).get("whole_clip") is False: out.setdefault("title", {})["duration"] = "intro"
    return out


# ------------------------------------------------------------------ overrides
def _split_top(s):
    out, cur, depth, q = [], "", 0, False
    for ch in s:
        if ch == '"': q = not q
        if not q and ch in "[{": depth += 1
        if not q and ch in "]}": depth -= 1
        if ch == "," and depth == 0 and not q: out.append(cur); cur = ""
        else: cur += ch
    if cur.strip(): out.append(cur)
    return [x.strip() for x in out if x.strip()]


def get(d, path, default=None):
    for p in path.split("."):
        if not isinstance(d, dict) or p not in d: return default
        d = d[p]
    return d


def _set(d, path, v):
    ps = path.split(".")
    for p in ps[:-1]: d = d.setdefault(p, {})
    d[ps[-1]] = v


def coerce(raw, like, path):
    """Text value -> the type of the default at that path."""
    k = _kind(like); s = raw.strip()
    try:
        if k == "bool":
            if s.lower() in ("true", "1", "yes", "on"): return True
            if s.lower() in ("false", "0", "no", "off"): return False
            raise ValueError
        if k == "number":
            v = float(s); return int(v) if isinstance(like, int) and v.is_integer() else v
        if k == "list":
            if s.startswith("["): return json.loads(s)
            return [coerce(x, like[0], path) if like else x for x in s.split("|") if x != ""]
        if k == "object": return json.loads(s)
        return s
    except (ValueError, json.JSONDecodeError):
        raise SpecError(f"override {path}={raw!r}: cannot read as {k}")


def parse_overrides(text, schema):
    """'a.b=1,c=x' or JSON (nested or {"a.b": v}) -> nested partial spec."""
    text = (text or "").strip()
    if not text: return {}
    out = {}
    if text.startswith("{"):
        try: j = json.loads(text)
        except json.JSONDecodeError as ex: raise SpecError(f"overrides: not valid JSON ({ex})")
        for k, v in j.items():
            if "." in k: _set(out, k, v)
            else: out[k] = merge(out.get(k, {}), v) if isinstance(v, dict) else v
        return out
    for item in _split_top(text):
        if "=" not in item: raise SpecError(f"override '{item}': expected key=value")
        k, v = item.split("=", 1); k = k.strip()
        if k.startswith("by_footage"): raise SpecError(f"override '{k}': by_footage sections are set in campaign.json, not per run")
        like = get(schema, k, KeyError)
        if like is KeyError:
            parent = k.rsplit(".", 1)[0] if "." in k else ""
            if parent and _open(parent): like = ""      # open map: new key, read as text unless JSON
            else:
                flat = [p for p, _ in flat_keys(schema)]
                near = difflib.get_close_matches(k, flat, 1)
                raise SpecError(f"override '{k}': unknown key" + (f" (did you mean '{near[0]}'?)" if near else ""))
        _set(out, k, coerce(v, like, k) if not (like == "" and v.strip()[:1] in "[{") else json.loads(v))
    return out


def flat_keys(d, path=""):
    out = []
    for k, v in d.items():
        if str(k).startswith("_") or k == "by_footage": continue
        p = f"{path}.{k}" if path else k
        if isinstance(v, dict) and v and not _open(p): out += flat_keys(v, p)
        else: out.append((p, v))
    return out


# ------------------------------------------------------------------ registry
def registry(campaign, root=ROOT):
    R = {}
    cs = merge(_load(os.path.join(root, "_default", "caption_styles.json")) or {}, _load(os.path.join(root, campaign, "caption_styles.json")) or {}) if campaign != "_default" \
        else (_load(os.path.join(root, "_default", "caption_styles.json")) or {})
    R["caption_styles"] = _strip(cs.get("styles") or {}); R["palette"] = cs.get("palette") or {}
    ts = cs.get("title_styles") or {}                     # legacy place of title styles (before 2026-12-23); text_styles.json wins
    for c in ("_default",) + ((campaign,) if campaign != "_default" else ()):
        ts = merge(ts, (_load(os.path.join(root, c, "text_styles.json")) or {}).get("title_styles") or {})
    R["title_styles"] = _strip(ts)
    em = (_load(os.path.join(root, "_default", "emoji_map.json")) or {}).get("keywords", {})
    if campaign != "_default": em = dict(em, **((_load(os.path.join(root, campaign, "emoji_map.json")) or {}).get("keywords", {})))
    R["emoji_map"] = em
    R["fonts"] = [{k: f[k] for k in ("id", "family", "typo_family", "aliases", "file", "licence", "ass_family", "weight", "repo_file") if k in f}
                  for f in (_load(os.path.join(root, "_default", "fonts.json")) or {}).get("fonts", [])]
    try:
        from . import titles as TT
        R["titles"] = TT.lexicon(campaign, root)
    except Exception as ex: raise SpecError(f"titles lexicon: {ex}")
    for n, s in R["caption_styles"].items():
        for k in ("font", "size", "case", "max_words", "highlight", "colours", "animation"):
            if k not in s: raise SpecError(f"caption style '{n}': missing '{k}'")
        if s["case"] not in ("upper", "lower", "sentence", "asis"): raise SpecError(f"caption style '{n}': case {s['case']!r}")
        if s["highlight"] not in ("word", "fill", "box", "wordbox", "none"): raise SpecError(f"caption style '{n}': highlight {s['highlight']!r}")
        if s["animation"] not in ("none", "pop", "bounce", "fade", "karaoke"): raise SpecError(f"caption style '{n}': animation {s['animation']!r}")
        for ck, cv in s["colours"].items():
            if cv not in R["palette"]: raise SpecError(f"caption style '{n}': colour {ck}={cv!r} not in the palette")
    return R


# ------------------------------------------------------------------ resolve
def _name_ok(x): return bool(re.fullmatch(r"[A-Za-z0-9_-]+", x or ""))


def resolve(campaign, footage_type=None, overrides="", root=ROOT):
    if not _name_ok(campaign): raise SpecError(f"bad campaign name {campaign!r}")
    if footage_type not in (None, "", "_", "any") and footage_type not in FOOTAGE_TYPES:
        raise SpecError(f"unknown footage type {footage_type!r} (known: {', '.join(FOOTAGE_TYPES)})")
    ft = footage_type if footage_type in FOOTAGE_TYPES else None
    base = default_spec(root); schema = _strip(base); errs, layers = [], [{"layer": "default", "file": "presets/_default/campaign.json"}]
    errs += check_layer(base, schema, "presets/_default/campaign.json")
    S = _strip({k: v for k, v in base.items() if k != "by_footage"})
    camp = _load(os.path.join(root, campaign, "campaign.json")) if campaign != "_default" else None
    ov = parse_overrides(overrides, schema) if overrides else {}
    ctype = ov.get("type") if "type" in ov else (camp or {}).get("type", "")
    tlay = None
    if ctype:
        if not _name_ok(ctype) or ctype not in campaign_types(root):
            near = difflib.get_close_matches(str(ctype), campaign_types(root), 1)
            errs.append(f"type {ctype!r}: no presets/{TYPES_DIR}/{ctype}/campaign.json" + (f" (did you mean '{near[0]}'?)" if near else "")
                        + f" - known: {', '.join(campaign_types(root))}")
        else:
            tlay = _load(os.path.join(root, TYPES_DIR, ctype, "campaign.json")) or {}
            errs += check_layer(tlay, schema, f"presets/{TYPES_DIR}/{ctype}/campaign.json")
            S = merge(S, _strip({k: v for k, v in tlay.items() if k not in ("by_footage", "version", "campaign", "type")}))
            layers.append({"layer": "type", "file": f"presets/{TYPES_DIR}/{ctype}/campaign.json"})
    if campaign != "_default":
        disc = _load(os.path.join(root, campaign, "discovery.json"))
        sty = _load(os.path.join(root, campaign, f"{ft}.json")) if ft else None
        leg = from_legacy(sty, disc)
        if leg:
            errs += check_layer(leg, schema, f"legacy presets/{campaign} (discovery.json{', ' + ft + '.json' if sty else ''})")
            S = merge(S, leg); layers.append({"layer": "legacy", "file": f"presets/{campaign}/discovery.json" + (f" + {ft}.json" if sty else "")})
    if camp is not None:
        errs += check_layer(camp, schema, f"presets/{campaign}/campaign.json")
        S = merge(S, _strip({k: v for k, v in camp.items() if k not in ("by_footage", "version", "campaign")}))
        if "type" in ov: S["type"] = ctype
        layers.append({"layer": "campaign", "file": f"presets/{campaign}/campaign.json"})
    S["type"] = ctype or ""
    if ft:
        for src, lay in (("_default", base), (f"{TYPES_DIR}/{ctype}", tlay), (campaign, camp)):
            sec = ((lay or {}).get("by_footage") or {}).get(ft)
            if sec and not (src == "_default" and campaign == "_default" and lay is camp):
                S = merge(S, _strip(sec)); layers.append({"layer": f"by_footage.{ft}", "file": f"presets/{src}/campaign.json"})
    if ov:
        errs += check_layer(ov, schema, "overrides")
        S = merge(S, ov); layers.append({"layer": "overrides", "text": overrides})
    S["campaign"] = campaign
    try: S["_registry"] = registry(campaign, root)
    except SpecError as ex: errs.append(str(ex))
    errs += check_resolved(S)
    if errs: raise SpecError("campaign spec invalid:\n  - " + "\n  - ".join(errs))
    body = json.dumps(S, sort_keys=True, ensure_ascii=False).encode()
    S["_meta"] = {"campaign": campaign, "footage_type": ft or "any", "layers": layers, "overrides": overrides or "",
                  "sha256": hashlib.sha256(body).hexdigest()}
    return S


def campaign_types(root=ROOT):
    """Campaign type presets: presets/_types/<type>/campaign.json."""
    d = os.path.join(root, TYPES_DIR)
    return sorted(x for x in (os.listdir(d) if os.path.isdir(d) else []) if os.path.exists(os.path.join(d, x, "campaign.json")))


def sha(S): return (S.get("_meta") or {}).get("sha256") or hashlib.sha256(json.dumps({k: v for k, v in S.items() if k != "_meta"}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def not_implemented_enabled(S):
    """Reserved keys switched on in this spec -> ['watermark.enabled: watermark not built', ...]."""
    out = [f"{k}: {why}" for k, why in NOT_IMPLEMENTED.items() if get(S, k) is True]
    if get(S, "output.aspect") not in (None, "9:16") and (get(S, "render.engine") or "engine") != "repo":
        out.append(f"output.aspect {get(S, 'output.aspect')}: the engine renders 9:16 only (render.engine=repo draws 16:9 / 1:1 / 4:5)")
    if (get(S, "language.translate_to") or ""): out.append("language.translate_to: translation not built")
    if (get(S, "compliance.banned_words_spoken") or []): out.append("compliance.banned_words_spoken: not enforced at render (discovery banned_patterns are)")
    if (get(S, "compliance.required_text") or []): out.append("compliance.required_text: not drawn yet")
    if get(S, "framing.multi_speaker.mode") not in (None, "none"): out.append("framing.multi_speaker: not built")
    if (get(S, "output.width"), get(S, "output.height")) not in ((1080, 1920), (None, None)): out.append("output.width/height: the engine renders 1080x1920")
    if get(S, "cuts.edge_pad_s") not in (None, 0.25) or get(S, "cuts.sentence_edges") is False:
        out.append("cuts.edge_pad_s / sentence_edges: the engine planner snaps edges itself (value not read)")
    eng = get(S, "render.engine") or "engine"
    if get(S, "render.fx.enabled") is True:
        out += [f"render.fx.{k}: renderer op built, no trigger planner yet (nothing placed)" for k in ("punch_in", "shake", "flash_fx")
                if get(S, f"render.fx.{k}.enabled") is True]
    if get(S, "render.sfx.enabled") is True: out.append("render.sfx: cue mixing built, no sound library in the repo yet (nothing placed)")
    if eng != "repo" and (get(S, "render.fx.enabled") is True or get(S, "render.sfx.enabled") is True):
        out.append("render.fx / render.sfx: only the repo renderer draws them (render.engine=repo)")
    for ft, name in sorted((get(S, "framing.layout_for") or {}).items()):
        if name in LY.LAYOUTS and not LY.rendered(name, eng) and name != "fallback":
            out.append(f"framing.layout_for.{ft}={name}: layout geometry is computed (framing.json) but render_bridge does not render it yet "
                       f"(engine framing used, clip REVIEW framing_fallback)")
    return out


def main(a):
    if a[:1] == ["resolve"] and len(a) >= 3:
        ov = a[a.index("--overrides") + 1] if "--overrides" in a else ""
        if "--overrides-env" in a: ov = os.environ.get(a[a.index("--overrides-env") + 1], "")
        try: S = resolve(a[1], a[2], ov)
        except SpecError as ex: print(str(ex), file=sys.stderr); return 2
        txt = json.dumps(S, indent=1, ensure_ascii=False)
        if "--out" in a:
            p = a[a.index("--out") + 1]; os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True); open(p, "w", encoding="utf-8").write(txt)
            print(f"spec sha256 {S['_meta']['sha256']} campaign={a[1]} footage={S['_meta']['footage_type']} layers=" +
                  ",".join(l["layer"] for l in S["_meta"]["layers"]) + (f" unhonoured_reserved={not_implemented_enabled(S)}" if not_implemented_enabled(S) else ""))
        else: print(txt)
        return 0
    if a[:1] == ["validate"] and len(a) >= 2:
        bad = 0
        for ft in (None,) + FOOTAGE_TYPES:
            try: resolve(a[1], ft)
            except SpecError as ex: print(f"[{ft or 'any'}] {ex}"); bad += 1
        print("OK" if not bad else f"{bad} invalid"); return 1 if bad else 0
    if a[:1] == ["types"]:
        for t in campaign_types():
            d = _load(os.path.join(ROOT, TYPES_DIR, t, "campaign.json")) or {}
            print(f"{t:22s} {str(d.get('_doc', ''))[:110]}")
        return 0
    if a[:1] == ["validate-types"]:
        bad = 0
        for t in campaign_types():
            for ft in (None,) + FOOTAGE_TYPES:
                try: resolve("_default", ft, f"type={t}")
                except SpecError as ex: print(f"[{t}/{ft or 'any'}] {ex}"); bad += 1
        print("OK" if not bad else f"{bad} invalid"); return 1 if bad else 0
    if a[:1] == ["styles"]:
        R = registry(a[1] if len(a) > 1 else "_default")
        print("title styles:   " + " ".join(sorted(R["title_styles"]))); print("caption styles: " + " ".join(sorted(R["caption_styles"]))); return 0
    if a[:1] == ["fonts"]:
        for f in FL.load(): print(f"{f['id']:30s} {f.get('category', ''):12s} {f['family']:30s} {f['licence']}")
        return 0
    if a[:1] == ["keys"]:
        for p, v in flat_keys(_strip(default_spec())): print(f"{p}\t{_kind(v)}\t{json.dumps(v, ensure_ascii=False)}")
        return 0
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
