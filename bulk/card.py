"""Campaign cards (card-1): one campaign = one card file, no code. Schema: campaigns/card_schema.json, docs/CARD_SCHEMA.md.

  load(path)              card file -> dict. Accepts .json, or .md holding one ```json block (the card writer's format).
  validate(card)          -> (errors, warnings). Errors block the card (wrong types / enums / missing slug or type, a
                          layout that needs an asset the card does not give, song modes without a song file); unknown
                          keys and engine gaps are warnings.
  resolve(card)           presets/_default/card_defaults.json <- its by_type.<type> <- the card -> a full card (every
                          field present), with `_gaps` (what the card asks that the engine cannot do yet).
  to_spec(card)           a resolved card -> a campaign spec layer for bulk/spec.py (output, platform, cuts, captions,
                          title, audio, compliance), merged on the generic spec, so the existing spec / EDL code reads it.
CLI:
  python -m bulk.card validate <card>...                 exit 1 when any card has errors
  python -m bulk.card resolve <card>                     resolved card json
  python -m bulk.card spec <card>                        spec layer json
  python -m bulk.card render <card> --source ID=PATH ... --moments moments.json --out DIR [--max N] [--only K]
  python -m bulk.card queue-plan <card>... [--moments-dir DIR] [--max-jobs 20]  -> matrix json (one job per clip)
  python -m bulk.card post-caption <card> [--hook TEXT]
  python -m bulk.card assets <card> [--require-sha] [--dest D]   fetch the card's asset_urls (Drive / Dropbox / direct URL; sha256
                                                         checked; bulk/assets.py)
  python -m bulk.card asset-pin <card> [--dest D]        fetch once and write each file's sha256 into the card's asset_urls
"""
import copy, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SCHEMA_PATH = os.path.join(REPO, "campaigns", "card_schema.json")
DEFAULTS_PATH = os.path.join(REPO, "presets", "_default", "card_defaults.json")
CARDS_DIR = os.path.join(REPO, "campaigns", "cards")

# what the engine draws today (bulk/render/layouts.py CARD_LAYOUTS); anything else in a card is a gap, never silent
LAYOUTS_BUILT = ("facecam_screen", "center_crop", "subject_track", "blur_fill", "bars", "two_speaker", "filler_split", "square_box", "as_is", "auto")
AUDIO_BUILT = ("original", "song_replace", "music_bed", "mute_for_in_app_sound")


class CardError(Exception):
    pass


def _strip(d):
    if isinstance(d, dict): return {k: _strip(v) for k, v in d.items() if not str(k).startswith("_")}
    if isinstance(d, list): return [_strip(x) for x in d]
    return d


def merge(a, b):
    """b over a (dicts merge deep, everything else replaces)."""
    out = copy.deepcopy(a)
    for k, v in (b or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict): out[k] = merge(out[k], v)
        else: out[k] = copy.deepcopy(v)
    return out


def load(path):
    with open(path, encoding="utf-8") as f: txt = f.read()
    if path.endswith(".json"): card = json.loads(txt)
    else:
        m = re.search(r"```(?:json)?\s*\n(\{.*?\})\s*\n```", txt, re.S)
        if not m: raise CardError(f"{path}: no ```json card block found")
        card = json.loads(re.sub(r"(?m)^\s*//.*$", "", m.group(1)))
    if not isinstance(card, dict): raise CardError(f"{path}: card is not an object")
    card.setdefault("_path", os.path.abspath(path))
    return card


def load_schema():
    with open(SCHEMA_PATH, encoding="utf-8") as f: return json.load(f)


def load_defaults():
    with open(DEFAULTS_PATH, encoding="utf-8") as f: return json.load(f)


_T = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _type_ok(v, t):
    for x in (t if isinstance(t, list) else [t]):
        if x == "number" and isinstance(v, (int, float)) and not isinstance(v, bool): return True
        if x == "integer" and isinstance(v, int) and not isinstance(v, bool): return True
        if x in _T and isinstance(v, _T[x]) and not (x != "boolean" and isinstance(v, bool)): return True
    return False


