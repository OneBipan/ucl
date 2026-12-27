"""brief2card tests on the 69 sampled ClippingAlpha briefs (+ the owner's two campaign notes).

Run: python -m unittest tools.brief2card.tests.test_brief2card -v      (from the repo root; stdlib only)
"""
import copy
import glob
import json
import os
import unittest

from tools.brief2card import capabilities
from tools.brief2card.__main__ import convert
from tools.brief2card.extract import extract, merge_answers
from tools.brief2card.parse import parse
from tools.brief2card.validate import to_v0, validate

HERE = os.path.dirname(os.path.abspath(__file__))
BRIEFS = sorted(glob.glob(os.path.join(HERE, "fixtures", "briefs", "*.md")))
CSV = json.load(open(os.path.join(HERE, "fixtures", "csv_expected.json")))["briefs"]


def slug_of(p):
    from tools.brief2card.__main__ import slug_for
    return slug_for(p)


_CACHE = {}


def card(slug):
    if slug not in _CACHE:
        p = next(x for x in BRIEFS if slug_of(x) == slug)
        _CACHE[slug] = convert(p)
    return _CACHE[slug]


_MISSING = object()


def g(c, path, missing=None):
    for k in path.split("."):
        if not isinstance(c, dict) or k not in c:
            return missing
        c = c[k]
    return c


class TestAllBriefs(unittest.TestCase):
    def test_fixture_count(self):
        self.assertEqual(len(BRIEFS), 71)
        self.assertEqual(len(CSV), 69)

    def test_every_card_valid_p1_and_downconverts_to_valid_v0(self):
        for p in BRIEFS:
            c, q = card(slug_of(p))
            with self.subTest(slug=c["slug"]):
                self.assertEqual(validate(c, "p1"), [])
                self.assertEqual(validate(c, "p1", use_jsonschema=False), [])
                v0 = to_v0(c)
                self.assertEqual(validate(v0, "v0"), [])

    def test_cpm_matches_board_for_all_69(self):
        for s, e in CSV.items():
            with self.subTest(slug=s):
                self.assertAlmostEqual(g(card(s)[0], "pay.cpm_usd"), e["cpm_usd"])

    def test_platforms_match_board_for_all_69(self):
        for s, e in CSV.items():
            with self.subTest(slug=s):
                self.assertEqual(sorted(card(s)[0].get("post_to") or []), sorted(e["post_on"]))

    def test_url_and_type_always_present(self):
        for s, e in CSV.items():
            c, q = card(s)
            self.assertEqual(c["url"], e["url"])
            self.assertIn(c.get("type"), capabilities_types())
            self.assertIn("type", [x["id"] for x in q["questions"]])

    def test_questions_are_agent_neutral_and_well_formed(self):
        for p in BRIEFS:
            c, q = card(slug_of(p))
            self.assertEqual(q["version"], "brief2card-questions-1")
            self.assertIn("Answer each question from the brief text only", q["instructions"])
            for x in q["questions"]:
                self.assertTrue({"id", "field", "question", "rule_guess", "evidence"} <= set(x))

    def test_every_rule_value_has_evidence(self):
        for p in BRIEFS:
            c, _ = card(slug_of(p))
            for k in ("pay.cpm_usd", "type", "source.kind", "length.min_s", "brand.logo", "audio.mode", "rules.disclosure"):
                if g(c, k) is not None:
                    with self.subTest(slug=c["slug"], field=k):
                        self.assertTrue(c["provenance"].get(k), k)

    def test_deterministic(self):
        for p in BRIEFS[:15]:
            with open(p) as f:
                txt = f.read()
            b1 = parse(txt, slug_of(p))
            b2 = parse(txt, slug_of(p))
            self.assertEqual(json.dumps(extract(b1), sort_keys=True), json.dumps(extract(b2), sort_keys=True))

    def test_gap_codes_are_p1_paths_or_unexpressed(self):
        for p in BRIEFS:
            c, _ = card(slug_of(p))
            for gp in c["gaps"]:
                self.assertIn("code", gp)
                if gp["covered_by_p1"]:
                    path = gp["code"].split("=")[0]
                    self.assertIsNot(g(c, path, _MISSING), _MISSING, gp)


def capabilities_types():
    return ["creator_clips", "music_edit", "brand_footage", "gaming", "movie_tv", "podcast", "logo_overlay", "slideshow",
            "sports", "repost", "ugc"]


