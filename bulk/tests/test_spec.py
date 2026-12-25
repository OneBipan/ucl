"""Campaign spec: layering, overrides, validation, legacy mapping, CLI (stdlib only)."""
import json, os, shutil, subprocess, sys, tempfile, unittest
from bulk import spec as SP

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class Layers(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(); shutil.copytree(os.path.join(REPO, "presets", "_default"), os.path.join(self.root, "_default"))
        os.makedirs(os.path.join(self.root, "c1"))

    def tearDown(self): shutil.rmtree(self.root)

    def w(self, name, d): json.dump(d, open(os.path.join(self.root, "c1", name), "w"))

    def test_default_only(self):
        S = SP.resolve("c1", "facecam_screen", root=self.root)
        self.assertEqual(S["captions"]["style"], "seam_highlight"); self.assertEqual(S["framing"]["method"], "facecam_screen")
        self.assertEqual(S["framing"]["zoom"]["mode"], "none"); self.assertEqual(len(S["_meta"]["sha256"]), 64)
        self.assertNotIn("by_footage", S); self.assertNotIn("_doc", S)

    def test_order_campaign_footage_overrides(self):
        self.w("campaign.json", {"captions": {"style": "boxed", "words_per_page": 4}, "by_footage": {"facecam_screen": {"captions": {"words_per_page": 5}}}})
        S = SP.resolve("c1", "facecam_screen", "captions.words_per_page=6", root=self.root)
        self.assertEqual((S["captions"]["style"], S["captions"]["words_per_page"]), ("boxed", 6))
        self.assertEqual(SP.resolve("c1", "facecam_screen", root=self.root)["captions"]["words_per_page"], 5)
        self.assertEqual(SP.resolve("c1", "gameplay", root=self.root)["captions"]["words_per_page"], 4)
        self.assertEqual([l["layer"] for l in S["_meta"]["layers"]][-1], "overrides")

    def test_legacy_maps_and_new_file_wins(self):
        self.w("discovery.json", {"min_len": 12, "max_len": 50, "compliance": {"hashtags": ["#X"], "subject": "X"}})
        self.w("facecam_screen.json", {"framing": {"pan_px_s": 400, "max_cam_frac": 0.38}, "captions": {"style": "karaoke_pop"}, "graphics_off": ["name_tag", "progress_bar"]})
        S = SP.resolve("c1", "facecam_screen", root=self.root)
        self.assertEqual((S["cuts"]["min_len"], S["cuts"]["max_len"]), (12, 50)); self.assertEqual(S["compliance"]["hashtags"], ["#X"])
        self.assertEqual(S["framing"]["follow"]["pan_px_s"], 400); self.assertEqual(S["framing"]["cam"]["max_frac"], 0.38)
        self.assertEqual(S["captions"]["style"], "karaoke_pop"); self.assertFalse(S["progress_bar"]["enabled"])
        self.w("campaign.json", {"captions": {"style": "clean_white"}, "cuts": {"max_len": 45}})
        S = SP.resolve("c1", "facecam_screen", root=self.root)
        self.assertEqual(S["captions"]["style"], "clean_white"); self.assertEqual(S["cuts"]["max_len"], 45); self.assertEqual(S["cuts"]["min_len"], 12)

    def test_campaign_styles_and_emoji_extend(self):
        json.dump({"styles": {"mine": {"font": "engine", "size": 90, "case": "upper", "max_words": 2, "highlight": "word",
                                         "colours": {"text": "white", "highlight": "pink"}, "animation": "pop"}}},
                  open(os.path.join(self.root, "c1", "caption_styles.json"), "w"))
        json.dump({"keywords": {"pizza": "🍕"}}, open(os.path.join(self.root, "c1", "emoji_map.json"), "w"))
        S = SP.resolve("c1", None, "captions.style=mine", root=self.root)
        self.assertIn("boxed", S["_registry"]["caption_styles"]); self.assertEqual(S["_registry"]["emoji_map"]["pizza"], "🍕")
        self.assertIn("money", S["_registry"]["emoji_map"])


class Validation(unittest.TestCase):
    def bad(self, ov, *frag):
        with self.assertRaises(SP.SpecError) as cm: SP.resolve("tjr", "facecam_screen", ov)
        for f in frag: self.assertIn(f, str(cm.exception))

    def test_unknown_key_suggests(self): self.bad("captions.styel=boxed", "unknown key", "captions.style")
    def test_wrong_type(self): self.bad("cuts.min_len=abc", "cannot read as number")
    def test_out_of_range(self): self.bad("framing.zoom.max=5", "out of range")
    def test_bad_choice(self): self.bad("captions.position=middle", "must be one of")
    def test_unknown_style(self): self.bad("captions.style=nope", "not a registered style")
    def test_min_max(self): self.bad("cuts.min_len=80", "must be < cuts.max_len")
    def test_locked_qa(self): self.bad('{"qa": {"checks": {"screen_text": "advisory"}}}', "must stay 'required'")
    def test_by_footage_override_refused(self): self.bad("by_footage.gameplay.captions.enabled=false", "campaign.json")

    def test_unknown_footage_type_in_file(self):
        e = SP.check_layer({"by_footage": {"cartoon": {}}}, SP._strip(SP.default_spec()), "x")
        self.assertTrue(e and "unknown footage type" in e[0])

    def test_advisory_allowed(self):
        S = SP.resolve("tjr", "facecam_screen", "qa.checks.ending=advisory")
        self.assertEqual(S["qa"]["checks"]["ending"], "advisory")

    def test_all_campaigns_valid(self):
        for c in sorted(os.listdir(os.path.join(REPO, "presets"))):
            if os.path.isdir(os.path.join(REPO, "presets", c)):
                for ft in (None,) + SP.FOOTAGE_TYPES: SP.resolve(c, ft)


class Overrides(unittest.TestCase):
    def test_coercion(self):
        sch = SP._strip(SP.default_spec())
        o = SP.parse_overrides("captions.enabled=false,captions.style=boxed,framing.zoom.max=1.6,cuts.min_len=12,"
                               "framing.content_priority=Image|Video,hashtags.tags=[\"#a\",\"#b\"]", sch)
        self.assertIs(o["captions"]["enabled"], False); self.assertEqual(o["framing"]["zoom"]["max"], 1.6)
        self.assertEqual(o["cuts"]["min_len"], 12); self.assertIsInstance(o["cuts"]["min_len"], int)
        self.assertEqual(o["framing"]["content_priority"], ["Image", "Video"]); self.assertEqual(o["hashtags"]["tags"], ["#a", "#b"])

    def test_json_forms(self):
        sch = SP._strip(SP.default_spec())
        self.assertEqual(SP.parse_overrides('{"captions.enabled": false}', sch), {"captions": {"enabled": False}})
        self.assertEqual(SP.parse_overrides('{"title": {"placement": "seam"}}', sch), {"title": {"placement": "seam"}})

    def test_sha_changes_with_override(self):
        a = SP.resolve("tjr", "facecam_screen"); b = SP.resolve("tjr", "facecam_screen", "captions.enabled=true")
        self.assertNotEqual(a["_meta"]["sha256"], b["_meta"]["sha256"])
        self.assertEqual(a["_meta"]["sha256"], SP.resolve("tjr", "facecam_screen")["_meta"]["sha256"])

    def test_reserved_listed(self):
        S = SP.resolve("_default", None, "watermark.enabled=true,output.aspect=1:1")
        u = SP.not_implemented_enabled(S)
        self.assertTrue(any("watermark" in x for x in u) and any("aspect" in x for x in u))


class TJR(unittest.TestCase):
    def test_tjr_values(self):
        S = SP.resolve("tjr", "facecam_screen")
        self.assertEqual(S["captions"]["style"], "seam_highlight"); self.assertFalse(S["name_tag"]["enabled"])
        self.assertEqual(S["hashtags"]["tags"], ["#TJR"]); self.assertEqual(S["framing"]["zoom"], {"mode": "fit_content", "max": 2.5, "min": 1.0, "margin_px": 16, "min_fit": 0.8})   # 2026-12-23: 2.5 for tjr; 2026-12-25 min_fit (repo renderer)
        self.assertTrue(S["framing"]["include_header"]); self.assertTrue(S["cuts"]["finish_thought"]["enabled"])
        self.assertEqual((S["cuts"]["min_len"], S["cuts"]["max_len"]), (10, 70)); self.assertIn("banned_screen", S["compliance"])

    def test_default_is_generic(self):
        t = open(os.path.join(REPO, "presets", "_default", "campaign.json"), encoding="utf-8").read().lower()
        self.assertNotIn("tjr", t)


class Docs(unittest.TestCase):
    def test_every_key_documented(self):
        d = os.path.join(REPO, "docs", "CAMPAIGN_SPEC.md")
        if not os.path.exists(d): self.skipTest("docs/ not checked out (CI sparse checkout)")
        t = open(d, encoding="utf-8").read()
        for k, _ in SP.flat_keys(SP._strip(SP.default_spec())): self.assertIn(f"`{k}`", t)


class CLI(unittest.TestCase):
    def test_resolve_out(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "s.json")
        env = dict(os.environ, OVR="captions.enabled=false")
        r = subprocess.run([sys.executable, "-m", "bulk.spec", "resolve", "tjr", "facecam_screen", "--overrides-env", "OVR", "--out", p],
                           cwd=REPO, capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("spec sha256", r.stdout)
        self.assertFalse(json.load(open(p))["captions"]["enabled"]); shutil.rmtree(d)

    def test_invalid_exit_2(self):
        r = subprocess.run([sys.executable, "-m", "bulk.spec", "resolve", "tjr", "facecam_screen", "--overrides", "nope=1"], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2); self.assertIn("unknown key", r.stderr)


if __name__ == "__main__":
    unittest.main()