def check(v, s, path="$", errs=None, warns=None):
    """Stdlib subset of JSON Schema draft-07 (type, required, properties, items, enum, minimum, maximum, pattern) plus
    unknown-key warnings (a card may carry keys a newer engine reads)."""
    errs = [] if errs is None else errs; warns = [] if warns is None else warns
    if "type" in s and not _type_ok(v, s["type"]): errs.append(f"{path}: type {type(v).__name__}, want {s['type']}"); return errs, warns
    if "enum" in s and v not in s["enum"]: errs.append(f"{path}: {v!r} not one of {s['enum']}")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if "minimum" in s and v < s["minimum"]: errs.append(f"{path}: {v} < {s['minimum']}")
        if "maximum" in s and v > s["maximum"]: errs.append(f"{path}: {v} > {s['maximum']}")
    if isinstance(v, str) and "pattern" in s and not re.match(s["pattern"], v): errs.append(f"{path}: {v!r} does not match {s['pattern']}")
    if isinstance(v, dict):
        for k in s.get("required", []):
            if k not in v: errs.append(f"{path}: missing {k}")
        props = s.get("properties")
        for k, x in v.items():
            if str(k).startswith("_"): continue
            if props is not None and k in props: check(x, props[k], f"{path}.{k}", errs, warns)
            elif props is not None and props: warns.append(f"{path}.{k}: unknown key (kept, not read by this engine)")
    if isinstance(v, list) and "items" in s:
        for i, x in enumerate(v): check(x, s["items"], f"{path}[{i}]", errs, warns)
    return errs, warns


def _g(d, *ks, default=None):
    for k in ks:
        if not isinstance(d, dict): return default
        d = d.get(k)
    return default if d is None else d


def _file_ok(p, card):
    if not p: return False
    if os.path.isabs(p): return os.path.exists(p)
    base = os.path.dirname(card.get("_path") or "")
    return any(os.path.exists(os.path.join(b, p)) for b in (base, REPO, os.getcwd()))


def resolve_path(p, card):
    """A file named in a card: absolute, else next to the card, else the repo root, else cwd."""
    if not p or os.path.isabs(p): return p
    base = os.path.dirname(card.get("_path") or "")
    for b in (base, REPO, os.getcwd()):
        q = os.path.join(b, p)
        if os.path.exists(q): return os.path.abspath(q)
    return p


def gaps(card):
    """What a resolved card asks that this engine does not do (warnings; the card still renders without it)."""
    out = []
    lay = _g(card, "frame", "layout")
    if lay == "speaker_switch": out.append("frame.layout speaker_switch: no active-speaker model yet; two_speaker stack drawn instead")
    if _g(card, "brand", "ban_ai_content"): out.append("brand.ban_ai_content: nothing AI-generated is added by the engine; source footage is not AI-checked")
    if _g(card, "rules", "no_swearing"): out.append("rules.no_swearing: no bleep / swear filter on the card path yet (flagged in notes only)")
    if _g(card, "rules", "no_negativity_about"): out.append("rules.no_negativity_about: judged by the agent at moment pick, not by the engine")
    if _g(card, "text", "lyrics", "on") and not (_g(card, "text", "lyrics", "lines") or _g(card, "text", "lyrics", "source_text")):
        out.append("text.lyrics: on but no official lyric text / timings in the card; lyrics not drawn")
    if _g(card, "text", "language") not in (None, "en"): out.append(f"text.language {_g(card, 'text', 'language')}: captions use ASR in the source language; no translation")
    for s in card.get("gaps") or []: out.append(f"card: {s}")
    return out


