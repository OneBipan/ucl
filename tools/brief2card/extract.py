"""Deterministic brief -> card extraction (regex / keyword rules only; no model, no network).

extract(brief) -> (card, questions)
  card       a P1 card (schema/card.schema.json). Every value comes from a rule with its evidence line in
             card["provenance"][<field path>]. P1-only fields are listed again in card["gaps"] (what draft v0 cannot
             express), plus requirements that even P1 cannot hold (covered_by_p1 = false).
  questions  fields a rule cannot decide (judgment): agent-neutral prompts with the evidence lines, the allowed
             answers and the rule's best guess. Any AI agent (or a human) answers them from the brief text; answers
             are merged with merge_answers(card, answers).
"""
import re

from . import capabilities

PLATFORMS = [("tiktok", r"tik ?tok|\bTT\b"), ("instagram", r"instagram|\bIG\b|reels?"), ("youtube", r"youtube|shorts|\bYT\b"),
             ("x", r"\bX\b(?! ?(min|max))|twitter"), ("facebook", r"facebook"), ("snapchat", r"snapchat")]


def _money(s):
    s = s.replace(",", "")
    m = re.match(r"\$?\s*([\d.]+)\s*([KkMm])?", s)
    if not m:
        return None
    v = float(m.group(1))
    if m.group(2):
        v *= 1000 if m.group(2).lower() == "k" else 1_000_000
    return round(v, 2)


def _num(s):
    s = s.replace(",", "")
    m = re.match(r"([\d.]+)\s*([KkMm])?", s)
    v = float(m.group(1))
    if m.group(2):
        v *= 1000 if m.group(2).lower() == "k" else 1_000_000
    return int(v) if v == int(v) else v


class Ctx:
    def __init__(self, brief):
        self.b = brief
        self.card = {"slug": brief.slug, "card_version": "p1-draft"}
        self.prov = {}
        self.gaps = []
        self.questions = []
        self.unexpressed = []

    # --- line search ---------------------------------------------------------------------------------------
    def lines(self, pat, flags=re.I):
        r = re.compile(pat, flags)
        return [ln for ln in [self.b.about] + self.b.lines if ln and r.search(ln)]

    def first(self, pat, flags=re.I):
        L = self.lines(pat, flags)
        return L[0] if L else None

    def any(self, pat, flags=re.I):
        return bool(self.lines(pat, flags))

    # --- card writing --------------------------------------------------------------------------------------
    def set(self, path, value, evidence=None, append=False):
        node = self.card
        parts = path.split(".")
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        k = parts[-1]
        if append:
            lst = node.setdefault(k, [])
            for v in (value if isinstance(value, list) else [value]):
                if v not in lst:
                    lst.append(v)
        else:
            node[k] = value
        if evidence:
            self.prov.setdefault(path, evidence[:200])

    def get(self, path, default=None):
        node = self.card
        for p in path.split("."):
            if not isinstance(node, dict) or p not in node:
                return default
            node = node[p]
        return node

    def ask(self, qid, field, question, choices=None, guess=None, evidence=None):
        q = {"id": qid, "field": field, "question": question}
        if choices:
            q["choices"] = choices
        q["rule_guess"] = guess
        q["evidence"] = [e[:240] for e in (evidence or [])][:6]
        self.questions.append(q)

    def unexp(self, code, evidence):
        self.unexpressed.append({"code": code, "evidence": evidence[:200], "covered_by_p1": False})


# ------------------------------------------------------------------------------------------------------------
def r_identity(c):
    b = c.b
    if b.platform:
        c.set("platform", {"Content Rewards": "contentrewards"}.get(b.platform, b.platform.lower().replace(" ", "")))
    if b.url:
        c.set("url", b.url)
    urls = sorted(set(u.rstrip(").,") for u in re.findall(r"https?://(?:docs\.google|drive\.google|dropbox|frame\.io|www\.dropbox)\S+", b.text)))
    if urls:
        c.set("brief_urls", urls, "links in brief")


def r_platforms(c):
    b = c.b
    found = []
    m = re.search(r"Post on ([^\n]*)", b.text)
    src = None
    if m:
        src = re.split(r"(US|UK|CA|AU|Global|Worldwide|Tier|\d+\+)", m.group(1))[0]
    else:
        m = re.search(r"post on ((?:TikTok|Instagram|YouTube|X|Facebook)(?:[ ,]+(?:or |and )?(?:TikTok|Instagram|YouTube|X|Facebook))*)", b.text)
        if m:
            src = m.group(1)
        else:
            m = re.search(r"^Pay:\s*([^\n$]*)", b.text, re.M)
            src = m.group(1) if m else None
    if src:
        for p, pat in PLATFORMS:
            if re.search(pat, src, re.I):
                found.append(p)
    if found:
        c.set("post_to", found, src.strip())
    only = c.first(r"(content only on|post .* on) tiktok(,)? (only|never instagram)|tiktok only")
    if only and "tiktok" in found:
        c.set("posting.only_platforms", ["tiktok"], only)


def r_pay(c):
    t = c.b.text
    m = re.search(r"CPM\s*\n?\s*\$([\d.]+)", t) or re.search(r"\$([\d.]+)\s*(?:per|/)\s*1K views", t, re.I)
    if m:
        c.set("pay.cpm_usd", float(m.group(1)), m.group(0).replace("\n", " "))
    m = re.search(r"Paid out from \$([\d,.]+)", t) or re.search(r"min(?:imum)? payout \$([\d,.]+)", t, re.I) or \
        re.search(r"\bmin \$([\d,.]+)", t)
    if m:
        c.set("pay.min_payout_usd", _money(m.group(1)), m.group(0))
    m = re.search(r"At most \$([\d,.]+K?) a clip", t) or re.search(r"\$([\d,.]+K?) max a clip", t) or \
        re.search(r"\bmax(?:imum)? \$([\d,.]+K?)", t, re.I)
    if m:
        c.set("pay.max_payout_usd", _money(m.group(1)), m.group(0))
    m = re.search(r"\$([\d,.]+K?) max a creator", t)
    if m:
        c.set("pay.max_per_creator_usd", _money(m.group(1)), m.group(0))
    m = re.search(r"\$([\d,.]+K?) of \$([\d,.]+K?) left", t)
    if m:
        c.set("pay.budget_left_usd", _money(m.group(1)), m.group(0))
        c.set("pay.budget_total_usd", _money(m.group(2)), m.group(0))
    else:
        m = re.search(r"Budget \$([\d,.]+K?)\s*/\s*\$([\d,.]+K?) used", t)
        if m:
            tot, used = _money(m.group(2)), _money(m.group(1))
            c.set("pay.budget_total_usd", tot, m.group(0))
            c.set("pay.budget_left_usd", round(tot - used, 2), m.group(0))


