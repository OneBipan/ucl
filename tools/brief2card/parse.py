"""Brief text -> Brief object (sections, rule lines, header facts). Two input shapes:

1. ClippingAlpha campaign page saved as text (work/ca/txt/*.md): '# <name> | ClippingAlpha', 'URL: ...', '## About',
   '### Footage rules' ... '### MUST INCLUDE'. Only rule sections are read; analysis / FAQ / similar-campaign sections
   are skipped (they describe sample footage, not requirements).
2. Any other brief (pasted Content Rewards / Clipster text, the owner's campaigns/*.md notes, a Google Doc export):
   every non-empty line is a rule line.
Pure stdlib, deterministic.
"""
import re
from dataclasses import dataclass, field

RULE_SECTIONS = ("about", "clipping campaign rules", "campaign rules", "footage rules", "content limits",
                 "caption and tags", "format rules", "your account", "other rules", "posting rules", "payout checks",
                 "must include", "what to post", "avoid", "every cut", "the brief asks", "materials", "get the footage",
                 "hook ideas", "more ", "what to make", "example posts")
SKIP_SECTIONS = ("similar campaigns", "common questions", "ask your ai agent", "what to clip", "the footage",
                 "the sources", "how to join", "pay per clip", "every round", "what does it take")
NOISE = re.compile(r"^(\d+ of \d+(assets|clips|have|carry)|\d+(spoken lines|strong moments?)|READY CLIPS?|TRAILERS?\d|"
                   r"UGC PROMOS?|B-ROLL|PODCAST\d|SCRIPTED AD|Open to join|, (Verified|Unverified) organizer|Creators in$|"
                   r"Clip with AI|Open on )", re.I)


@dataclass
class Brief:
    slug: str
    name: str = ""
    url: str = ""
    platform: str = ""
    shape: str = "generic"          # clippingalpha | generic
    about: str = ""
    lines: list = field(default_factory=list)       # deduped rule lines, original case, in order
    sections: dict = field(default_factory=dict)    # section title (lower) -> lines
    text: str = ""                                   # whole raw text
    head: str = ""                                   # header block (before first rule section)
    summary: str = ""                                # ClippingAlpha one-line brief summary (not used as rules)

    @property
    def blob(self):
        return "\n".join([self.about] + self.lines)


def _clean(line):
    line = line.strip()
    line = re.sub(r"^[-*•]\s*", "", line)
    line = re.sub(r"^\d{1,2}(?=[A-Z@#\"“])", "", line)   # '3Add on-screen captions' -> 'Add on-screen captions'
    return line.strip()


def _split_outside_quotes(s):
    """Split prose into rule items at ';' and at '. ' + capital, never inside "..." or “...”."""
    out, cur, depth = [], "", False
    i = 0
    while i < len(s):
        ch = s[i]
        if ch in "\"“”":
            depth = (not depth) if ch == '"' else (ch == "“")
        if not depth and (ch == ";" or (ch == "." and s[i + 1:i + 2] == " " and s[i + 2:i + 3].isupper())):
            out.append(cur + ("" if ch == ";" else "."))
            cur = ""
            i += 1
            continue
        cur += ch
        i += 1
    out.append(cur)
    return out


def parse(text, slug="campaign"):
    b = Brief(slug=slug, text=text)
    first = text.split("\n", 1)[0]
    if "| ClippingAlpha" in first or re.search(r"^URL: https://clippingalpha\.com", text, re.M):
        b.shape = "clippingalpha"
    m = re.match(r"#\s*(.*?)(\s*\|\s*ClippingAlpha)?$", first.strip())
    b.name = (m.group(1) if m else first).strip("# ").strip()
    m = re.search(r"^URL:\s*(\S+)", text, re.M) or re.search(r"https://(?:contentrewards|clipster|clipstake|whop|vyro|clipping)\S+", text)
    b.url = (m.group(1) if m and m.groups() else (m.group(0) if m else "")).rstrip(").,")
    m = re.search(r"Join ?on ?(Content Rewards|Clipster|Clipstake|Promote\.fun|Vyro|Whop)", text)
    if m:
        b.platform = m.group(1)
    elif re.search(r"content ?rewards", text, re.I):
        b.platform = "Content Rewards"
    seen, cur = set(), None
    if b.shape == "clippingalpha":
        head = []
        for raw in text.split("\n"):
            mh = re.match(r"#{2,4}\s+(.*)", raw)
            if mh:
                cur = mh.group(1).strip().lower()
                continue
            if raw.startswith("More ") or raw.strip().lower() in ("campaign rules",):
                cur = raw.strip().lower()
                continue
            if cur is None:
                head.append(raw)
                continue
            if cur.startswith(SKIP_SECTIONS) or not cur.startswith(RULE_SECTIONS):
                continue
            if cur == "about":
                if raw.strip() and not re.match(r"^(MIN PAYOUT|MAX A CLIP|\$)", raw.strip()):
                    if not b.about:
                        b.about = raw.strip()
                b.sections.setdefault(cur, []).append(raw.strip())
                continue
            s_ = raw.strip()
            if re.match(r"BRIEF[A-F]?Brief [A-F]:", s_):
                b.summary = s_          # ClippingAlpha's own one-line summary: not a rule (it mixes red-flag notes)
                continue
            if not (s_.startswith("- ") or "From the brief:" in s_):
                continue                # non-bullet lines in rule sections are ClippingAlpha analysis / UI labels
            ln = _clean(raw)
            if ln.startswith("BRIEF") and re.match(r"BRIEF[A-F]?Brief [A-F]:", ln):
                b.summary = ln          # ClippingAlpha's own one-line summary: not a rule (it mixes red-flag notes)
                continue
            if len(ln) < 4 or NOISE.match(ln):
                continue
            b.sections.setdefault(cur, []).append(ln)
            if ln not in seen:
                seen.add(ln)
                b.lines.append(ln)
        b.head = "\n".join(head)
    else:
        b.head = text[:600]
        for raw in text.split("\n"):
            if raw.startswith("#"):
                continue
            # split long prose lines into sentences / semicolon items so each rule is one line
            for part in _split_outside_quotes(raw):
                ln = _clean(part)
                if len(ln) >= 4 and ln not in seen:
                    seen.add(ln)
                    b.lines.append(ln)
        b.about = b.lines[0] if b.lines else ""
    return b