def validate(card):
    """-> (errors, warnings)."""
    c = _strip(card)
    errs, warns = check(c, load_schema())
    if errs: return errs, warns
    r = resolve(card, _check=False)
    L = r["length"]
    if L.get("fixed_s") is None and float(L["min_s"]) > float(L["max_s"]): errs.append(f"length: min_s {L['min_s']} > max_s {L['max_s']}")
    lay = r["frame"]["layout"]
    if lay == "filler_split" and not _file_ok(r["frame"].get("filler_asset"), card):
        errs.append("frame.layout filler_split needs frame.filler_asset (a supplied clip); the engine never picks filler footage itself")
    am = r["audio"]["mode"]
    songs = r["audio"].get("song_files") or [r["audio"].get("song_file")]
    if am in ("song_replace", "music_bed"):
        miss = [x for x in songs if not _file_ok(x, card)]
        if miss:
            urls = r.get("asset_urls") or {}
            if all(m and m in urls for m in miss): warns.append(f"audio song file(s) {miss} not here yet; the queue downloads them from asset_urls")
            else: errs.append(f"audio.mode {am} needs audio.song_file / song_files that exist (missing: {miss})")
    from . import assets as AS
    for rel, v in (r.get("asset_urls") or {}).items():
        try:
            AS.safe_rel(rel); url, sha = AS.entry(v); AS.direct_url(url)
            if not sha: warns.append(f"asset_urls {rel}: no sha256 pinned (the queue refuses unpinned assets; run python -m bulk.card asset-pin <card>)")
        except AS.AssetError as ex: errs.append(f"asset_urls {rel}: {ex}")
    lg = _g(r, "brand", "logo") or {}
    if lg and lg.get("file") and not _file_ok(lg["file"], card): errs.append(f"brand.logo.file {lg['file']} not found")
    for f in _g(r, "brand", "ban_logo_files", default=[]) or []:
        if not _file_ok(f, card):
            if f in (r.get("asset_urls") or {}): warns.append(f"brand.ban_logo_files {f} not here yet; the queue downloads it from asset_urls")
            else: errs.append(f"brand.ban_logo_files {f} not found (and not in asset_urls): the visual logo check needs the picture")
    if lg and lg.get("place") == "midroll_freeze" and lg.get("freeze_at_s") is None: warns.append("brand.logo midroll_freeze without freeze_at_s: freeze placed at 40 % of the clip")
    cta = r["text"].get("cta") or {}
    if cta.get("required") and not cta.get("text"): errs.append("text.cta.required but no text.cta.text: the clip cannot carry the CTA (ask for the exact text)")
    if lg and lg.get("place") and not lg.get("file"): warns.append("brand.logo has no file: no logo is drawn until the brand's file is given")
    for k, it in enumerate(r["text"].get("fixed_lines") or []):
        if not str(it.get("text") or "").strip(): errs.append(f"text.fixed_lines[{k}] has no text")
    hk = r["text"]["hook"]
    if hk.get("required") and not hk.get("on"): errs.append("text.hook.required but text.hook.on is false")
    if hk.get("required") and not (hk.get("text") or hk.get("examples")): warns.append("text.hook.required: no text / examples in the card; every clip needs its hook from the agent (moment.hook)")
    dis = _g(r, "rules", "disclosure")
    req = (_g(r, "post_caption", "required_text") or "") + " " + (_g(r, "post_caption", "required_first_line") or "")
    if dis == "forbid_#ad" and re.search(r"(?i)#ad\b", req): errs.append("rules.disclosure forbid_#ad but post_caption required text contains #ad")
    warns += [f"gap: {g}" for g in gaps(r)]
    return errs, warns


def resolve(card, _check=True):
    """defaults <- by_type <- card (keys starting with _ kept as metadata)."""
    D = _strip(load_defaults()); bt = D.pop("by_type", {})
    t = card.get("type")
    out = merge(D, bt.get(t) or {})
    out = merge(out, {k: v for k, v in card.items()})
    if out["frame"].get("layout") == "auto": out["frame"]["layout"] = (bt.get(t) or {}).get("frame", {}).get("layout") or "blur_fill"
    out["_gaps"] = gaps(out)
    return out


def length_window(card):
    """-> (lo, hi) seconds a finished clip must fall in (QA hard fail outside). fixed_s allows +-0.5 s."""
    L = card.get("length") or {}
    if L.get("fixed_s"): f = float(L["fixed_s"]); return f - 0.5, f + 0.5
    return float(L.get("min_s", 10)), float(L.get("max_s", 70))