def r_eligibility(c):
    t = c.b.text
    m = re.search(r", ([\d.,]+K?) min views", t) or re.search(r"clip counts from ([\d,]+) views", t)
    if m:
        c.set("eligibility.min_views", int(_num(m.group(1))), m.group(0))
    m = re.search(r", ([\d.]+)% min engagement", t) or re.search(r">= ?([\d.]+)% engagement", t) or \
        re.search(r"at least ([\d.]+)% engagement", t, re.I)
    if m:
        c.set("eligibility.min_engagement_pct", float(m.group(1)), m.group(0))
    m = re.search(r", ([\d.,]+K?) min followers", t) or re.search(r"(?:>=|at least) ?([\d,]+K?) followers", t, re.I)
    if m:
        c.set("eligibility.min_followers", int(_num(m.group(1))), m.group(0))
    L = c.lines(r"(at least|\d+%\+?) .*(viewers|audience)|tier[- ]?1|\bT1\b|mostly us|us audience")
    if L:
        c.set("eligibility.audience", L[0], L[0])
        m = re.search(r"(\d+)%\+?", " ".join(x for x in L if re.search(r"tier ?1|viewers in|US", x, re.I)))
        if m:
            c.set("eligibility.tier1_min_pct", float(m.group(1)), L[0])
    a = c.first(r"analytics|demographics|screen recording")
    if a and not re.search(r"account analytics (will be )?rejected", a, re.I) or c.any(r"send .*analytics|submit video demographics|show every analytics"):
        c.set("eligibility.analytics_proof", True, a or c.first(r"analytics|demographics"))


