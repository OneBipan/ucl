"""Font registry lookups (stdlib only). Registry = presets/_default/fonts.json (every font vendored in fonts/ with its licence).
A font is named by its id (montserrat_bold, anton, inter_black ...). Also accepted, case / space / underscore insensitive:
an alias (legacy family names such as "Montserrat Bold", the bare family id such as "inter" = that family's default weight)
and the display family. 'engine' = the engine caption font (The Bold Font), never in the registry."""
import json, os, re

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = os.path.join(REPO, "presets", "_default", "fonts.json")
_CACHE = {}


def _key(name): return re.sub(r"[\s_\-]+", "_", str(name or "").strip().lower())


def load(path=MANIFEST):
    if path not in _CACHE:
        with open(path, encoding="utf-8") as f: _CACHE[path] = json.load(f).get("fonts", [])
    return _CACHE[path]


def index(fonts=None):
    fonts = load() if fonts is None else fonts; out = {}
    for f in fonts:                                   # ids first, then aliases, then display families (ids always win)
        if f.get("id"): out.setdefault(_key(f["id"]), f)
    for f in fonts:
        for a in f.get("aliases") or []: out.setdefault(_key(a), f)
    for f in fonts:
        if f.get("family"): out.setdefault(_key(f["family"]), f)
    return out


def resolve(name, fonts=None):
    """Font entry for an id / alias / family, or None (also None for 'engine', 'style', '')."""
    if name in (None, "", "style", "engine"): return None
    return index(fonts).get(_key(name))


def canon(name, fonts=None):
    """id of a font name ('engine' stays 'engine'; unknown names come back unchanged)."""
    if name == "engine": return "engine"
    f = resolve(name, fonts)
    return (f.get("id") or f.get("family")) if f else name


def typo_family(name, fonts=None):
    """Typeface family (weights of one family share it): the unit of the title-vs-captions 'never the same font' rule."""
    if name == "engine": return "engine"
    f = resolve(name, fonts)
    return (f.get("typo_family") or f.get("family")) if f else name


def known(name, fonts=None): return name == "engine" or resolve(name, fonts) is not None


def installed(name, ok, fonts=None):
    """Is font `name` among the installed names `ok` (ids or families, any spelling)?"""
    if ok is None: return True
    c = canon(name, fonts)
    return any(canon(x, fonts) == c for x in ok)


def ids(fonts=None): return [f["id"] for f in (load() if fonts is None else fonts) if f.get("id")]