def to_spec(card):
    """Resolved card -> campaign spec layer (bulk/spec.py names) merged on the generic spec (presets/_default/campaign.json)."""
    from . import spec as SP
    r = card if "_gaps" in card else resolve(card)
    lo, hi = length_window(r)
    plat = {"tiktok": "tiktok", "instagram": "reels", "youtube": "shorts"}
    cap = r["text"]["captions"]; hook = r["text"]["hook"]
    layer = {
        "campaign": r["slug"], "kind": "card", "type": r.get("type", ""),
        "output": {"aspect": "9:16", "width": 1080, "height": 1920},
        "platform": {"targets": [plat[p] for p in r.get("post_to") or [] if p in plat] or ["tiktok", "reels", "shorts"]},
        "cuts": {"min_len": lo, "max_len": hi},
        "captions": {"enabled": bool(cap.get("on")), "style": cap.get("style"), "emoji": {"enabled": bool(cap.get("emoji"))},
                     "words_per_page": int(cap.get("words_per_page") or 3)},
        "title": {"enabled": bool(hook.get("on")), "style": hook.get("style")},
        "compliance": {"banned_screen": list(_g(r, "brand", "ban_logos", default=[])),
                       "required_text": [x for x in [_g(r, "post_caption", "required_text")] if x],
                       "hashtags": list(_g(r, "post_caption", "hashtags", default=[]))},
        "render": {"engine": "repo"},
        "card": {"slug": r["slug"], "layout": r["frame"]["layout"], "audio_mode": r["audio"]["mode"]},
    }
    try: base = SP.default_spec()
    except Exception: base = {}
    return merge(base, layer)


# ------------------------------------------------------------------ CLI
def _arg(a, k, default=None, many=False):
    if many: return [a[i + 1] for i, x in enumerate(a) if x == k and i + 1 < len(a)]
    return a[a.index(k) + 1] if k in a and a.index(k) + 1 < len(a) else default


def main(a):
    if not a: print(__doc__); return 2
    cmd = a[0]
    if cmd == "validate":
        bad = 0
        for p in [x for x in a[1:] if not x.startswith("--")]:
            try:
                c = load(p); e, w = validate(c)
            except (CardError, ValueError) as ex: e, w = [str(ex)], []
            bad += bool(e)
            print(json.dumps({"card": p, "ok": not e, "errors": e, "warnings": w}, ensure_ascii=False))
        return 1 if bad else 0
    if cmd == "resolve":
        print(json.dumps(resolve(load(a[1])), indent=1, ensure_ascii=False)); return 0
    if cmd == "spec":
        print(json.dumps(to_spec(load(a[1])), indent=1, ensure_ascii=False, default=str)); return 0
    if cmd == "assets":                                       # fetch a card's asset_urls (queue workflow): Drive / Dropbox / direct, sha256-checked
        from . import assets as AS
        c = load(a[1]); rows = AS.fetch_all(c.get("asset_urls") or {}, _arg(a, "--dest", REPO), require_sha="--require-sha" in a)
        print(json.dumps({"card": a[1], "assets": rows}, ensure_ascii=False)); return 1 if any(r["status"] == "error" for r in rows) else 0
    if cmd == "asset-pin":                                    # fetch here once and write each sha256 into the card file
        from . import assets as AS
        rows = AS.pin(a[1], _arg(a, "--dest", REPO))
        print(json.dumps({"card": a[1], "assets": rows}, ensure_ascii=False)); return 1 if any(r["status"] == "error" for r in rows) else 0
    if cmd == "post-caption":
        from . import post_caption as PC
        print(PC.render_text(PC.build(resolve(load(a[1])), hook=_arg(a, "--hook")))); return 0
    if cmd == "render":
        from . import card_run as CR
        return CR.main(a[1:])
    if cmd == "queue-plan":
        from . import card_run as CR
        return CR.queue_plan_main(a[1:])
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
