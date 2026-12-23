"""2026-12-23 owner feedback: specific hook titles (bulk/titles.py gate), title style separate from captions, every
on-screen element switchable with QA SKIPPED (not PASS) when off. Stdlib tests + engine-level tests that skip when the
engine source (gfx_ass / editplan) is not on the path."""
import copy, os, sys, unittest
from bulk import spec as SP, spec_apply as SA, titles as TT, qa_output as Q, caption_styles as CS
from bulk.tests.test_placement import c5_rec
from bulk.tests.test_spec_apply import plan, fake_gfx

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
C5_SCREEN = ("FearBuck @FearedBuck xQc filmed himself wearing a motion capture suit while testing his new ping pong game. "
             "Keyph/ContentForge: Here's the game he made with the MOCAP. XQC TRIES HIS NEW AI VIBE CODED GAME")
C5_SPOKEN = ("The super cut back end. Ready? Okay. Now we're going to do the super special. This is crazy. Bro, it's honestly "
             "so cool to see streamers getting into")
C5 = {"spoken": C5_SPOKEN, "screen": C5_SCREEN}
LEX = TT.lexicon("tjr")


class Gate(unittest.TestCase):
    def test_generic_rejected(self):
        for t in ("THIS IS CRAZY", "THIS SETUP IS HONESTLY CRAZY", "You know what's insane, though?", "OH MY GOD.",
                  "Bro this is honestly so cool", "Wait for it, this is insane"):
            v = TT.evaluate(t, C5, None, LEX); self.assertFalse(v["ok"], (t, v))

    def test_specific_supported_accepted(self):
        for t in ("xQc made a ping pong game you play in a mocap suit", "xQc filmed himself in a mocap suit playing ping pong"):
            v = TT.evaluate(t, C5, None, LEX); self.assertTrue(v["ok"], (t, v)); self.assertIn("xQc", v["concrete"])

    def test_no_lies(self):
        v = TT.evaluate("xQc made $5M from his ping pong game", C5, None, LEX)
        self.assertFalse(v["ok"]); self.assertTrue(any("number not said or shown" in r for r in v["reasons"]))
        v = TT.evaluate("Logan Paul plays xQc's ping pong game", C5, None, LEX)
        self.assertTrue(any("name not said or shown" in r for r in v["reasons"]))
        ev = {"screen": "Breckie Hill reveals she has $12,000,000 invested in Anthropic 6 or 7 months ago"}
        self.assertTrue(TT.evaluate("Breckie Hill says she has $12M sitting in Anthropic", ev, None, LEX)["ok"])   # $12M == $12,000,000

    def test_length_and_emoji_rules(self):
        long = "xQc filmed himself wearing a full motion capture suit while testing his brand new ping pong game today"
        self.assertTrue(any("too long" in r for r in TT.evaluate(long, C5, None, LEX)["reasons"]))
        self.assertTrue(any("emoji" in r for r in TT.evaluate("xQc made a mocap ping pong game 🤯", C5, None, LEX)["reasons"]))
        self.assertTrue(TT.evaluate("xQc made a mocap ping pong game 🤯", C5, dict(TT.DEFAULT_RULES, emoji_max=1), LEX)["ok"])
        S = SP.resolve("tjr", "facecam_screen", "title.rules.max_words=6")
        self.assertFalse(TT.evaluate("xQc made a ping pong game you play in a mocap suit", C5, TT.rules_of(S), LEX)["ok"])

    def test_candidates_from_clip(self):
        c = TT.candidates(C5, None, LEX)
        self.assertTrue(c); self.assertTrue(all(TT.evaluate(x["title"], C5, None, LEX)["ok"] for x in c))
        self.assertTrue(any("xQc" in x["title"] or "XQC" in x["title"] for x in c))
        self.assertEqual(TT.candidates({"spoken": "this is crazy bro honestly"}, None, LEX), [])

    def test_recase_keeps_names(self):
        self.assertEqual(TT.recase("XQC MADE A PING PONG GAME", "sentence", LEX["entities"]), "xQc made a ping pong game")
        self.assertEqual(TT.recase("breckie hill has $12m in anthropic", "sentence", LEX["entities"]), "Breckie Hill has $12m in Anthropic")

    def test_render_gate_replaces_or_drops(self):
        S = SP.resolve("tjr", "facecam_screen")
        p = plan(); p["graphics"][0]["params"]["lines"] = ["THIS IS CRAZY"]
        P, rep = SA.apply(p, S, c5_rec(), fonts_ok={"Montserrat Bold"})
        self.assertNotIn("title_box", [g["id"] for g in P["graphics"]]); self.assertTrue(rep["title"]["action"].startswith("dropped"))
        p["title_evidence"] = C5_SCREEN
        P, rep = SA.apply(p, S, c5_rec(), fonts_ok={"Montserrat Bold"})
        t = next(g for g in P["graphics"] if g["id"] == "title_box"); self.assertEqual(rep["title"]["action"], "replaced")
        self.assertIn("xQc", t["text"]); self.assertNotIn("title_evidence", P)               # evidence never reaches the engine
        P, rep = SA.apply(p, SP.resolve("tjr", "facecam_screen", "title.rules.on_reject=keep"), c5_rec())
        self.assertEqual(next(g for g in P["graphics"] if g["id"] == "title_box")["text"], "This is crazy")


