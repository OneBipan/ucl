import os, sys, unittest, types
HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(os.path.dirname(HERE)); sys.path.insert(0, REPO)
from bulk import caption_styles as CS


def fake_gfx():
    """Stand-in for the engine's gfx_ass (encrypted engine is not on the test path): same helper names."""
    G = types.ModuleType("gfx_ass"); G.FAM = "F"
    G.T = lambda t: f"0:00:{max(0, t):05.2f}"; G.esc = lambda s: s.replace("{", "(").replace("}", ")")
    G.fs = lambda px: round(px * 1.2, 1); G.fix_words = lambda w: list(w)
    G.captions = lambda cap, dur, hide=(), W=1080, emoji_png=None: (["SEAM"], [])
    G.caption_cues = lambda cap, dur, hide=(): [{"seam": 1}]
    def build(plan, path, W=1080, H=1920):
        l, _ = G.captions(plan["captions"], plan["duration"]); open(path, "w").write("[V4+ Styles]\nStyle: Cap\n\n[Events]\n" + "\n".join(l)); return path, []
    G.build = build; return G


WORDS = [{"w": w, "s": i * 0.4, "e": i * 0.4 + 0.35} for i, w in enumerate("this is the craziest trade I have ever seen.".split())]


class T(unittest.TestCase):
    def setUp(self):
        sys.modules["gfx_ass"] = self.G = fake_gfx(); CS.install(self.G)

    def test_default_untouched(self):
        self.assertEqual(self.G.captions({"style": "seam_highlight", "words": WORDS}, 4)[0], ["SEAM"])
        self.assertEqual(self.G.caption_cues({"style": "seam_highlight", "words": WORDS}, 4), [{"seam": 1}])

    def test_each_style_draws(self):
        for st in CS.STYLES:
            l, _ = self.G.captions({"style": "seam_highlight", "ucl_style": st, "words": WORDS}, 4)
            self.assertTrue(l and all(x.startswith("Dialogue:") for x in l), st)

    def test_graphics_title_number(self):
        p = "/tmp/_cs_g.ass"
        self.G.build({"duration": 4, "captions": {"style": "seam_highlight", "words": WORDS}, "graphics": [
            {"id": "title_box", "text": "He bet everything on one trade", "t0": 0, "t1": 4},
            {"id": "number_pop", "text": "-$987,000", "t0": 2.5}]}, p)
        t = open(p).read(); self.assertIn("\\p1", t); self.assertIn("He bet everything", t); self.assertIn(CS.PALETTE["red"], t); self.assertIn("SEAM", t)

    def test_pop_animation_tags(self):
        l, _ = CS.draw({"words": WORDS}, 4, style="karaoke_pop")
        self.assertIn("\\t(0,60,\\fscx112", l[0])


    def test_hide_span(self):
        q = CS.cues({"words": WORDS}, 4, hide=[(2.0, 4.0)], style="karaoke_pop")
        self.assertTrue(all(c["e"] <= 2.0 for c in q))

    def test_boxed_style_header(self):
        p = "/tmp/_cs_box.ass"
        self.G.build({"duration": 4, "captions": {"style": "seam_highlight", "ucl_style": "boxed", "words": WORDS}}, p)
        t = open(p).read(); self.assertIn("Style: CapBox", t); self.assertIn(",CapBox,", t)

    def test_default_preset_and_techniques(self):
        import json
        P = json.load(open(os.path.join(REPO, "presets/_default/reference_style.json")))
        self.assertIn(P["captions"]["default_style"], ("seam_highlight",) + CS.STYLES)
        for s in P["captions"]["styles"]: self.assertIn(s, ("seam_highlight",) + CS.STYLES)
        L = json.load(open(os.path.join(REPO, "presets/_default/techniques.json")))
        for t in L["techniques"]:
            self.assertTrue(t["id"] and t["when"] and "avoid" in t)
            self.assertNotIn("tjr", json.dumps(t).lower())
        self.assertNotIn("name_tag", [t["id"] for t in L["techniques"]])


if __name__ == "__main__":
    unittest.main()
