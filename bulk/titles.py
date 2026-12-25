#!/usr/bin/env python3
"""Hook titles: rules, scorer / gate, fallback generator, writing prompt (stdlib only).

A title must be a specific, curiosity-driving hook built from what happens in the clip (who / what / the surprising
detail), never generic hype ("THIS IS CRAZY", "HONESTLY CRAZY"), and never a lie: every name, number and content word
must be said in the clip or visible on screen.

Data: presets/_default/titles.json (generic lexicon + prompt) + presets/<campaign>/titles.json (names / vocabulary),
rules = spec title.rules.* (lengths, thresholds; per-run overridable). Used by:
  bulk/plan.py        automatic heading = best passing candidate from the clip's sentences (none passes -> no title)
  bulk/spec_apply.py  render gate on the plan's title text: generic / empty / length / emoji -> replaced by the best
                      passing candidate from the clip's spoken words, else dropped (reported, never drawn generic)
  bulk/qa_output.py   title_text check: same gate + support against spoken words + screen OCR (+ meta title_evidence)
  the agent           `python -m bulk.titles prompt|check|suggest` (AGENT.md)

evaluate(title, evidence, rules, lex) -> {"ok", "score", "reasons" (why rejected), "concrete", "generic", "support"}
  rejects: too long / short, more emoji than allowed, a swear word (SWEAR_RX, the engine's heading rule), an empty phrase without specifics, generic hype without >= 2
  specific words, no concrete who/what (require_concrete), a number not in the evidence, content-word support below
  support_min (only when evidence is given; support "unchecked" otherwise).

usage: python -m bulk.titles prompt [--campaign C]
       python -m bulk.titles check "<title>" [--spoken TEXT] [--screen TEXT] [--campaign C] [--overrides S]
       python -m bulk.titles suggest [--spoken TEXT] [--screen TEXT] [--campaign C] [--n 3]
"""
import json, os, re, sys

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "presets")
EMOJI_RX = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]\uFE0F?")
# swear words the engine refuses in a heading (its director stops the whole clip: "swear word in heading" -> render FAIL).
# Same reach as that rule: substrings for the strong words, whole words for ass / asshole / cock. A starred form (f***,
# sh*t) is not matched, the same as the engine.
SWEAR_RX = re.compile(r"f+u+c*k|shit|bitch|cunt|\bass(?:hole)?\b|dick|pussy|cock\b|coochie|nigg", re.I)
DEFAULT_RULES = {"max_chars": 60, "min_words": 4, "max_words": 12, "min_score": 3.0, "require_concrete": True,
                 "support_min": 0.6, "reject_generic": True}


def lexicon(campaign="_default", root=ROOT):
    def ld(c):
        try:
            with open(os.path.join(root, c, "titles.json"), encoding="utf-8") as f: return json.load(f)
        except FileNotFoundError: return {}
    d = ld("_default"); c = ld(campaign) if campaign and campaign != "_default" else {}
    out = {k: list(d.get(k) or []) for k in ("generic_words", "empty_phrases", "stopwords", "fillers", "entities", "templates")}
    out["generic_words"] += c.get("extra_generic_words") or []; out["empty_phrases"] += c.get("extra_empty_phrases") or []
    out["entities"] += c.get("entities") or []
    out["prompt"] = d.get("prompt", "") + (("\nCampaign: " + c["prompt_extra"]) if c.get("prompt_extra") else "")
    return out


def rules_of(spec=None):
    r = dict(DEFAULT_RULES); t = ((spec or {}).get("title") or {})
    r.update({k: v for k, v in (t.get("rules") or {}).items() if k in DEFAULT_RULES})
    e = t.get("emoji") or {}
    r["emoji_max"] = int(e.get("max", 1)) if e.get("enabled") else 0
    return r


def _norm(w): return re.sub(r"[^a-z0-9$%']", "", str(w).lower()).strip("'")


def _stem(w):
    w = _norm(w).replace("'", "")
    for suf in ("ing", "ers", "ies", "ed", "es", "er", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf): return w[:-len(suf)][:6]
    return w[:6]