class Styles(unittest.TestCase):
    def setUp(self):
        sys.modules["gfx_ass"] = self.G = fake_gfx(); CS.configure(SP.resolve("tjr", "facecam_screen")["_registry"], {"Montserrat Bold"})

    def tearDown(self): CS.configure()

    def test_title_and_caption_fonts_differ(self):
        S = SP.resolve("tjr", "facecam_screen")
        self.assertEqual(SP.effective_font(S, "title"), "montserrat_bold"); self.assertEqual(SP.effective_font(S, "captions"), "engine")
        with self.assertRaises(SP.SpecError) as e: SP.resolve("tjr", "facecam_screen", "captions.enabled=true,title.font=engine")
        self.assertIn("share the font", str(e.exception))
        SP.resolve("tjr", "facecam_screen", "captions.enabled=true,title.font=engine,title.distinct_from_captions=false")     # explicit opt-out works
        SP.resolve("tjr", "facecam_screen", "title.font=engine,captions.enabled=false")                 # no captions: no clash
        with self.assertRaises(SP.SpecError): SP.resolve("_default", None, "captions.style=clean_white,captions.font=Montserrat Bold")

    def test_title_draws_own_style(self):
        g = {"id": "title_box", "text": "xQc made a ping pong game you play in a mocap suit", "t0": 0, "t1": 20, "yc": 700, "style": "clean_card"}
        box, txt, txt2 = CS.title_box(g, self.G)                                      # card + one event per line (2 lines)
        self.assertIn("\\p1", box); self.assertIn("\\fnMontserrat\\b700", txt); self.assertNotIn("\\fnF", txt)
        self.assertIn("\\c&HFFFFFF&", txt2)
        x0, y0, w, h = CS.title_geometry(g, self.G)["box"]; self.assertTrue(x0 >= 20 and x0 + w <= 1060 and h < 260, (x0, w, h))
        g2 = dict(g, style="soft_shadow"); box2 = CS.title_box(g2, self.G)
        self.assertFalse(any("\\p1" in x for x in box2)); self.assertIn("\\blur", box2[0])   # shadow style: no card
        g3 = dict(g, ucl={"font": "Inter", "colour": {"text": "yellow"}, "background": "none"})
        t3 = CS.title_box(g3, self.G)[-1]; self.assertIn("\\fnDejaVu Sans", t3); self.assertIn("Inter", CS.MISSING_FONTS)  # not installed -> DejaVu, never caption font
        self.assertIn(CS.PALETTE["yellow"], t3)

    def test_long_title_never_overflows(self):
        g = {"id": "title_box", "text": "word " * 40, "t0": 0, "t1": 5, "yc": 700, "max_lines": 2}
        m = CS.title_geometry(g, self.G); self.assertLessEqual(len(m["lines"]), 2); self.assertTrue(m["lines"][-1].endswith("\u2026"))
        self.assertTrue(m["box"][0] >= 20 and m["box"][0] + m["box"][2] <= 1060)

    def test_caption_look_keys(self):
        S = SP.resolve("tjr", "facecam_screen", "captions.enabled=true,captions.style=clean_white,captions.size=70,captions.colour.text=yellow,captions.background=box")
        P, rep = SA.apply(plan(), S, c5_rec(), fonts_ok={"Montserrat Bold", "Montserrat ExtraBold"})
        sp = CS._style("clean_white", P["captions"]); self.assertEqual(sp["size"], 70); self.assertEqual(sp["colours"]["text"], "yellow"); self.assertTrue(sp["box"])
        S = SP.resolve("tjr", "facecam_screen", "captions.enabled=true,captions.size=70")
        _, rep = SA.apply(plan(), S, c5_rec()); self.assertTrue(any("captions.size" in u for u in rep["unhonoured"]))   # engine style


