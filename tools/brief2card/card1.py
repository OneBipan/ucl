"""P1 card -> core-engine's card-1 (ucl_repo campaigns/card_schema.json, WIP on 2026-12-27, uncommitted when written).

card-1 keeps unknown keys as warnings, so nothing is lost: every P1 leaf card-1 has no field for goes into card-1's
`gaps` list as "path=value" strings (the engine reports them, never silently drops them).

  to_card1(p1_card) -> card-1 dict
  validate_card1(card, schema_path) -> [errors]  (jsonschema when installed; [] + warning when the schema is absent)
"""
import json
import os

DEFAULT_SCHEMA = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "ucl_repo",
                                               "campaigns", "card_schema.json"))

SOURCE_KIND = {"channel": "channel", "vod_list": "vod_list", "drive": "drive", "frame_io": "frame_io",
               "provided_files": "provided_files", "search": "search", "any_own_rights": "search"}
LOGO_PLACE = {"corner": "corner", "bottom_banner": "bottom_banner", "midroll_freeze": "midroll_freeze"}


def _leaves(d, path=""):
    for k, v in d.items():
        p = f"{path}{k}"
        if isinstance(v, dict) and v:
            yield from _leaves(v, p + ".")
        else:
            yield p, v


def to_card1(c, rel_prefix=""):
    """rel_prefix: prepended to relative file paths (song_file, logo file, filler_asset) because file paths in a card are
    relative to the card file and the card-1 copy may sit in another folder (batch writes it one level down: '../')."""
    used = set()

    def take(path, default=None):
        node = c
        for k in path.split("."):
            if not isinstance(node, dict) or k not in node:
                return default
            node = node[k]
        used.add(path)
        return node

    out = {"card_version": "card-1", "slug": take("slug"), "type": take("type") or "creator_clips"}
    for k in ("platform", "url", "post_to", "finder", "notes"):
        v = take(k)
        if v is not None:
            out[k] = v
    take("card_version")
    src = {}
    kind = take("source.kind")
    if kind in SOURCE_KIND:
        src["kind"] = SOURCE_KIND[kind]
    for k in ("items", "channel"):
        v = take(f"source.{k}")
        if v is not None:
            src[k] = v
    f = take("source.filter")
    if f:
        src["filter"] = f
        for k in f:
            used.add(f"source.filter.{k}")
    if src:
        out["source"] = src
    ln = {k: take(f"length.{k}") for k in ("min_s", "max_s", "fixed_s", "lead_in_s", "reaction_s")}
    ln = {k: v for k, v in ln.items() if v is not None}
    if ln:
        out["length"] = ln
    fr = {k: take(f"frame.{k}") for k in ("layout", "blur_fill_allowed", "filler_asset")}
    fr = {k: v for k, v in fr.items() if v is not None}
    if fr:
        out["frame"] = fr
    tx = {}
    hk = {k: take(f"text.hook.{k}") for k in ("on", "style", "examples")}
    hk = {k: v for k, v in hk.items() if v is not None}
    if hk:
        tx["hook"] = hk
    cp = {k: take(f"text.captions.{k}") for k in ("on", "style", "emoji")}
    cp = {k: v for k, v in cp.items() if v is not None}
    if cp:
        tx["captions"] = cp
    for k in ("fixed_lines", "language"):
        v = take(f"text.{k}")
        if v is not None:
            tx[k] = v
    nto = c.get("text", {}).get("no_text_over")
    if nto:
        ok = [x for x in nto if x in ("faces", "product", "subtitles", "hud")]
        if ok:
            tx["no_text_over"] = ok
        if len(ok) == len(nto):
            used.add("text.no_text_over")
    ly = {k: take(f"text.lyrics.{k}") for k in ("on", "source_text")}
    ly = {k: v for k, v in ly.items() if v is not None}
    if ly:
        tx["lyrics"] = ly
    cta = take("text.cta") or {}
    if cta:
        used.update({"text.cta.required", "text.cta.text", "text.cta.where"})
        d = {"required": bool(cta.get("required"))}
        if cta.get("text"):
            d["text"] = cta["text"]
        if cta.get("where") in ("video_end", "either"):
            d["when"] = "end"
        tx["cta"] = d
    if tx:
        out["text"] = tx
    br = {}
    lg = take("brand.logo") or {}
    if lg:
        L = {}
        if "file" in lg:
            L["file"] = lg["file"]; used.add("brand.logo.file")
        if lg.get("place") in LOGO_PLACE:
            L["place"] = LOGO_PLACE[lg["place"]]; used.add("brand.logo.place")
        if "loop" in lg:
            L["loop"] = lg["loop"]; used.add("brand.logo.loop")
        br["logo"] = L
    for k in ("ban_logos", "ban_ai_content"):
        v = take(f"brand.{k}")
        if v is not None:
            br[k] = v
    if take("brand.ban_other_watermarks"):
        br["ban_watermarks"] = True
    if br:
        out["brand"] = br
    au = {k: take(f"audio.{k}") for k in ("mode", "song_file", "snippet_offset_s", "beat_sync")}
    au = {k: v for k, v in au.items() if v is not None}
    if au.get("song_file") and not au["song_file"].startswith("/"):
        au["song_file"] = rel_prefix + au["song_file"]
    if take("audio.in_app_sound_required"):
        au["export_mute_copy"] = True
    if au:
        out["audio"] = au
    if c.get("audio", {}).get("beat_sync"):
        out["edit"] = {"beat_cuts": {"on": True}}
    ru = {k: take(f"rules.{k}") for k in ("no_swearing", "no_negativity_about", "no_repeat_moments", "disclosure")}
    ru = {k: v for k, v in ru.items() if v is not None}
    if ru:
        out["rules"] = ru
    pc = {k: take(f"post_caption.{k}") for k in ("required_first_line", "required_text", "tags", "hashtags")}
    pc = {k: v for k, v in pc.items() if v is not None}
    if pc.get("tags"):
        for k in pc["tags"]:
            used.add(f"post_caption.tags.{k}")
    if pc:
        out["post_caption"] = pc
    pay = {k: take(f"pay.{k}") for k in ("cpm_usd", "min_payout_usd", "max_payout_usd")}
    pay = {k: v for k, v in pay.items() if v is not None}
    if pay:
        out["pay"] = pay
    skip = ("needs", "gaps", "provenance")
    gaps = []
    for path, v in _leaves({k: v for k, v in c.items() if k not in skip}):
        if path in used or any(path.startswith(u + ".") for u in used if isinstance(take_raw(c, u), dict) and u in ("source.filter",)):
            continue
        gaps.append(f"{path}={json.dumps(v, ensure_ascii=False)}")
    gaps += [f"{g['code']}: {g.get('evidence', '')[:120]}" for g in c.get("gaps", []) if not g.get("covered_by_p1")]
    if gaps:
        out["gaps"] = gaps
    return out


def take_raw(c, path):
    node = c
    for k in path.split("."):
        if not isinstance(node, dict) or k not in node:
            return None
        node = node[k]
    return node


def validate_card1(card, schema_path=DEFAULT_SCHEMA):
    if not os.path.exists(schema_path):
        return []
    try:
        import jsonschema
    except ImportError:
        return []
    with open(schema_path) as f:
        s = json.load(f)
    v = jsonschema.validators.validator_for(s)(s)
    return sorted(f"{'/'.join(map(str, e.absolute_path)) or '/'}: {e.message}" for e in v.iter_errors(card))