def _words(text): return [w for w in re.findall(r"[$]?[A-Za-z0-9][A-Za-z0-9'&.,%$-]*", EMOJI_RX.sub(" ", str(text))) if _norm(w)]


def numbers(text):
    """Numbers in a text as plain values: '$12M' -> 12000000, '17%' -> 17, '12,000,000' -> 12000000, '43K' -> 43000."""
    out = []
    for m in re.finditer(r"\$?(\d[\d,]*(?:\.\d+)?)\s?(k|m|mm|b|bn|million|billion|thousand)?\b", str(text), re.I):
        try: v = float(m.group(1).replace(",", ""))
        except ValueError: continue
        mul = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mm": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9}.get((m.group(2) or "").lower(), 1)
        out.append(round(v * mul, 4))
    return out


def evaluate(title, evidence=None, rules=None, lex=None):
    """-> verdict dict (see module doc). evidence = {"spoken": str, "screen": str} or None."""
    R = dict(DEFAULT_RULES, **(rules or {})); R.setdefault("emoji_max", 0); L = lex or lexicon()
    t = str(title or "").strip(); reasons = []
    if not t: return {"ok": False, "score": 0.0, "reasons": ["empty title"], "concrete": [], "generic": [], "support": "n/a"}
    emo = EMOJI_RX.findall(t); plain = re.sub(r"\s+", " ", EMOJI_RX.sub(" ", t)).strip()
    ws = _words(plain); low = " " + " ".join(_norm(w) for w in ws) + " "
    gen_set = {_norm(x) for x in L["generic_words"]}; stop = {_norm(x) for x in L["stopwords"]}
    ents = [e for e in L["entities"] if re.search(r"(?<![A-Za-z0-9])" + re.escape(e.lower()) + r"(?![A-Za-z0-9])", plain.lower())]
    ent_words = {_norm(x) for e in ents for x in e.split()}
    generic = [w for w in ws if _norm(w) in gen_set and _norm(w) not in ent_words]
    nums = numbers(plain)
    first = _norm(ws[0]) if ws else ""
    proper = [w for i, w in enumerate(ws) if (w[:1].isupper() and not w.isupper() and i > 0 and _norm(w) not in stop) or w in ("xQc",)
              or (re.match(r"^[a-z]+[A-Z]", w))]
    proper = [w for w in proper if _norm(w) not in gen_set and _norm(w) not in ent_words]
    content = [w for w in ws if _norm(w) not in stop and _norm(w) not in gen_set and not re.fullmatch(r"\$?[\d.,%]+[kmb]?", _norm(w))]
    specific = [w for w in content if len(_norm(w)) >= 3]
    num_txt = [m.group(0) for m in re.finditer(r"\$?\d[\d,.]*%?(?:\s?(?:k|m|b|million|billion|thousand)\b)?", plain, re.I)]
    concrete = list(dict.fromkeys(num_txt + ents + proper))
    # ---- hard rules
    if len(plain) > R["max_chars"]: reasons.append(f"too long: {len(plain)} chars > {R['max_chars']}")
    if len(ws) < R["min_words"]: reasons.append(f"too short: {len(ws)} words < {R['min_words']}")
    if len(ws) > R["max_words"]: reasons.append(f"too long: {len(ws)} words > {R['max_words']}")
    if len(emo) > R["emoji_max"]: reasons.append(f"{len(emo)} emoji > allowed {R['emoji_max']} (title.emoji)")
    if SWEAR_RX.search(plain): reasons.append("swear word (the engine stops a clip whose heading swears)")
    empties = [p for p in L["empty_phrases"] if f" {_norm_phrase(p)} " in low]
    if empties and len(specific) - len(_phrase_words(empties)) < 2 and not nums:
        reasons.append(f"empty phrase: {empties[0]!r} with no specifics")
    if R.get("reject_generic", True) and generic and len(specific) < 2 and not nums:
        reasons.append(f"generic hype ({', '.join(dict.fromkeys(_norm(g) for g in generic))}) without 2 specific words")
    if R.get("require_concrete", True) and not concrete and len(specific) < 3:
        reasons.append("no concrete who / what / number")
    if first in gen_set and not concrete: reasons.append(f"opens on a hype word {first!r}")
    last = _norm(ws[-1]) if ws else ""
    if last in stop and last not in ("it", "him", "her", "them", "me", "us", "out", "up", "off", "on", "in", "back", "again", "too", "ever"):
        reasons.append(f"ends on a dangling word {ws[-1]!r} (fragment)")
    # ---- support (no clickbait lies)
    support = "unchecked"
    ev = " ".join(str(v) for v in (evidence or {}).values() if v)
    if ev.strip():
        evn = set(numbers(ev)); evs = {_stem(w) for w in _words(ev)}; evl = ev.lower()
        bad_n = [n for n in nums if not any(abs(n - e) <= max(0.01, abs(e) * 0.005) for e in evn)]
        if bad_n: reasons.append("number not said or shown: " + ", ".join(f"{x:g}" for x in bad_n))
        bad_e = [e for e in ents if e.lower() not in evl]
        if bad_e: reasons.append("name not said or shown: " + ", ".join(bad_e))
        chk = [w for w in specific]
        hit = [w for w in chk if _stem(w) in evs or _norm(w) in evl.replace(" ", "")]
        support = round(len(hit) / len(chk), 2) if chk else 1.0
        if support < R["support_min"]:
            miss = [w for w in chk if w not in hit]
            reasons.append(f"unsupported words (not said or shown): {', '.join(miss[:6])} (support {support} < {R['support_min']})")
    # ---- score
    score = 3.0 * len(nums) + 2.0 * len(ents) + 1.5 * len([p for p in proper if p not in ents]) + 0.8 * len(specific) \
        - 2.0 * len(generic) - 3.0 * len(empties) - 0.15 * max(0, len(plain) - 48)
    if isinstance(support, float) and support >= 0.99: score += 1.0
    score = round(score, 2)
    if not reasons and score < R["min_score"]: reasons.append(f"score {score} < min_score {R['min_score']}")
    return {"ok": not reasons, "score": score, "reasons": reasons, "concrete": concrete, "generic": [_norm(g) for g in generic],
            "support": support, "chars": len(plain), "words": len(ws)}