ALL_GFX = [{"id": "headline", "t0": 0, "t1": 3.8, "params": {"lines": ["CHAT WATCHED HIM TURN $500", "INTO $40,000 ON ONE NVIDIA TRADE"]}},
           {"id": "progress_bar", "t0": 0, "t1": 22.08, "params": {"y": 608}},
           {"id": "name_tag", "t0": 0, "t1": 5, "params": {"name": "Name", "sub": "sub"}},
           {"id": "meter", "t0": 1, "t1": 4, "params": {"label": "RISK", "from": 10, "y": 830}},
           {"id": "number_pop", "text": "+$40,000", "t0": 5, "t1": 6.5},
           {"id": "quote_line", "text": "one trade", "t0": 0, "t1": 22},
           {"id": "end_card", "t0": 20, "t1": 22.08, "params": {"lines": ["FOLLOW"]}},
           {"id": "emoji_inline", "t0": 2, "t1": 3, "params": {"png": "/tmp/x.png", "x": 10, "y": 10, "size": 40}},
           {"id": "flash", "t0": 6, "t1": 6.2, "params": {}},
           {"id": "zoom_punch", "t0": 7, "t1": 7.4, "params": {"amount": 0.08}},
           {"id": "splash_insert", "t0": 8, "t1": 9, "params": {}}]


def full_plan():
    p = plan(); p["graphics"] = copy.deepcopy(ALL_GFX); return p


class Toggles(unittest.TestCase):
    def ids(self, ov):
        S = SP.resolve("tjr", "facecam_screen", "captions.enabled=true," + ov)       # tjr default captions off; switches tested from on
        P, rep = SA.apply(full_plan(), S, c5_rec(), fonts_ok={"Montserrat Bold"}); return P, rep

    def test_each_switch_removes_its_element(self):
        P0, _ = self.ids("name_tag.enabled=true,number_pop.enabled=true,quote_line.enabled=true,end_card.enabled=true")
        base = {g["id"] for g in P0["graphics"]}
        self.assertEqual(base, set(SP.GRAPHIC_SWITCHES) | {"title_box"}); self.assertIn("captions", P0)
        on = "name_tag.enabled=true,number_pop.enabled=true,quote_line.enabled=true,end_card.enabled=true"
        for gid in SP.GRAPHIC_SWITCHES:
            P, rep = self.ids(on.replace(f"{gid}.enabled=true", "") + f",{gid}.enabled=false")
            ids = {g["id"] for g in P["graphics"]}
            self.assertNotIn(gid, ids, gid); self.assertEqual(ids, base - {gid}, gid)
        P, _ = self.ids(on + ",title.enabled=false"); self.assertNotIn("title_box", {g["id"] for g in P["graphics"]}); self.assertIn("captions", P)
        P, _ = self.ids(on + ",captions.enabled=false"); self.assertNotIn("captions", P); self.assertIn("title_box", {g["id"] for g in P["graphics"]})
        P, rep = self.ids(on + ",overlays.enabled=false"); self.assertEqual(P["graphics"], []); self.assertNotIn("captions", P)

    def test_every_switch_is_a_spec_key_and_documented(self):
        D = SP._strip(SP.default_spec()); doc = open(os.path.join(REPO, "docs", "CAMPAIGN_SPEC.md"), encoding="utf-8").read() \
            if os.path.exists(os.path.join(REPO, "docs", "CAMPAIGN_SPEC.md")) else None
        for k in ("overlays", "captions", "title", "progress_bar") + SP.GRAPHIC_SWITCHES:
            self.assertIn("enabled", D[k], k)
            if doc: self.assertIn(f"{k}.enabled=", doc, k)

    def test_qa_skips_when_off(self):
        S = SP.resolve("tjr", "facecam_screen", "captions.enabled=false,title.enabled=false")
        P, _ = SA.apply(full_plan(), S, c5_rec())
        meta = {"compliance": {"render_checks": ["captions_exact"]}}
        self.assertEqual(Q.caption_layer(P, [], meta, S)["status"], "SKIPPED")
        t = Q.title_text(P, [], meta, S); self.assertEqual(t["status"], "SKIPPED"); self.assertIn("title.enabled=false", t["evidence"]["why"])
        eng = [{"id": "captions", "status": "PASS", "evidence": {"why": "no captions planned"}}, {"id": "audio", "status": "PASS"}]
        Q.not_applicable(eng, S, P)
        self.assertEqual(eng[0]["status"], "SKIPPED"); self.assertIn("captions.enabled=false", eng[0]["settled_by"]); self.assertEqual(eng[1]["status"], "PASS")
        on = [{"id": "captions", "status": "FAIL"}]; Q.not_applicable(on, SP.resolve("tjr", "facecam_screen"), plan())
        self.assertEqual(on[0]["status"], "FAIL")                                          # captions on: engine verdict untouched
        S2 = SP.resolve("tjr", "facecam_screen", "overlays.enabled=false"); P2, _ = SA.apply(full_plan(), S2, c5_rec())
        eng = [{"id": "captions", "status": "PASS"}]; Q.not_applicable(eng, S2, P2); self.assertEqual(eng[0]["status"], "SKIPPED")

    def test_qa_title_text_support(self):
        S = SP.resolve("tjr", "facecam_screen")
        P = {"graphics": [{"id": "title_box", "text": "xQc made a ping pong game you play in a mocap suit"}], "director": {"beats": [{"s": 0, "e": 30}]}}
        words = [{"w": w, "s": i * 0.3, "e": i * 0.3 + 0.2} for i, w in enumerate(C5_SPOKEN.split())]
        self.assertEqual(Q.title_text(P, words, {}, S, C5_SCREEN)["status"], "PASS")
        self.assertEqual(Q.title_text(P, words, {}, S, "")["status"], "REVIEW")         # not shown / said -> REVIEW, never PASS
        self.assertEqual(Q.title_text(P, words, {"title_evidence": C5_SCREEN}, S, "")["status"], "PASS")
        P["graphics"][0]["text"] = "This is crazy"; self.assertEqual(Q.title_text(P, words, {}, S, C5_SCREEN)["status"], "REVIEW")