class TestGolden(unittest.TestCase):
    """Values hand-checked against the brief text (2026-12-27)."""

    def test_o13_sound_pool(self):
        c, _ = card("o13-sound-pool_music")
        self.assertEqual(g(c, "length.min_s"), 7)
        self.assertTrue(g(c, "audio.in_app_sound_required"))
        self.assertEqual(g(c, "audio.mode"), "mute_for_in_app_sound")
        self.assertEqual(g(c, "post_caption.required_text"), "Song by Artist")
        self.assertEqual(g(c, "eligibility.min_views"), 2000)
        self.assertEqual(g(c, "eligibility.min_engagement_pct"), 0.9)
        self.assertEqual(g(c, "pay.max_payout_usd"), 200)
        self.assertIn("in_app_sound_attach", c["needs"])

    def test_cfroi_black_bars_no_blur_and_per_platform_tags(self):
        c, _ = card("cfroi-studio_clipping")
        self.assertEqual(g(c, "frame.layout"), "bars")
        self.assertIs(g(c, "frame.blur_fill_allowed"), False)
        self.assertEqual(g(c, "post_caption.tags"), {"youtube": "@TwinDoctorsTV", "instagram": "@thetwindoctors_", "tiktok": "@the_twin_doctors"})
        self.assertEqual(g(c, "output.min_height_px"), 1080)
        self.assertEqual(g(c, "length.min_s"), 25)

    def test_winbit_logo_bottom_large_whole_clip(self):
        c, _ = card("winbit-casino_logo")
        self.assertEqual(g(c, "brand.logo.place"), "bottom_banner")
        self.assertEqual(g(c, "brand.logo.size"), "large")
        self.assertTrue(g(c, "brand.logo.whole_clip"))
        self.assertEqual(g(c, "post_caption.hashtags"), ["#winbitcasino"])
        self.assertNotIn("gambling", g(c, "rules.banned_topics") or [])

    def test_csgowin_midroll(self):
        c, _ = card("csgowin_mid-roll")
        self.assertEqual(g(c, "brand.logo.place"), "midroll_freeze")
        self.assertEqual(g(c, "length.min_s"), 10)
        self.assertEqual(g(c, "text.language"), "en")

    def test_jellypal_native_photo_slideshow(self):
        c, _ = card("jellypal-glp1-tracker_get-paid-for-glp-1-jellypal")
        self.assertEqual(g(c, "output.kind"), "photo_carousel")
        self.assertTrue(g(c, "posting.native_photo_mode"))
        self.assertTrue(g(c, "frame.blur_on_screen"))
        self.assertIn("native_photo_post", c["needs"])

    def test_millie_moon_carousel_optional_stays_video(self):
        c, _ = card("millie-moon_luxury-diaper-cake")
        self.assertNotEqual(g(c, "output.kind"), "photo_carousel")
        self.assertEqual((g(c, "length.min_s"), g(c, "length.max_s")), (6, 15))

    def test_vintage_vuitton_lyrics_and_pinned_comment(self):
        c, _ = card("vintage-vuitton_music")
        self.assertTrue(g(c, "text.lyrics.on"))
        self.assertEqual(g(c, "audio.sound_name"), "Vintage Vuitton, earfzilla")
        self.assertEqual(g(c, "post_caption.pinned_comment"), "song name: Vintage Vuitton, earfzilla")

    def test_disclosure_forbid_and_require(self):
        self.assertEqual(g(card("topps_clipping")[0], "rules.disclosure"), "forbid_#ad")
        self.assertEqual(g(card("jackpotcity_games-global")[0], "rules.disclosure"), "require_#ad")
        self.assertTrue(g(card("rudolph-the-red-nosed-reindeer_music")[0], "post_caption.must_not_look_like_ad"))

    def test_lengths(self):
        for s, mn, mx in [("topps_clipping", 20, 35), ("gurudev-podcast_clipping", 15, 45), ("todd-v_clipping", 30, 59),
                          ("countdown-nye_repository-edits-reposts", 12, 60), ("zhu-and-kamjam_party-goin-party-film-80s-repost", None, 15)]:
            c, _ = card(s)
            self.assertEqual((g(c, "length.min_s"), g(c, "length.max_s")), (mn, mx), s)

    def test_hook_window_not_read_as_length(self):
        c, _ = card("bucket-golf_clipping")
        self.assertNotEqual(g(c, "length.max_s"), 2)
        self.assertEqual(g(c, "text.hook.within_s"), 2.0)

    def test_alex_tripod_account(self):
        c, _ = card("alex-tripod_clipping")
        self.assertEqual(g(c, "account.display_name"), "Alex Tripod")
        self.assertIn("@alextripodclips", g(c, "account.handle"))
        self.assertTrue(g(c, "account.dedicated_page"))

    def test_todd_v_warmup_and_logo(self):
        c, _ = card("todd-v_clipping")
        self.assertEqual(g(c, "account.warmup_days"), 3)
        self.assertTrue(g(c, "brand.logo.required"))

    def test_languages(self):
        c, _ = card("ai-language-learn_clipping")
        self.assertEqual(g(c, "text.languages_allowed"), ["English", "Russian"])
        self.assertEqual(g(c, "post_caption.hashtag_count"), {"min": 3, "max": 4})

    def test_owner_foltyn_generic_text(self):
        c, _ = card("owner_foltyn_gta6")
        self.assertEqual(g(c, "post_caption.tags"), {"youtube": "@FoltynGaming3", "instagram": "@realfoltyn", "tiktok": "@klfoltyn"})
        self.assertEqual(g(c, "post_caption.required_first_line"), "{tag}")
        self.assertEqual(g(c, "brand.ban_logos"), ["kalshi", "rainbet", "stake"])
        self.assertEqual(g(c, "pay.cpm_usd"), 1.5)
        self.assertEqual(g(c, "pay.max_payout_usd"), 300)
        self.assertEqual(g(c, "source.channel"), "@FoltynGaming3")
        self.assertEqual(g(c, "source.filter.not"), ["GTA 5"])
        self.assertEqual(sorted(c["post_to"]), ["tiktok", "youtube"])

    def test_owner_hewgoe_generic_text(self):
        c, _ = card("owner_hewgoe_4evr")
        self.assertEqual(g(c, "post_caption.required_text"), "4EVR BY HEWGOE. OUT NOW. #gta6")
        self.assertEqual(g(c, "eligibility.min_followers"), 500)
        self.assertEqual(g(c, "type"), "music_edit")
        self.assertNotIn("all", g(c, "post_caption.tags") or {})   # example-post handles are not tags