def _norm_phrase(p): return " ".join(_norm(w) for w in str(p).split() if _norm(w))


def _phrase_words(ps): return {w for p in ps for w in _norm_phrase(p).split()}


def is_generic(title, rules=None, lex=None):
    """Render gate without evidence: True when the title is hype / empty / too long (support is checked by output QA)."""
    return not evaluate(title, None, rules, lex)["ok"]


# ------------------------------------------------------------------ fallback generator
def _sentences(text):
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    return [s.strip(" -\u2014") for s in re.split(r"(?<=[.!?])\s+|\s+[\u2014|]\s+|\n", t) if s.strip()]


def _clean(s, L):
    s = re.sub(r"^[^:]{1,32}:\s*", "", s)                               # speaker / account label 'Name:' (no name text on screen)
    s = re.sub(r"(?:\b[\w.]+\s+)?@\w+\s*", "", s)                         # display name + @handle of a post header
    for f in sorted(L["fillers"], key=len, reverse=True):
        s = re.sub(r"(?i)(^|[\s,])" + re.escape(f) + r"(?=[\s,.!?]|$)", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" ,")
    return s if not s or re.match(r"^[a-z]+[A-Z]", s) else s[:1].upper() + s[1:]


def candidates(evidence, rules=None, lex=None, n=3):
    """Best passing titles built from the evidence's own sentences (screen first: post text names who / what), trimmed at
    a clause boundary to the length rules. Heuristic fallback; the agent writes better ones with the prompt."""
    R = dict(DEFAULT_RULES, **(rules or {})); R.setdefault("emoji_max", 0); L = lex or lexicon(); out = []
    for kind in ("screen", "spoken"):
        for s in _sentences((evidence or {}).get(kind)):
            s = _clean(s, L); ws = s.split()
            if len(ws) < R["min_words"]: continue
            variants = {s}
            cut = re.split(r",\s|\s(?:while|because|but|and then)\s", s)
            if cut and len(cut[0].split()) >= R["min_words"]: variants.add(cut[0])
            if len(ws) > R["max_words"]: variants.add(" ".join(ws[:R["max_words"]]))
            for v in variants:
                v = v.rstrip(" ,.;:")
                if len(v) > R["max_chars"]: v = v[:R["max_chars"]].rsplit(" ", 1)[0].rstrip(" ,.;:")
                stop = {_norm(x) for x in L["stopwords"]}
                while v.split() and _norm(v.split()[-1]) in stop: v = v.rsplit(" ", 1)[0] if " " in v else ""
                ev = evaluate(v, evidence, R, L)
                if ev["ok"]: out.append({"title": v, "score": ev["score"], "from": kind, "concrete": ev["concrete"],
                                         "support_full": 1 if ev["support"] in (1.0, "unchecked") else 0})
    seen, uniq = set(), []
    for c in sorted(out, key=lambda c: (-(c.get("support_full") or 0), -c["score"])):
        k = _norm_phrase(c["title"])
        if k in seen: continue
        seen.add(k); uniq.append(c)
    return uniq[:n]