class EngineFilters(unittest.TestCase):
    """Switched-off element -> no filter / ASS line in the engine's real ffmpeg graph (needs the engine source)."""
    def setUp(self):
        self._prev = sys.modules.get("gfx_ass")
        if self._prev is not None and not hasattr(self._prev, "FONT"): sys.modules.pop("gfx_ass")   # other tests' stand-in
        try:
            import editplan, gfx_ass  # noqa
        except Exception: self.skipTest("engine source not on the path")
        self.E, self.G = editplan, gfx_ass
        f = os.path.join(REPO, "fonts", "Montserrat-Bold.ttf")
        if not os.path.exists(gfx_ass.FONT):
            if not os.path.exists(f): self.skipTest("no font file for engine text metrics")
            self._font = gfx_ass.FONT; gfx_ass.FONT = f; gfx_ass._M.clear(); gfx_ass.text_w.__defaults__ = (f,)
        CS.configure(SP.resolve("tjr", "facecam_screen")["_registry"], {"Montserrat Bold"}); CS.install(gfx_ass)

    def tearDown(self):
        if hasattr(self, "_font"): self.G.FONT = self._font; self.G._M.clear(); self.G.text_w.__defaults__ = (self._font,)
        if self._prev is not None: sys.modules["gfx_ass"] = self._prev

    def graph(self, ov):
        S = SP.resolve("tjr", "facecam_screen", ov)
        p = full_plan(); p["graphics"] = [g for g in p["graphics"] if g["id"] not in ("splash_insert", "emoji_inline")]   # need Remotion / a png
        p["video"] = [{"id": "main", "mode": "region", "source": "main", "region": {"x": 0, "y": 0, "w": 1080, "h": 1920},
                       "clips": [{"in": 0, "out": 22.08, "at": 0}]}]
        p["sources"] = {"main": {"path": "/tmp/none.mp4"}}
        p["audio"] = {"layers": [{"source": "main", "clips": [{"in": 0, "out": 22.08, "at": 0}]}]}
        P, _ = SA.apply(p, S, c5_rec(), fonts_ok={"Montserrat Bold"})
        import tempfile
        d = tempfile.mkdtemp(); argv = self.E.build_ffmpeg(P, os.path.join(d, "o.mp4"), tmpdir=d)
        fg = argv[argv.index("-filter_complex") + 1]
        ass = "".join(open(os.path.join(d, x)).read() for x in os.listdir(d) if x.endswith(".ass"))
        return fg, ass

    def test_filters_follow_switches(self):
        on = "name_tag.enabled=true,number_pop.enabled=true,quote_line.enabled=true,end_card.enabled=true"
        fg, ass = self.graph(on)
        self.assertIn("overlay=x='-overlay_w", fg); self.assertIn("colorchannelmixer", fg); self.assertIn("zoompan", fg)
        self.assertIn("\\fnMontserrat", ass); self.assertIn("\\p1", ass)                     # title card in its own font
        for ov, gone, where in (("progress_bar.enabled=false", "overlay=x='-overlay_w", "fg"), ("flash.enabled=false", "colorchannelmixer", "fg"),
                                ("zoom_punch.enabled=false", "zoompan", "fg"), ("title.enabled=false", "\\fnMontserrat", "ass"),
                                ("number_pop.enabled=false", "+$40,000", "ass"), ("quote_line.enabled=false", '"one trade"', "ass")):
            fg2, ass2 = self.graph(on + "," + ov)
            self.assertNotIn(gone, fg2 if where == "fg" else ass2, ov)
        fg3, ass3 = self.graph(on + ",overlays.enabled=false")
        self.assertNotIn("ass=", fg3); self.assertNotIn("overlay=x='-overlay_w", fg3)


if __name__ == "__main__":
    unittest.main()