def r_account(c):
    if c.any(r"dedicated (page|account)|fan (page|account)|new dedicated|campaign account|use a new account|new account just for"):
        c.set("account.dedicated_page", True, c.first(r"dedicated|fan (page|account)|new account"))
    if c.any(r"do not create new accounts|forbids new|no new accounts|existing (music|movie|meme) (edit )?pages? only"):
        c.set("account.new_account", "forbidden", c.first(r"do not create new accounts|no new accounts|existing"))
    elif c.any(r"use a new (dedicated )?account|make a new account|new account just for|create a new account"):
        c.set("account.new_account", "required", c.first(r"new (dedicated )?account"))
    m = c.first(r"display name")
    if m:
        dn = re.search(r"display name (?:must be |is |)(.*?)(?: on the fan account|$)", m, re.I)
        c.set("account.display_name", (dn.group(1) if dn else m).strip(), m)
    m = c.first(r"use the handle|username (must )?(contain|include)|handle @")
    if m:
        c.set("account.handle", m, m)
    for ln in c.lines(r"\bbio\b"):
        if re.search(r"link in (your )?bio|bio link", ln, re.I):
            c.set("account.link_in_bio", True, ln)
            aft = re.search(r"(after|once past|once the page hits|only after) ([^,.]+)", ln, re.I)
            if aft:
                c.set("account.link_in_bio_after", aft.group(2).strip(), ln)
        elif re.search(r"bio (must|says|should)|in the bio|in your bio|bio:", ln, re.I):
            c.set("account.bio_must_include", [ln], ln, append=True)
    wl = c.lines(r"warm[- ]?up|normally for \d|do not post during the first|for (\d+) (to \d+ )?days before posting")
    if wl:
        days, ev = None, wl[0]
        for m in wl:
            d = re.search(r"(\d+)(?: to (\d+))? (?:days|d\b)|first (\d+) hours", m)
            if d:
                days = int(d.group(2) or d.group(1)) if d.group(1) else max(1, int(d.group(3)) // 24)
                ev = m
                break
        c.set("account.warmup_days", days, ev)
    m = c.first(r"^Niche: ")
    if m:
        c.set("account.niche", m[7:], m)
    if c.any(r"face or body must appear|face / body on screen is a must|no faceless|be an irl creator|talking to camera|face on camera"):
        c.set("account.face_on_camera", "required", c.first(r"face|faceless|irl creator|talking to camera"))
    elif c.any(r"faceless (ugc|videos|ok|accepted)|face or faceless"):
        c.set("account.face_on_camera", "faceless_ok", c.first(r"faceless"))


def r_posting(c):
    t = c.b.text
    m = c.first(r"submit .*within (\d+) min")
    if m:
        c.set("posting.submit_within_min", int(re.search(r"within (\d+)", m).group(1)), m)
    m = c.first(r"(keep|stay|live|remove).*(\d+) days|(\d+) days minimum")
    if m and re.search(r"post|live|remove", m, re.I):
        c.set("posting.keep_live_days", int(re.search(r"(\d+) days", m).group(1)), m)
    m = re.search(r", (\d+) posts a day at most", t) or re.search(r"(\d+)/day cap|max(?:imum)? (\d+) posts? (?:a|per) day", t, re.I)
    if m:
        c.set("posting.max_posts_per_day", int(next(g for g in m.groups() if g)), m.group(0))
    m = re.search(r", (\d+) posts an account at most", t) or re.search(r"max(?:imum)? (\d+) posts? (?:per|an) account", t, re.I)
    if m:
        c.set("posting.max_posts_per_account", int(m.group(1)), m.group(0))
    m = c.first(r"approval before|get approval|feedback before posting|wait for .* review")
    if m:
        c.set("posting.approval_before_post", True, m)
    m = c.first(r"likes .*visible|hidden likes|likes and comments must stay|comments and likes must stay|likes public")
    if m:
        c.set("posting.likes_visible", True, m)
    m = c.first(r"no collab|story share/collab|collab posts?")
    if m:
        c.set("posting.no_collab", True, m)
    m = c.first(r"boost|paid promotion")
    if m:
        c.set("posting.no_boosting", True, m)
    m = c.first(r"native (tiktok )?(photo )?slideshow|photo slideshow feature|never export slideshows|not video exports|photo mode")
    if m:
        c.set("posting.native_photo_mode", True, m)


def r_type(c):
    """Rule guess for card.type; always also asked (judgment)."""
    b = c.b
    name = (b.name + " " + b.slug).lower()
    kind = re.search(r"\b(music|logo|ugc|clipping) campaign", b.text[:400].lower())
    kind = kind.group(1) if kind else ""
    blob = b.blob.lower()
    guess = None
    if c.get("posting.native_photo_mode") or re.search(r"slideshow", name):
        guess = "slideshow"
    elif kind == "logo" or re.search(r"\blogo\b|mid-roll|notification style", name):
        guess = "logo_overlay"
    elif re.search(r"repost|repository|post as is|ready-made", name + " " + b.about.lower()):
        guess = "repost"
    elif kind == "music" or re.search(r"\[edits\]|sound pool|music", name):
        guess = "music_edit"
    elif kind == "ugc" and re.search(r"film your own|face or body|lip sync|talking to camera|record your own", blob):
        guess = "ugc"
    elif re.search(r"podcast|interview|founder|sermon", name + " " + b.about.lower()):
        guess = "podcast"
    elif re.search(r"movie|film|trailer|series|anime|tv show|episode|doomsday", name + " " + b.about.lower()):
        guess = "movie_tv"
    elif re.search(r"roblox|gta|cs2|fortnite|game|gaming|sega|dune|star wars|loadout", name + " " + b.about.lower()):
        guess = "gaming"
    elif re.search(r"ufc|mma|fight|golf|nba|nfl|football|sports|bots|jet ski", name + " " + b.about.lower()):
        guess = "sports"
    elif re.search(r"stream|kick|twitch|youtuber|creator's channels|content bank|personal brand|trades|blackjack", blob):
        guess = "creator_clips"
    elif kind == "ugc":
        guess = "ugc"
    else:
        guess = "brand_footage"
    c.set("type", guess, f"rule: campaign kind '{kind}', name '{b.name[:60]}'")
    c.ask("type", "type", "Which recipe is this campaign? Pick the one that describes what the clip is made of.",
          ["creator_clips", "music_edit", "brand_footage", "gaming", "movie_tv", "podcast", "logo_overlay", "slideshow",
           "sports", "repost", "ugc"], guess, [b.about] + c.lines(r"footage|film your own|slideshow|sound")[:4])


def r_source(c):
    kind, ev = None, None
    order = [
        ("own_footage", r"film your own|record yourself|face or body must appear|do dances|lip sync|talking to camera|be an irl creator"),
        ("app_capture", r"record your own app footage|screen record(ing)? (of )?(the|your) app|app footage|show the .* app in every"),
        ("frame_io", r"frame\.io"),
        ("vod_list", r"official links|approved (vod|stream)|vod list|approved list of"),
        ("channel", r"creator's (own )?channels|clip from the creator|youtube channel|kick, twitch|new .* video on youtube"),
        ("drive", r"google drive|drive folder|dropbox|content bank|content folder|footage links|asset pack|provided footage|brand's footage|clip bank"),
        ("any_own_rights", r"any footage you have the rights|source your own footage|any footage works|your own footage matching"),
    ]
    for k, pat in order:
        ln = c.first(pat)
        if ln:
            kind, ev = k, ln
            break
    if c.any(r"use only the brand's footage|no outside footage|no clips from outside") and kind not in ("own_footage",):
        c.set("source.outside_footage_allowed", False, c.first(r"use only the brand's footage|no outside footage|no clips from outside"))
        if kind in (None, "any_own_rights"):
            kind, ev = "drive", c.first(r"use only the brand's footage|no outside footage")
    if c.any(r"brand's footage and your own|or record your own|optional own footage|your own footage"):
        c.set("source.own_footage_allowed", True, c.first(r"brand's footage and your own|record your own|your own footage"))
    if kind is None and re.search(r"shares (a |\w+ )?footage links?", c.b.summary):
        kind, ev = "drive", "ClippingAlpha summary: " + re.search(r"shares[^.,]*footage links?", c.b.summary).group(0)
    if kind:
        c.set("source.kind", kind, ev)
    m = re.search(r"(@[A-Za-z0-9_.]+)", ev or "") if kind == "channel" else None
    if m:
        c.set("source.channel", m.group(1), ev)
    ad = c.first(r"ad clip inside your post|ad clip, placed inside|whole and uncut")
    if ad:
        c.set("source.ad_insert", {"file": None, "whole_uncut": True}, ad)
    if c.any(r"credit (the )?(original )?creator|must credit"):
        c.set("source.credit_original_creator", True, c.first(r"credit"))
    # niches (ClippingAlpha lists items after 'Allowed niches' / 'Banned niches' / 'Only these niches', same section)
    stop = ("creators in", "allowed niches", "banned niches", "niches", "viewers in", "only these niches", "no pages with")
    for sec in c.b.sections.values():
        for i, ln in enumerate(sec):
            low = ln.lower()
            field = {"allowed niches": "source.niches_allowed", "only these niches": "source.niches_allowed",
                     "banned niches": "source.niches_banned"}.get(low)
            if not field:
                continue
            items = []
            for nx in sec[i + 1:i + 16]:
                if nx.lower() in stop or re.match(r"(Audience|Style|At least|Tier|Page in|Use |Max |POST ON|FOOTAGE|LENGTH)", nx) \
                        or re.search(r"[A-Z]{4,}|“|:|\[", nx) or len(nx) > 70:
                    break
                items.append(nx)
            if items:
                c.set(field, items, ln, append=True)
    m = c.first(r"don't: |^no (k-drama|anime)|K-drama or Korean")
    if m:
        c.set("source.niches_banned", [x.strip(" .”\"") for x in re.split(r",|/", re.sub(r".*(don't:|Don't:)", "", m))][:10], m, append=True)
    must = re.findall(r"any new ([A-Z][A-Za-z0-9 ]+?) video", c.b.text)
    not_ = re.findall(r"\(no ([A-Z][A-Za-z0-9 ]+?)\)", c.b.text)
    if must:
        c.set("source.filter.must", sorted(set(must)), "any new ... video")
    if not_:
        c.set("source.filter.not", sorted(set(not_)), "(no ...)")
    if kind in (None,):
        c.ask("source.kind", "source.kind", "Where does the footage come from?",
              ["channel", "vod_list", "drive", "frame_io", "provided_files", "search", "own_footage", "app_capture", "any_own_rights"],
              None, c.lines(r"footage|source|clip from|drive|bank")[:5])
    c.ask("source.items", "source.items", "List the footage links / channel handles / folder links the brief gives (members-only links: say 'behind join').",
          None, None, c.lines(r"https?://|drive|dropbox|channel|@\w+")[:5])


def r_length(c):
    t = "\n".join(ln for ln in [c.b.about] + c.b.lines if not re.search(r"hook|first|within|slide", ln, re.I))
    m = re.search(r"(\d+) (?:to|-|–) (\d+) ?(?:seconds|sec|s)\b", t, re.I)
    if m and int(m.group(2)) <= 600:
        c.set("length.min_s", int(m.group(1)), m.group(0))
        c.set("length.max_s", int(m.group(2)), m.group(0))
    else:
        mn = re.search(r"(?:at least|minimum|min(?:imum)? length|>= ?|or longer|keep clips at least|longer than) ?(\d+) ?(?:seconds|sec|s)\b|(\d+) ?(?:seconds|s) (?:minimum|or longer)|(\d+)s minimum", t, re.I)
        mx = re.search(r"(?:under|less than|<|max(?:imum)?|no longer than|at most|up to) ?(\d+) ?(?:seconds|sec|s)\b", t, re.I)
        if mn:
            c.set("length.min_s", int(next(g for g in mn.groups() if g)), mn.group(0))
        if mx and int(mx.group(1)) <= 600:
            c.set("length.max_s", int(mx.group(1)), mx.group(0))
    m = re.search(r"(?:snippets?|song) .*?(\d+\.\d+) ?s", t)
    if c.get("type") == "music_edit" and m and not c.get("length.max_s"):
        c.ask("length.fixed_s", "length.fixed_s", "Is the clip length fixed to the song snippet? Give seconds or null.", None,
              float(m.group(1)), [m.group(0)])


def r_output(c):
    strong = c.get("posting.native_photo_mode") or c.any(r"slideshows?, not videos|photo slideshows|create (tiktok )?slideshows|make (tiktok )?slideshows|slideshows only|ai slideshows")
    optional = c.any(r"videos? or slideshows|carousel or still image posts allowed|slideshows? .*allowed|or carousels")
    if strong or (c.any(r"carousel|slideshow") and c.get("type") == "slideshow"):
        if not c.any(r"no slideshows|posts must be video") and not (optional and not c.get("posting.native_photo_mode") and not re.search(r"slideshow", c.b.name, re.I) and c.b.about and not re.search(r"slideshows", c.b.about, re.I)):
            c.set("output.kind", "photo_carousel", c.first(r"slideshow|carousel"))
            m = c.first(r"(\d+)[–-](\d+) slides|exceed (\d+) slides|(\d+) slides max")
            if m:
                nums = [int(x) for x in re.findall(r"\d+", m)]
                c.set("output.slides", {"min": nums[0] if len(nums) > 1 else None, "max": max(nums), "hook_slide": c.any(r"slide 1 is the hook")}, m)
            elif c.any(r"slide 1 is the hook|first slide"):
                c.set("output.slides", {"min": None, "max": None, "hook_slide": True}, c.first(r"slide 1|first slide"))
    if c.any(r"9:16|vertical"):
        c.set("output.aspect", "9:16", c.first(r"9:16|vertical"))
    m = c.first(r"1080p|≥ ?1080|high resolution|at least 1080")
    if m:
        c.set("output.min_height_px", 1920 if "1080x1920" in m else 1080, m)


def r_frame(c):
    bars = c.first(r"black (bars|background)|no blur|not? (use a )?blur effect")
    if bars:
        c.set("frame.layout", "bars", bars)
        c.set("frame.blur_fill_allowed", False, bars)
    m = c.first(r"fill (most of )?the screen|no empty space or borders|full-screen vertical")
    if m:
        c.set("frame.fill_screen", True, m)
    if c.any(r"post (it |them )?as is|no re-?cut|whole and uncut|do not edit") and c.get("type") == "repost":
        c.set("frame.layout", "as_is", c.first(r"as is|no re-?cut|uncut|do not edit"))
    keep = []
    for ln in c.lines(r"(don't|do not|never) (crop|blur|cover|let .* be cropped)|keep .* (visible|on screen)|plenty of screen time|fully visible"):
        for w in ("logo", "face", "product", "subtitles", "title", "release date", "end card", "card", "pip", "brand", "action"):
            if w in ln.lower() and w not in keep:
                keep.append(w)
    if keep:
        c.set("frame.keep_visible", keep, c.first(r"(don't|do not|never) (crop|blur|cover)|keep .* visible"))
    m = c.first(r"blur or hide")
    if m:
        c.set("frame.blur_on_screen", [re.sub(r"(?i)blur or hide (all )?", "", m)], m)
    if c.any(r"facecam|cam on top|split[- ]screen"):
        c.ask("frame.layout", "frame.layout", "Brief mentions a facecam / split. Which layout?",
              ["facecam_screen", "center_crop", "subject_track", "blur_fill", "bars", "two_speaker", "speaker_switch", "filler_split", "as_is"],
              c.get("frame.layout"), c.lines(r"facecam|cam|split")[:3])
    elif not c.get("frame.layout"):
        c.ask("frame.layout", "frame.layout", "Which 9:16 layout fits the source? (rule default: none stated in brief)",
              ["facecam_screen", "center_crop", "subject_track", "blur_fill", "bars", "two_speaker", "speaker_switch", "filler_split", "square_box", "as_is"],
              None, c.lines(r"crop|9:16|frame|subject|speaker")[:3])


def r_text(c):
    cap = c.first(r"captions? on (screen|the video)|subtitles|burn in captions|add captions\b|add clean captions|on-screen captions")
    if cap and not c.first(r"no captions|captions: no required"):
        c.set("text.captions.on", True, cap)
        c.set("text.captions.required", True, cap)
    hook = c.first(r"hook (line )?(on screen|in the first|within)|text hook|hook .* first (\d|two|one)|on-screen text|craziest shot first|hook (must|the viewer)")
    if hook:
        c.set("text.hook.on", True, hook)
        w = re.search(r"(?:first|within(?: the first)?) (\d+|one|two|three)(?: to (\d+))? ?(?:s\b|sec|seconds)", " ".join(c.lines(r"hook|first \d|within")), re.I)
        if w:
            words = {"one": 1, "two": 2, "three": 3}
            v = w.group(2) or w.group(1)
            c.set("text.hook.within_s", float(words.get(v, v)), w.group(0))
    ex = re.findall(r"[“\"]([^”\"]{8,80})[”\"]", " ".join(c.lines(r"example|e\.g\.|hook")))
    ex = [e for e in ex if not re.search(r"sound|song by|caption|#|@", e, re.I)]
    if ex and c.get("text.hook.on"):
        c.set("text.hook.examples", ex[:4], "quoted examples")
    if c.any(r"(don't|do not) copy the hook|write your own hook|not examples"):
        c.set("text.hook.no_copy_examples", True, c.first(r"copy the hook|own hook"))
    m = c.first(r"lyrics")
    if m and not re.search(r"lyrics must match|explicit", m, re.I) or c.any(r"lyrics on screen|show the song's lyrics|put the lyrics"):
        c.set("text.lyrics", {"on": True, "source_text": None}, c.first(r"lyrics"))
        c.ask("text.lyrics.source_text", "text.lyrics.source_text", "Link or text of the official lyrics the brief provides?", None, None, c.lines(r"lyrics")[:3])
    no_over = []
    for ln in c.lines(r"(not|never) (place|put|cover)|cover the|text over|avoid placing text over"):
        for w in ("faces", "product", "subtitles", "action", "card", "app windows", "logo"):
            if w.rstrip("s") in ln.lower() and w not in no_over:
                no_over.append(w)
    if no_over:
        c.set("text.no_text_over", no_over, c.first(r"cover|text over|place"))
    langs = []
    for ln in c.lines(r"\benglish\b|spanish|portuguese|polish|french|german|russian|turkish|brazil|in [A-Z][a-z]+ only"):
        for lg in ("English", "Spanish", "Portuguese", "Polish", "French", "German", "Russian", "Turkish", "Italian"):
            if lg.lower() in ln.lower() and lg not in langs and re.search(r"(post|content|caption|page|in|subtitles|speak).{0,25}" + lg + "|" + lg + r".{0,20}(only|content|subtitles|captions)", ln, re.I):
                langs.append(lg)
    if langs:
        c.set("text.language", {"English": "en", "Spanish": "es", "Portuguese": "pt", "Polish": "pl", "French": "fr", "German": "de",
                                 "Russian": "ru", "Turkish": "tr", "Italian": "it"}[langs[0]], c.first(langs[0]))
        if len(langs) > 1:
            c.set("text.languages_allowed", langs, c.first(langs[1]))
    must = []
    for ln in c.lines(r"mention .* (by name|on screen)|name .* on screen|creator name|feature .* naturally|clearly feature"):
        m = re.search(r"(?:mention|feature) ([A-Z][\w.]+(?: [A-Z][\w.]+)?)", ln)
        if m:
            must.append(m.group(1))
    if must:
        c.set("text.must_mention", must, c.first(r"mention|feature"))
    cta = c.first(r"call to action|\bCTA\b|end card|end with|logo card|point viewers to|send viewers to|get viewers to|direct viewers")
    if cta:
        where = "video_end" if re.search(r"end card|logo card|final slide|last two seconds|end with|near the end|on screen", cta, re.I) else \
            ("caption" if re.search(r"caption|description|comment", cta, re.I) else "either")
        card_file = "provided" if c.any(r"provided cta cards?|cta card|logo card full screen|end card") else None
        c.set("text.cta", {"required": True, "text": None, "where": where, "card_file": card_file}, cta)
        c.ask("text.cta.text", "text.cta.text", "What should the call to action say (exact words if the brief gives them)?", None, None,
              c.lines(r"cta|call to action|end with|bio|discord|link")[:5])
    for ln in c.lines(r"on-screen text: |include on-screen text|add on-screen text that"):
        pass
    fixed = c.first(r"on-screen text: a provided line|use the words")
    if fixed:
        c.ask("text.fixed_lines", "text.fixed_lines", "Which exact on-screen line(s) must appear, and when (all/start/end)?", None, None,
              c.lines(r"on-screen|use the words|provided line")[:4])
    st = c.first(r"text on white|font|black text|tiktok sans|same font")
    if st:
        c.set("text.hook.style", st, st)


def r_brand(c):
    logo_lines = [ln for ln in c.lines(r"logo|watermark") if not re.search(r"no logos|other (platform )?watermarks|no watermarks from|editing (software|app)|external logos|other logos|logos except|don't crop or blur logos|competitor|previous campaigns", ln, re.I)]
    req = [ln for ln in logo_lines if re.search(r"add|include|keep|place|put|overlay|use only the provided|must be|make the .* logo|large|mid-?roll|corner|fully visible|readable", ln, re.I)]
    if req:
        logo = {"file": None, "required": True}
        joined = " ".join(req).lower()
        if re.search(r"mid-?roll|middle", joined):
            logo["place"] = "midroll_freeze"
            if re.search(r"stop the video|freeze", c.b.blob, re.I):
                logo["loop"] = False
        elif re.search(r"notification", joined + " " + c.b.name.lower()):
            logo["place"] = "notification"
        elif re.search(r"bottom", joined):
            logo["place"] = "bottom_banner"
        elif re.search(r"top-left|top-right|top left|top right|corner", joined):
            logo["place"] = "corner"
        elif re.search(r"full[- ]screen|logo card", joined):
            logo["place"] = "full_screen_card"
        if re.search(r"large|well visible|big", joined):
            logo["size"] = "large"
        elif re.search(r"small", joined):
            logo["size"] = "small"
        if re.search(r"whole clip|entire video|whole time|throughout|every (post|video)|readable the whole", joined):
            logo["whole_clip"] = True
        if re.search(r"one approved logo|1 logo from|logo folder|exactly one", joined):
            logo["pick_one_of"] = True
        if c.any(r"(never|do not|don't) (edit|recolor|recreate|change|alter).*logo"):
            logo["no_alter"] = True
        c.set("brand.logo", logo, req[0])
        c.ask("brand.logo.file", "brand.logo.file", "Logo file(s) to use (path/URL; the brief's logo folder is usually behind join)?", None, None, req[:3])
        if "place" not in logo:
            c.ask("brand.logo.place", "brand.logo.place", "Where must the logo go?",
                  ["corner", "bottom_banner", "midroll_freeze", "full_screen_card", "notification", "top"], None, req[:3])
    bans = []
    for ln in c.lines(r"no (external |other )?logos|logos? (of|from|like)|\(stake|stake, rainbet"):
        bans += [w for w in re.findall(r"\b(stake|rainbet|kalshi|roobet|shuffle|polymarket|miniverse)\b", ln, re.I)]
    if bans:
        c.set("brand.ban_logos", sorted(set(b.lower() for b in bans)), c.first(r"logos"))
    if c.any(r"no (other )?(platform |editing[- ]?(app|software) )?watermarks|no other logos|no logos except|watermarks from editing|no logos of any kind|no external logos"):
        c.set("brand.ban_other_watermarks", True, c.first(r"no (other )?(platform |editing[- ]?(app|software) )?watermarks|no other logos|no logos except|watermarks from editing|no logos of any kind|no external logos"))
    if c.any(r"no ai\b|ai generated|ai footage|ai faces|ai visuals|ai-generated|ai likeness|ai edits"):
        ln = c.first(r"no ai\b|ai generated|ai footage|ai faces|ai visuals|ai-generated|ai likeness|no ai edits")
        if ln and not re.search(r"ai video generation|ai slideshows|ai creator|ai images|aivideo", c.b.blob[:2000], re.I):
            c.set("brand.ban_ai_content", True, ln)
    if c.any(r"(don't|do not|never) (let .* be )?(crop|blur|cover).*(logo|brand|kitsch)|keep brand.* visible|overlay logo if branding"):
        c.set("brand.keep_brand_visible", True, c.first(r"crop|blur|cover|visible"))


def r_audio(c):
    snd = c.lines(r"use (this|the) sound|every post uses this sound|official sound|use the track|campaign sound|sound:|official audio")
    name = None
    for ln in snd:
        m = re.search(r"(?:sound|track)[: ]+[“\"]?([^“”\"]+?)[”\"]?(?: from its page| in the video|$)", ln, re.I)
        if m and not re.search(r"one of|attached|inside the app|on every post$", m.group(1), re.I):
            name = m.group(1).strip(" .")
            break
    if snd:
        c.set("audio.mode", "mute_for_in_app_sound", snd[0])
        c.set("audio.in_app_sound_required", True, snd[0])
        if name:
            c.set("audio.sound_name", name, snd[0])
        if c.any(r"one of the (\d+ )?(campaign )?(songs|sounds)|sound pool|one approved song"):
            c.set("audio.sound_options", ["<pool: see brief>"], c.first(r"one of the|sound pool|approved song"))
            c.ask("audio.sound_options", "audio.sound_options", "List the sound names / links in the pool.", None, None, c.lines(r"sound|song")[:5])
    pick = c.first(r"pick the artist's track as the sound|add the official sound inside the app|from its page, not a copy|keep the official sound attached")
    if pick:
        c.set("audio.in_app_sound_required", True, pick)
        c.set("audio.mode", "mute_for_in_app_sound", pick)
    m = c.first(r"start the song at|timestamp|from the first second|music playing from the first second|music must play from the first")
    if m:
        if re.search(r"first second", m, re.I):
            c.set("audio.from_first_second", True, m)
        else:
            c.ask("audio.snippet_offset_s", "audio.snippet_offset_s", "At what second of the song must the clip start?", None, None, [m])
    if c.any(r"cut (it |the edit |edits )?(to|on) the beat|beat[- ]?(match|sync|cut)|hit the beat|on the drop|cuts on the beat"):
        c.set("audio.beat_sync", True, c.first(r"beat|drop"))
    if c.any(r"no (added |background )?music|background music not allowed|don't use any other music|no music, sound effects|original audio only|no music other than"):
        ln = c.first(r"no (added |background )?music|background music not allowed|don't use any other music|no music, sound effects|original audio only|no music other than")
        c.set("audio.added_music", "forbidden", ln)
    elif c.any(r"trending (music|sounds?) .*(low|platform)|low-volume trending music|trending sounds from the platform"):
        c.set("audio.added_music", "platform_trending_low", c.first(r"trending"))
    elif c.any(r"song currently trending|trending sound .* required"):
        c.set("audio.added_music", "required_trending", c.first(r"trending"))
    elif c.any(r"background music allowed"):
        c.set("audio.added_music", "allowed", c.first(r"background music allowed"))
    if c.any(r"drown|original audio stays audible|keep .* dialogue|audio must stay audible"):
        c.set("audio.dialogue_must_stay_audible", True, c.first(r"drown|audible|dialogue"))
    if not c.get("audio.mode"):
        if c.get("audio.added_music") in ("platform_trending_low", "required_trending"):
            # trending music is picked from the app's own library at posting time: the render keeps original audio
            c.set("audio.mode", "original", c.first(r"trending"))
        elif c.any(r"no game, movie or stream audio|mute every original"):
            c.set("audio.mode", "mute_for_in_app_sound", c.first(r"mute|no game, movie"))
        elif c.get("type") in ("music_edit",):
            c.ask("audio.mode", "audio.mode", "Music campaign without an explicit sound rule: how is the song added?",
                  ["song_replace", "mute_for_in_app_sound", "music_bed", "original"], "mute_for_in_app_sound", c.lines(r"sound|song|audio")[:4])
    vo = c.first(r"voice ?over")
    if vo:
        if re.search(r"no (ai )?voice ?overs?(?! or ai)|voiceover unless", vo, re.I) and not re.search(r"ai voice", vo, re.I):
            c.set("audio.voiceover", "forbidden", vo)
        elif re.search(r"add your own voiceover|voiceover required|with voiceover", vo, re.I):
            c.set("audio.voiceover", "allowed", vo)
    if c.any(r"no ai voice|ai voiceovers|ai-generated voices|ai faces or voices"):
        c.set("audio.ban_ai_voice", True, c.first(r"ai voice|voices"))


def r_rules(c):
    if c.any(r"no profanity|no swear|no cursing|family friendly|no explicit"):
        c.set("rules.no_swearing", True, c.first(r"profanity|swear|curs|family friendly|explicit"))
    neg = c.lines(r"negative portrayal|no negativity|look bad|make everyone .* look good|positive only|never make|keep it positive")
    if neg:
        nm = re.sub(r"^(Campaign:\s*)", "", c.b.name)
        nm = re.split(r" clipping| music| logo| UGC|,| \(| —| - ", nm)[0].strip()
        c.set("rules.no_negativity_about", [nm[:60]], neg[0])
    if c.any(r"no repeat moments|no repeated|no duplicate|don't repost the same|do not post the same"):
        c.set("rules.no_repeat_moments", True, c.first(r"repeat|duplicate|same"))
    req = c.first(r"#ad\b|disclose the ad|paid partnership|#sponsored|ftc|#advertisement")
    forbid = c.first(r"never put #ad|no #ad|must not (look|sound) like an ad|not look like an ad|don't write ad-sounding|no ad disclosure needed|never look like an ad")
    if req and not re.search(r"never|no #ad|missing essentials, no ad disclosure", req, re.I):
        c.set("rules.disclosure", "require_#ad", req)
    elif forbid and re.search(r"#ad", forbid, re.I):
        c.set("rules.disclosure", "forbid_#ad", forbid)
    topics = []
    for ln in c.lines(r"^(no|nothing|leave out|never|don't|do not|avoid)\b.*(nsfw|politic|sexual|gore|drug|gambling|violen|racist|kids|young|alcohol|hate)"):
        for w in ("nsfw", "political", "sexual", "gore", "drugs", "alcohol", "violence", "violent", "racist", "kids", "young people", "gambling", "hate"):
            if w in ln.lower() and w not in topics:
                topics.append(w)
    if topics:
        c.set("rules.banned_topics", topics, c.first(r"nsfw|political|sexual|gore|drug|violent|kids|young"))
    terms = []
    for ln in c.lines(r"competitor|don't use .* in posts|michael jackson|banned hashtag"):
        m = re.search(r"(?:use|show) ([A-Z][\w ]+?) \(competitor\)|(Michael Jackson)", ln)
        if m:
            terms.append(m.group(1) or m.group(2))
    terms = list(dict.fromkeys(terms))
    if terms:
        c.set("rules.banned_terms", terms, c.first(r"competitor|michael jackson"))
    show = c.first(r"show the .* in every post|show .* app|make .* the star|product in (frame|the first)|plenty of screen time|keep .* visible in one slide")
    if show:
        c.set("rules.must_show", [show], show)
    if c.any(r"out of context|change (the )?(sequence|context)|edit quotes|misrepresent"):
        c.set("rules.no_out_of_context", True, c.first(r"context|misrepresent|quotes"))
    if c.any(r"misleading claims|false or made-up|made-up facts|invent claims|no false"):
        c.set("rules.no_false_claims", True, c.first(r"misleading|made-up|invent|false"))
    eff = c.first(r"^(High effort|Standard effort|Low effort)")
    if eff:
        c.set("rules.effort", {"high": "high", "standard": "standard", "low": "low"}[eff.split()[0].lower()], eff)
    if c.any(r"follow the example edit|match the style of the reference|similar to the recap|check the example posts|match its style"):
        c.set("rules.follow_reference_style", True, c.first(r"example edit|reference|recap|example posts|its style"))
    m = c.first(r"more than (\d+) times|≤ ?(\d+) reposts|max(?:imum)? (\d+) reposts")
    if m:
        c.set("rules.max_reposts_same_video", int(re.search(r"(\d+)", m).group(1)), m)
    if c.any(r"reveal the .*ending|spoiler"):
        c.set("rules.no_spoilers", True, c.first(r"ending|spoiler"))


def r_caption(c):
    t = c.b.text
    tags = {}
    plat_words = {"tiktok": r"tiktok|\bTT\b", "instagram": r"instagram|\bIG\b", "youtube": r"youtube|\bYT\b|shorts", "x": r"\bX\b|twitter"}
    for ln in c.lines(r"@[A-Za-z0-9_.]{3,}"):
        if re.search(r"bio", ln, re.I) and not re.search(r"caption", ln, re.I):
            continue
        if re.search(r"example|@\S+ \d{12,}", ln, re.I):
            continue                     # example posts ('@user 7714070171228359950'), not tags
        handles = re.findall(r"(?:(TikTok|Instagram|YouTube|IG|TT|YT|X)\s*:?\s*)?(@[A-Za-z0-9_.]{3,})", ln)
        for p, h in handles:
            if h.lower().endswith((".com", ".app")):
                continue
            key = None
            if p:
                key = {"ig": "instagram", "tt": "tiktok", "yt": "youtube"}.get(p.lower(), p.lower())
            if key:
                tags.setdefault(key, h)
            elif h not in tags.values():
                tags.setdefault("all", h)
    # owner notes: '(IG @realfoltyn, YT @FoltynGaming3, TT @klfoltyn)'
    for p, h in re.findall(r"\b(IG|YT|TT|TikTok|Instagram|YouTube)\s+(@[A-Za-z0-9_.]{3,})(?!\s*\d{6,})", t):
        tags[{"ig": "instagram", "tt": "tiktok", "yt": "youtube"}.get(p.lower(), p.lower())] = h
    if tags:
        c.set("post_caption.tags", tags, c.first(r"@"))
    fl = c.first(r"first line|in the title|yt title")
    if fl:
        hs_ = re.findall(r"(@[A-Za-z0-9_.]{3,})", fl)
        # several platform handles on the line -> '{tag}' = that platform's handle from post_caption.tags
        c.set("post_caption.required_first_line", "{tag}" if len(hs_) != 1 else hs_[0], fl)
    req = []
    for ln in c.lines(r"caption"):
        if not re.search(r"(put|write|include|must (say|include)|in (the|your|every) caption|copy the caption|written caption)", ln, re.I):
            continue
        for q in re.findall(r"[“\"]([^”\"]{3,120})[”\"]", ln):
            if q not in req and not re.search(r"^(campaign|react, trim|use #|captions: no|disclose)|#ad\b|bio", q, re.I):
                req.append(q)
    if req:
        c.set("post_caption.required_text", " / ".join(req[:3]), c.first(r"caption"))
    hs = []
    for ln in c.lines(r"#[A-Za-z]\w+"):
        if re.search(r"bio|banned|don't use|never put|no #", ln, re.I):
            continue
        hs += [h for h in re.findall(r"#[A-Za-z]\w+", ln) if h.lower() not in ("#ad", "#sponsored", "#advertisement")]
    hs = list(dict.fromkeys(hs))
    if hs:
        c.set("post_caption.hashtags", hs, c.first(r"#"))
    m = c.first(r"(\d+) (?:to|-) (\d+) (?:relevant )?hashtags|(\d+)\+? hashtags")
    if m:
        n = [int(x) for x in re.findall(r"\d+", m)]
        c.set("post_caption.hashtag_count", {"min": n[0], "max": n[-1]}, m)
    if c.any(r"copy the caption exactly|exact caption|without changing any words|do not change the required caption"):
        c.set("post_caption.exact", True, c.first(r"exactly|without changing|do not change the required"))
    pat_u = r"unique caption|own caption|don't copy other clippers' captions|do not copy other clippers|different on each post|no stolen .* captions|same caption again"
    if c.any(pat_u):
        c.set("post_caption.unique_per_post", True, c.first(pat_u))
    pat_ad = r"caption must not sound like an ad|don't write ad-sounding|not look like an ad|never look like an ad|no \"stream now|rather than ad-like|not ad-like|must not feel like an ad"
    if c.any(pat_ad):
        c.set("post_caption.must_not_look_like_ad", True, c.first(pat_ad))
    m = c.first(r"pin (this |the )?comment|comment (the )?song name|comment \"")
    if m:
        q = re.search(r"[“\"]([^”\"]+)[”\"]", m)
        txt = q.group(1) if q else re.sub(r"(?i)^pin (this |the )?comment:?\s*", "", m).strip()
        c.set("post_caption.pinned_comment", txt or m, m)
    m = c.first(r"(description|in the description).*(link|https?|\.com|\.ai)|tracked link in the description")
    if m:
        c.set("post_caption.link_in_description", m, m)
    m = c.first(r"caption in english|captions? .*english only")
    if m:
        c.set("post_caption.language", "en", m)


def r_unexpressed(c):
    """Requirements P1 still has no field for (kept as gaps with covered_by_p1=false)."""
    pats = [
        ("persona_consistency", r"ai creator looks|consistent face|reuse one reference photo|\\bpersona\\b"),
        ("format_quota_mix", r"first three videos must|style 01|one of the two given formats|pick one of the \d+ formats"),
        ("posting_schedule_rampup", r"ramp|posts? 1-2 times per day|post early and consistently"),
        ("comment_bait_cta", r"drop your guess in the comments|send this to your|tag (a )?friends?"),
        ("profile_picture_rule", r"profile picture"),
        ("ai_label_platform_setting", r"ai label on every post"),
        ("cross_post_submit_each", r"submit each|cross-?post"),
        ("join_community_first", r"join the .* (whop|discord) community|before you start clipping"),
        ("rates_change_check", r"check the whop campaign page for current rates|rules changed"),
        ("beauty_filter_ban", r"beauty filters|airbrushed"),
        ("price_line_end_frame", r"price line|end video clips on the full"),
        ("warning_label_with_logo", r"warning label"),
    ]
    for code, p in pats:
        ln = c.first(p)
        if ln:
            c.unexp(code, ln)


RULES = [r_identity, r_platforms, r_pay, r_eligibility, r_account, r_posting, r_type, r_source, r_length, r_output,
         r_frame, r_text, r_brand, r_audio, r_rules, r_caption, r_unexpressed]


def _finder_and_defaults(c):
    t = c.get("type")
    finder = {"creator_clips": ["speech", "chat_heat", "laughs", "replay_heat"], "podcast": ["speech", "laughs"],
              "music_edit": ["visual_scenic", "beats"], "gaming": ["chat_heat", "visual_scenic", "speech"],
              "movie_tv": ["speech", "visual_scenic"], "sports": ["visual_scenic", "replay_heat"],
              "brand_footage": ["speech", "visual_scenic"], "logo_overlay": ["visual_scenic"], "repost": ["whole_file"],
              "slideshow": [], "ugc": []}.get(t, [])
    if finder:
        c.set("finder", finder, f"rule default for type {t}")
    if t == "repost" and not c.get("frame.layout"):
        c.set("frame.layout", "as_is", "rule default for repost")
    if t == "music_edit":
        c.set("text.hook.on", True, c.prov.get("text.hook.on") or "rule default for music_edit (song hook text)")


def _leaves(d, path=""):
    for k, v in d.items():
        p = f"{path}{k}"
        if isinstance(v, dict) and v:
            yield from _leaves(v, p + ".")
        else:
            yield p, v


def _gaps(c):
    return gaps_of(c.card, c.prov) + c.unexpressed


def gaps_of(card, prov=None):
    """Every leaf of the card that draft v0 cannot hold (P1 field or P1 enum value), with its evidence line."""
    from .validate import to_v0
    prov = prov if prov is not None else (card.get("provenance") or {})
    body = {k: v for k, v in card.items() if k not in ("gaps", "needs", "provenance", "card_version")}
    v0 = dict(_leaves(to_v0(body)))
    gaps = []
    for path, val in _leaves(body):
        if path == "notes" or (path in v0 and v0[path] == val):
            continue
        parts = path.split(".")
        ev = ""
        while parts and not ev:
            ev = prov.get(".".join(parts), "")
            parts = parts[:-1]
        code = path if path not in v0 and not _enum_dropped(path, val) else f"{path}={val}"
        gaps.append({"code": code, "evidence": ev, "covered_by_p1": True})
    return gaps


def _enum_dropped(path, val):
    from .validate import load_schema, _resolve
    s = load_schema("p1")
    node = s
    for p in path.split("."):
        node = _resolve(node, s).get("properties", {}).get(p)
        if node is None:
            return False
    node = _resolve(node, s)
    return val in node.get("x-proposed-enum", [])


def extract(brief):
    c = Ctx(brief)
    for r in RULES:
        r(c)
    _finder_and_defaults(c)
    c.card["needs"] = capabilities.needs(c.card, brief)
    c.card["gaps"] = _gaps(c)
    c.card["provenance"] = dict(sorted(c.prov.items()))
    return c.card, {"version": "brief2card-questions-1", "slug": brief.slug,
                    "instructions": "Answer each question from the brief text only. Reply as JSON {\"slug\":..., \"answers\": {<id>: <value>}}; "
                                    "use null when the brief does not say. Values must fit the card schema (tools/brief2card/schema/card.schema.json) at 'field'.",
                    "questions": c.questions}


def merge_answers(card, answers):
    """Apply an agent's answers {"answers": {id: value}} to the card. 'field' paths come from the questions file;
    an answer of null leaves the rule value. Returns the card (also re-derives needs)."""
    import copy
    card = copy.deepcopy(card)
    for qid, val in (answers.get("answers") or {}).items():
        if val is None:
            continue
        node = card
        if val == "__delete__":
            parts = qid.split(".")
            for p in parts[:-1]:
                node = node.get(p, {})
            node.pop(parts[-1], None)
            card.setdefault("provenance", {})[qid] = "agent answer: removed"
            continue
        parts = qid.split(".")
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = val
        card.setdefault("provenance", {})[qid] = "agent answer"
    return card