def prompt(rules=None, lex=None):
    R = dict(DEFAULT_RULES, **(rules or {})); R.setdefault("emoji_max", 0); L = lex or lexicon()
    return L["prompt"].replace("{min_words}", str(R["min_words"])).replace("{max_words}", str(R["max_words"])) \
        .replace("{max_chars}", str(R["max_chars"])).replace("{max_lines}", str(R.get("max_lines", 2))).replace("{emoji_max}", str(R["emoji_max"]))


# ------------------------------------------------------------------ casing
SMALL = {"a", "an", "the", "and", "or", "but", "of", "to", "in", "on", "at", "for", "by", "vs", "with", "as"}


def recase(text, case, keep=()):
    """Title text -> case. sentence / title restore the casing of known names (lexicon entities + evidence words)."""
    keep_map = {}
    for i, k in enumerate(keep):
        for w in str(k).split():
            w = w.strip(".,!?:;\"'()")
            if not _norm(w) or w.islower(): continue
            if w.isupper() and len(w) > 3 and " " not in str(k): continue     # shouted screen text (MOCAP) is not a name; AI / BTC are kept
            keep_map.setdefault(_norm(w), w)
    if case == "upper": return text.upper()
    if case == "lower": return text.lower()          # lowercase look (names lose their capitals on purpose)
    if case in ("as_is", "asis", "style", None): return text
    ws = text.split(" ")
    base = text.lower() if text.isupper() or case in ("sentence", "title") else text
    out = []
    for i, w in enumerate(base.split(" ")):
        core = re.sub(r"[^A-Za-z0-9$%'&]", "", w); k = _norm(core)
        if k in keep_map: nw = w.replace(core, keep_map[k]) if core else w
        elif case == "title" and (i == 0 or k not in SMALL): nw = w[:1].upper() + w[1:]
        elif i == 0: nw = w[:1].upper() + w[1:]
        else: nw = w
        out.append(nw)
    s = " ".join(out)
    return re.sub(r"\bi\b", "I", s)


def main(a):
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    camp = opt("--campaign", "_default"); L = lexicon(camp); R = dict(DEFAULT_RULES); R["emoji_max"] = 0
    try:
        from . import spec as SP
        S = SP.resolve(camp, None, opt("--overrides", "")); R = rules_of(S)
    except Exception as ex:
        print(f"(spec not resolved: {ex}; default rules)", file=sys.stderr)
    ev = {"spoken": opt("--spoken", ""), "screen": opt("--screen", "")}
    ev = ev if any(ev.values()) else None
    if a[:1] == ["prompt"]: print(prompt(R, L)); return 0
    if a[:1] == ["check"] and len(a) >= 2:
        v = evaluate(a[1], ev, R, L); print(json.dumps(v, ensure_ascii=False)); return 0 if v["ok"] else 1
    if a[:1] == ["suggest"]:
        print(json.dumps(candidates(ev, R, L, int(opt("--n", 3))), ensure_ascii=False, indent=1)); return 0
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