class TestCard1(unittest.TestCase):
    def test_card1_conversion_keeps_everything(self):
        from tools.brief2card.card1 import to_card1
        for p in BRIEFS:
            c, _ = card(slug_of(p))
            k = to_card1(c)
            self.assertEqual(k["card_version"], "card-1")
            self.assertEqual(k["slug"], c["slug"])
            self.assertLessEqual(len(k["slug"]), 64)
            # every P1-only leaf is carried in card-1 gaps
            for gp in c["gaps"]:
                if gp["covered_by_p1"] and gp["code"].split("=")[0].split(".")[0] in ("account", "eligibility", "posting"):
                    self.assertTrue(any(x.startswith(gp["code"].split("=")[0]) for x in k.get("gaps", [])), gp)

    def test_card1_valid_against_core_schema_when_present(self):
        from tools.brief2card.card1 import DEFAULT_SCHEMA, to_card1, validate_card1
        if not os.path.exists(DEFAULT_SCHEMA):
            self.skipTest("core-engine campaigns/card_schema.json not present")
        for p in BRIEFS:
            c, _ = card(slug_of(p))
            self.assertEqual(validate_card1(to_card1(c)), [], c["slug"])


class TestAnswersAndCoverage(unittest.TestCase):
    def test_merge_answers_and_delete(self):
        c, _ = card("csgowin_mid-roll")
        c2 = merge_answers(c, {"answers": {"frame.layout": "center_crop", "source.ad_insert": "__delete__", "type": None}})
        self.assertEqual(g(c2, "frame.layout"), "center_crop")
        self.assertIsNone(g(c2, "source.ad_insert"))
        self.assertEqual(c2["type"], c["type"])
        self.assertEqual(c2["provenance"]["frame.layout"], "agent answer")
        self.assertEqual(validate(c2), [])

    def test_v0_rejects_p1_fields(self):
        e = validate({"slug": "x", "account": {"dedicated_page": True}}, "v0")
        self.assertTrue(e)
        self.assertEqual(validate({"slug": "x", "account": {"dedicated_page": True}}, "p1"), [])
        e2 = validate({"slug": "x", "brand": {"logo": {"place": "notification"}}}, "v0", use_jsonschema=False)
        self.assertTrue(any("enum" in x for x in e2))

    def test_buckets(self):
        self.assertEqual(capabilities.bucket(["reframe_9_16", "word_captions"]), "full")
        self.assertEqual(capabilities.bucket(["reframe_9_16", "logo_overlay"]), "small")
        self.assertEqual(capabilities.bucket(["logo_overlay", "beat_sync_montage"]), "medium")
        self.assertEqual(capabilities.bucket(["beat_sync_montage", "in_app_sound_attach"]), "cant")

    def test_coverage_strata_sum(self):
        from tools.brief2card.coverage import stratum
        self.assertEqual(stratum("MUSIC", "gaming"), "MUSIC")
        self.assertEqual(stratum("CLIPPING", "trading_crypto_finance"), "CLIP-creator")
        self.assertEqual(stratum("CLIPPING", "sports"), "CLIP-other")


if __name__ == "__main__":
    unittest.main()
