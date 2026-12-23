"""Font + text style library (2026-12-23): registry files and licences, every style id resolves, per-run overrides,
unknown ids are validation errors, family rule, offline install, new caption looks. Stdlib only (PIL used when present)."""
import hashlib, json, os, sys, tempfile, shutil, unittest
from bulk import spec as SP, caption_styles as CS, fonts as FO, fontlib as FL
from bulk.tests.test_spec_apply import fake_gfx, WORDS

def _rb(p):
    with open(p, "rb") as f: return f.read()


REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TITLE_IDS = list(json.load(open(os.path.join(REPO, "presets/_default/text_styles.json"), encoding="utf-8"))["title_styles"])
CAP_IDS = list(json.load(open(os.path.join(REPO, "presets/_default/caption_styles.json"), encoding="utf-8"))["styles"])


HAVE_FONTS = os.path.isdir(os.path.join(REPO, "fonts"))


class Registry(unittest.TestCase):
    @unittest.skipUnless(HAVE_FONTS, "fonts/ not in this (sparse) checkout")
    def test_every_font_file_and_licence_present(self):
        fonts = FL.load(); self.assertGreaterEqual(len({f["typo_family"] for f in fonts}), 20)
        tot = 0
        for f in fonts:
            p = os.path.join(REPO, f["repo_file"]); self.assertTrue(os.path.exists(p), f["id"])
            self.assertEqual(hashlib.sha256(_rb(p)).hexdigest(), f["sha256"], f["id"]); tot += os.path.getsize(p)
            self.assertIn(f["licence"], ("OFL-1.1", "Apache-2.0"))
            lt = _rb(os.path.join(REPO, f["licence_file"])).decode("utf-8", "replace")
            self.assertIn("SIL Open Font License" if f["licence"] == "OFL-1.1" else "Apache License", lt, f["id"])
            self.assertTrue(f.get("ass_family") and f.get("weight"), f["id"])
        self.assertLess(tot, 25e6)
        self.assertEqual(len(FL.ids()), len(set(FL.ids())))

    def test_lookup_spellings(self):
        self.assertEqual(FL.canon("Montserrat Bold"), "montserrat_bold"); self.assertEqual(FL.canon("montserrat"), "montserrat_bold")
        self.assertEqual(FL.canon("Inter"), "inter_bold"); self.assertEqual(FL.canon("ANTON"), "anton"); self.assertIsNone(FL.resolve("nope_font"))
        self.assertTrue(FL.installed("Poppins Black", {"poppins_black"})); self.assertFalse(FL.installed("anton", {"bangers"}))

    @unittest.skipUnless(HAVE_FONTS, "fonts/ not in this (sparse) checkout")
    def test_install_from_checkout_without_network(self):
        d = tempfile.mkdtemp()
        def fetch(url, p): raise AssertionError("no download expected")
        st = FO.install(os.path.join(d, "f"), cache=os.path.join(d, "c"), fetch=fetch)
        self.assertTrue(all(x["status"] == "ok" and x["from"] == "repo" for x in st["fonts"]), [x for x in st["fonts"] if x["status"] != "ok"])
        self.assertEqual(len(os.listdir(os.path.join(d, "f"))), len(FL.load())); shutil.rmtree(d)


class Styles(unittest.TestCase):
    def test_every_title_style_resolves(self):
        for i in TITLE_IDS:
            S = SP.resolve("tjr", "facecam_screen", f"title.style={i}"); self.assertEqual(S["title"]["style"], i)
            self.assertTrue(FL.known(SP.effective_font(S, "title")), i)

    def test_every_caption_style_resolves(self):
        for i in CAP_IDS:
            S = SP.resolve("_default", None, f"captions.style={i},title.enabled=false"); self.assertEqual(S["captions"]["style"], i)
            self.assertTrue(FL.known(SP.effective_font(S, "captions")), i)

    def test_counts(self):
        self.assertGreaterEqual(len(TITLE_IDS), 12); self.assertGreaterEqual(len(CAP_IDS), 12)

    def test_font_overrides(self):
        S = SP.resolve("tjr", "facecam_screen", "title.style=mrbeast,title.font=bangers,captions.enabled=true,captions.style=word_box,captions.font=anton")
        self.assertEqual(SP.effective_font(S, "title"), "bangers"); self.assertEqual(SP.effective_font(S, "captions"), "anton")
        S = SP.resolve("tjr", "facecam_screen", "title.font=Inter Black")            # family spelling accepted
        self.assertEqual(FL.canon(SP.effective_font(S, "title")), "inter_black")

    def test_unknown_ids_are_errors(self):
        for ov, msg in (("title.style=nope", "not a registered title style"), ("captions.style=nope", "not a registered style"),
                        ("title.font=montserat_bold", "did you mean montserrat_bold"), ("captions.font=comic_sans", "not a font id")):
            with self.assertRaises(SP.SpecError) as e: SP.resolve("tjr", "facecam_screen", ov)
            self.assertIn(msg, str(e.exception))

    def test_same_family_rejected_unless_lifted(self):
        ov = "captions.enabled=true,captions.style=yellow_pop,captions.font=montserrat_black"     # title clean_card = montserrat_bold
        with self.assertRaises(SP.SpecError) as e: SP.resolve("tjr", "facecam_screen", ov)
        self.assertIn("share the font family 'Montserrat'", str(e.exception))
        SP.resolve("tjr", "facecam_screen", ov + ",title.distinct_from_captions=false")

    def test_tjr_captions_off_by_default_title_on(self):
        S = SP.resolve("tjr", "facecam_screen"); self.assertIs(S["captions"]["enabled"], False); self.assertIs(S["title"]["enabled"], True)


