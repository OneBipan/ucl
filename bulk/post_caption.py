"""post_caption.txt from the card (text the clipper pastes when posting; never typed by hand).

Per platform in card.post_to:
  line 1   the card's required_first_line (tag), then the platform's own tag from post_caption.tags.<platform>
           (a tag value containing "title" -- e.g. "@Handle in title" -- goes into the YouTube title instead)
  line 2   a unique line (the clip's hook, rephrased lightly) when post_caption.unique_line = hook -- briefs ban copied captions
  line 3   required_text exactly as the card gives it
  hashtags the card's hashtags (+ any #tags inside required_text are not repeated)
  #ad      rules.disclosure require_#ad -> "#ad" on its own line (first line after the tag); forbid_#ad -> every #ad removed
YouTube gets a "title:" line (<= 100 chars) as well. Output: post_caption.txt (all platforms) + post_caption.json."""
import json, re

MAX_CHARS = {"tiktok": 2200, "instagram": 2200, "youtube": 5000, "x": 280, "facebook": 2200, "snapchat": 250}


def _tag_parts(v):
    """'@realname' | '@Handle in title' -> (tag, in_title)."""
    v = str(v or "").strip()
    if not v: return "", False
    m = re.match(r"(@\S+)(.*)", v)
    if not m: return v, False
    return m.group(1), "title" in m.group(2).lower()


def _unique(hook):
    if not hook: return ""
    h = hook.strip().rstrip(".!")
    return h[0].upper() + h[1:] if h else ""


def build(card, hook=None, platforms=None):
    pc = card.get("post_caption") or {}; dis = ((card.get("rules") or {}).get("disclosure")) or "none"
    first = (pc.get("required_first_line") or "").strip(); req = (pc.get("required_text") or "").strip()
    tags = pc.get("tags") or {}; hs = [h if h.startswith("#") else "#" + h for h in pc.get("hashtags") or []]
    out = {}
    for p in platforms or card.get("post_to") or ["tiktok"]:
        tag, in_title = _tag_parts(tags.get(p) or tags.get("all"))
        head = " ".join(x for x in [first if first and first != tag else "", "" if in_title else tag] if x).strip()
        lines = []
        if head: lines.append(head)
        if dis == "require_#ad": lines.append("#ad")
        if pc.get("unique_line", "hook") == "hook" and hook: lines.append(_unique(hook))
        if req: lines.append(req)
        rest = [h for h in hs if h.lower() not in (req + " " + head).lower()]
        if rest: lines.append(" ".join(rest))
        txt = "\n".join(lines)
        if dis == "forbid_#ad": txt = re.sub(r"(?im)^\s*#ad\s*$\n?", "", re.sub(r"(?i)(^|\s)#ad\b", r"\1", txt)).strip()
        ent = {"caption": txt[:MAX_CHARS.get(p, 2200)], "too_long": len(txt) > MAX_CHARS.get(p, 2200)}
        if p == "youtube":
            t = _unique(hook) or (req.split(".")[0] if req else card.get("slug", ""))
            ttag = tag if in_title else (first if first.startswith("@") else "")
            title = (t + (" " + ttag if ttag and ttag not in t else "")).strip()
            if dis == "require_#ad" and "#ad" not in title.lower(): title = (title + " #ad").strip()
            ent["title"] = title[:100]
        out[p] = ent
    checks = []
    for p, e in out.items():
        body = e.get("title", "") + "\n" + e["caption"]
        line1 = e["caption"].splitlines()[0] if e["caption"] else ""
        if first and first not in line1: checks.append(f"{p}: required first line missing on line 1")
        if req and req not in e["caption"]: checks.append(f"{p}: required text missing")
        if dis == "require_#ad" and "#ad" not in body.lower(): checks.append(f"{p}: #ad missing")
        if dis == "forbid_#ad" and re.search(r"(?i)#ad\b", body): checks.append(f"{p}: #ad present though forbidden")
    return {"platforms": out, "problems": checks}


def render_text(pc):
    blocks = []
    for p, e in pc["platforms"].items():
        b = f"[{p}]\n"
        if e.get("title"): b += f"title: {e['title']}\n"
        b += e["caption"]
        blocks.append(b)
    if pc.get("problems"): blocks.append("[problems]\n" + "\n".join(pc["problems"]))
    return "\n\n".join(blocks) + "\n"


def write(card, hook, path_txt):
    pc = build(card, hook)
    with open(path_txt, "w", encoding="utf-8") as f: f.write(render_text(pc))
    with open(path_txt[:-4] + ".json", "w", encoding="utf-8") as f: json.dump(pc, f, indent=1, ensure_ascii=False)
    return pc