class Draw(unittest.TestCase):
    def setUp(self):
        sys.modules["gfx_ass"] = self.G = fake_gfx(); CS.configure(SP.resolve("_default")["_registry"], set(FL.ids())); CS.install(self.G)

    def tearDown(self): CS.configure()

    def test_title_style_font_and_override(self):
        g = {"id": "title_box", "text": "xQc made a ping pong game you play in a mocap suit", "t0": 0, "t1": 5, "yc": 700}
        for i in TITLE_IDS:
            out = CS.title_box(dict(g, style=i), self.G); fi = FL.resolve(CS.title_style(dict(g, style=i))["font"])
            self.assertIn(f"\\fn{fi['ass_family']}\\b{fi['weight']}", out[-1], i)
            x0, _, w, _ = CS.title_geometry(dict(g, style=i), self.G)["box"]; self.assertTrue(x0 >= 20 and x0 + w <= 1060, i)
        out = CS.title_box(dict(g, style="mrbeast", ucl={"font": "luckiest_guy"}), self.G); self.assertIn("\\fnLuckiest Guy\\b400", out[-1])
        out = CS.title_box(dict(g, style="clean_card", ucl={"weight": "black"}), self.G); self.assertIn("\\fnMontserrat Black\\b900", out[-1])  # sibling file

    def test_two_tone_border_highlight(self):
        g = {"id": "title_box", "text": "XQC MADE A PING PONG GAME YOU PLAY IN A MOCAP SUIT", "t0": 0, "t1": 5, "yc": 700}
        out = CS.title_box(dict(g, style="two_tone"), self.G); self.assertIn(CS.PALETTE["yellow"], out[-1])
        out = CS.title_box(dict(g, style="outline_card"), self.G); self.assertTrue(out[0].startswith("Dialogue: 2,") and "\\p1" in out[0])
        self.assertEqual(CS._hl_words("XQC MADE A PING PONG GAME", "concrete"), CS._hl_words("XQC MADE A PING PONG GAME", "longest"))  # caps: no name guess
        self.assertEqual(CS._hl_words("TURN $500 INTO CASH", "concrete"), {"$500"})

    def test_every_caption_style_draws_its_font(self):
        for i in CS.STYLES:
            l, _ = CS.draw({"ucl_style": i, "words": WORDS, "y": 900}, 5); fi = FL.resolve(CS.SPEC[i]["font"])
            if fi: self.assertTrue(any(f"\\fn{fi['ass_family']}" in x for x in l), i)

    def test_wordbox_and_plate(self):
        l, _ = CS.draw({"ucl_style": "word_box", "words": WORDS, "y": 900}, 5)
        self.assertTrue(any(x.startswith("Dialogue: 1,") and "\\p1" in x and CS.PALETTE["green"] in x for x in l))
        l, _ = CS.draw({"ucl_style": "podcast_sub", "words": WORDS, "y": 900}, 5)
        self.assertTrue(any(x.startswith("Dialogue: 1,") and "\\p1" in x for x in l))

    def test_caption_font_override_and_fallback(self):
        cap = {"ucl_style": "yellow_pop", "words": WORDS, "ucl": {"font": "bebas_neue"}}
        self.assertIn("\\fnBebas Neue", CS.draw(cap, 5)[0][0])
        CS.configure(None, set()); CS.MISSING_FONTS.clear()
        self.assertNotIn("\\fnBebas", CS.draw(cap, 5)[0][0]); self.assertIn("bebas_neue", CS.MISSING_FONTS)


if __name__ == "__main__":
    unittest.main()
