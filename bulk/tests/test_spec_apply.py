"""Spec -> plan transform (bulk/spec_apply.py) and caption style registry (stdlib only)."""
import copy, os, sys, types, unittest
from bulk import spec as SP, spec_apply as SA, caption_styles as CS
from bulk.tests.test_placement import c5_rec

WORDS = [{"w": w, "s": i * 0.4, "e": i * 0.4 + 0.35} for i, w in enumerate("we made so much money today and it was crazy.".split())]


def plan(seam=614):
    return {"output": {"w": 1080, "h": 1920, "fps": 60}, "duration": 22.08, "sources": {"main": {"path": "/x/tjr_s1_1304.mp4"}},
            "video": [{"layout": {"id": "split", "cam": {"seam": seam}, "panel": {"win": {"x": 602, "y": 34, "w": 606, "h": 732, "pad": False}}}}],
            "captions": {"plate": True, "style": "seam_highlight", "words": WORDS, "y": seam, "red": ["MONEY", "CRAZY", "TODAY"]},
            "graphics": [{"id": "headline", "t0": 0, "t1": 3.8, "params": {"lines": ["CHAT WATCHED HIM TURN $500", "INTO $40,000 ON ONE NVIDIA TRADE"]}},
                         {"id": "progress_bar", "t0": 0, "t1": 22.08, "params": {"y": 608}},
                         {"id": "name_tag", "t0": 0, "t1": 22.08, "params": {"name": "X"}}],
            "director": {"beats": [{"s": 0, "e": 4.4, "at": 0}]}}


class Apply(unittest.TestCase):
    def test_tjr_c5(self):
        S = SP.resolve("tjr", "facecam_screen", "captions.enabled=true")      # tjr default: captions off (owner 2026-12-23)
        P, rep = SA.apply(plan(), S, c5_rec(), fonts_ok=set())
        ids = [g["id"] for g in P["graphics"]]
        self.assertNotIn("name_tag", ids); self.assertIn("progress_bar", ids); self.assertIn("title_box", ids); self.assertNotIn("headline", ids)
        t = next(g for g in P["graphics"] if g["id"] == "title_box")
        self.assertEqual(t["t1"], 22.08); self.assertIn("yc", t)
        self.assertEqual(P["captions"]["style"], "seam_highlight"); self.assertNotIn("ucl_style", P["captions"])
        self.assertEqual(len(P["captions"]["red"]), 2)                       # red_cap
        self.assertNotIn("emoji", P["captions"])                              # tjr: llm_tag only, planner tagged none
        pc, pt = rep["placement"]["captions"], rep["placement"]["title"]
        self.assertFalse(set(pc["over"]) & {"face_cam", "focus"}, pc)       # captions never over a face or the focus target
        self.assertNotIn("face_cam", pt["over"])                             # title never over a face

    def test_tjr_focus_layout_title_cam_captions_seam(self):
        from bulk.tests.test_placement import focus_rec
        S = SP.resolve("tjr", "facecam_screen", "captions.enabled=true")
        P, rep = SA.apply(plan(612), S, focus_rec(), fonts_ok={"Montserrat Bold"})
        pc, pt = rep["placement"]["captions"], rep["placement"]["title"]
        self.assertEqual(pt["level"], "over_seam"); self.assertLessEqual(pt["band"][0], 612)
        for r in (pc, pt): self.assertFalse(set(r["over"]) & {"face_cam", "focus", "face_window"}, r)
        self.assertTrue(pc["band"][0] >= pt["band"][1] or pc["band"][1] <= pt["band"][0], (pc, pt))
        self.assertEqual(rep["unhonoured"], [])

    def test_captions_off_keeps_title(self):
        S = SP.resolve("tjr", "facecam_screen", "captions.enabled=false")
        P, rep = SA.apply(plan(), S, c5_rec())
        self.assertNotIn("captions", P); self.assertIn("title_box", [g["id"] for g in P["graphics"]])

    def test_title_off_and_graphics_off(self):
        S = SP.resolve("tjr", "facecam_screen", "title.enabled=false,progress_bar.enabled=false")
        P, _ = SA.apply(plan(), S, c5_rec())
        self.assertEqual([g["id"] for g in P["graphics"]], [])

    def test_registry_style_and_overrides(self):
        S = SP.resolve("tjr", "facecam_screen", "captions.enabled=true,captions.style=bold_box_pop,captions.words_per_page=2,captions.case=sentence,captions.emoji.source=keywords")
        P, rep = SA.apply(plan(), S, c5_rec(), fonts_ok=set())
        c = P["captions"]; self.assertEqual(c["ucl_style"], "bold_box_pop"); self.assertEqual(c["ucl"]["words_per_page"], 2)
        self.assertEqual(c["emoji"].get("MONEY"), "💰")
        self.assertTrue(any("poppins_black" in u for u in rep["unhonoured"]))   # font not installed -> listed

    def test_engine_style_lists_unhonoured(self):
        S = SP.resolve("tjr", "facecam_screen", "captions.enabled=true,captions.words_per_page=5,captions.animation=bounce")
        _, rep = SA.apply(plan(), S, c5_rec())
        self.assertTrue(any("words_per_page" in u for u in rep["unhonoured"])); self.assertTrue(any("animation" in u for u in rep["unhonoured"]))

    def test_reserved_and_missing_content_listed(self):
        S = SP.resolve("tjr", "facecam_screen", "watermark.enabled=true,number_pop.enabled=true")
        _, rep = SA.apply(plan(), S, c5_rec())
        self.assertTrue(any(u.startswith("watermark") for u in rep["unhonoured"])); self.assertTrue(any(u.startswith("number_pop") for u in rep["unhonoured"]))

    def test_no_geometry_keeps_seam_rule(self):
        S = SP.resolve("tjr", "facecam_screen", "captions.enabled=true")
        P, rep = SA.apply(plan(840), S, None)
        self.assertEqual(P["captions"]["y"], 840)
        t = next(g for g in P["graphics"] if g["id"] == "title_box"); self.assertNotIn("yc", t); self.assertEqual(t["y"], 1050)

    def test_title_emoji_and_case(self):
        S = SP.resolve("tjr", "facecam_screen", "title.emoji.enabled=true,title.case=sentence")
        P, _ = SA.apply(plan(), S, c5_rec())
        t = next(g for g in P["graphics"] if g["id"] == "title_box")
        self.assertEqual(t["text"], "Chat watched him turn $500 into $40,000 on one Nvidia trade"); self.assertEqual(t["emoji"], ["📈"]); self.assertTrue(t["emoji_on"])

    def test_input_plan_untouched(self):
        p = plan(); q = copy.deepcopy(p); SA.apply(p, SP.resolve("tjr", "facecam_screen"), c5_rec()); self.assertEqual(p, q)


def fake_gfx():
    G = types.ModuleType("gfx_ass"); G.FAM = "F"
    G.T = lambda t: f"0:00:{max(0, t):05.2f}"; G.esc = lambda s: s.replace("\\", "\\\\").replace("{", "(").replace("}", ")")
    G.fs = lambda px: round(px * 1.2, 1); G.fix_words = lambda w: list(w); G.text_w = lambda txt, px: len(txt) * px * 0.5
    G.captions = lambda cap, dur, hide=(), W=1080, emoji_png=None: (["SEAM"], [])
    G.caption_cues = lambda cap, dur, hide=(): []
    G.build = lambda plan, path, W=1080, H=1920: (open(path, "w").write("[V4+ Styles]\nStyle: Cap\n\n[Events]\n") and path, [])
    return G


class Styles(unittest.TestCase):
    def setUp(self):
        sys.modules["gfx_ass"] = self.G = fake_gfx(); CS.configure(); CS.install(self.G)

    def tearDown(self): CS.configure()

    def test_new_styles_registered(self):
        for st in ("clean_white", "bold_box_pop", "minimal_lower", "karaoke_pop", "boxed"): self.assertIn(st, CS.STYLES)
        self.assertNotIn("seam_highlight", CS.STYLES)

    def test_each_new_style_draws(self):
        png = lambda e: f"/tmp/{ord(e[0])}.png"
        for st in CS.STYLES:
            cap = {"style": "seam_highlight", "ucl_style": st, "words": WORDS, "y": 900, "ucl": {"emoji": {"enabled": True}}}
            l, ems = CS.draw(cap, 5, emoji_png=png)
            self.assertTrue(l, st)
            if CS.SPEC[st].get("emoji") != "none": self.assertTrue(ems, st)        # 'money' -> 💰 overlay
            for e in ems: self.assertTrue({"png", "x", "y", "size", "t0", "t1"} <= set(e))

    def test_font_tag_only_when_installed(self):
        cap = {"ucl_style": "clean_white", "words": WORDS}
        self.assertNotIn("\\fnPlus Jakarta", CS.draw(cap, 5)[0][0]); self.assertIn("plus_jakarta_sans_extrabold", CS.MISSING_FONTS)
        CS.configure(None, {"Plus Jakarta Sans ExtraBold"}); self.assertIn("\\fnPlus Jakarta Sans ExtraBold\\b800", CS.draw(cap, 5)[0][0])   # family spelling = id

    def test_box_highlight_and_bounce(self):
        l, _ = CS.draw({"ucl_style": "bold_box_pop", "words": WORDS}, 5); self.assertIn("\\3c&H3CF55A&\\bord", l[0])
        l, _ = CS.draw({"ucl_style": "comic_bangers", "words": WORDS}, 5); self.assertIn("\\t(0,70,\\fscy124)", l[0])

    def test_case_and_words_override(self):
        l, _ = CS.draw({"ucl_style": "karaoke_pop", "words": WORDS, "ucl": {"case": "sentence", "words_per_page": 2}}, 5)
        self.assertIn("We", l[0]); self.assertNotIn("MADE", l[0])

    def test_title_emoji_overlay(self):
        g = {"id": "title_box", "text": "He turned $500 into $40k", "t0": 0, "t1": 20, "yc": 1200, "emoji": ["🤯"], "emoji_on": True}
        box, line = CS.title_box(g, self.G); self.assertIn("\\an5\\pos(540,1200)", line); self.assertIn("\\h\\h\\h\\h\\h", line)
        self.assertIn("\\p1", box); x0, y0, w, h = CS.title_geometry(g, self.G)["box"]; self.assertTrue(x0 >= 20 and x0 + w <= 1060, (x0, w))
        ov = CS.title_emoji(g, self.G, 1080, lambda e: "/tmp/e.png")
        self.assertEqual(len(ov), 1); self.assertTrue(540 < ov[0]["x"] < 1080 and 1100 < ov[0]["y"] < 1300)
        g2 = dict(g, text="Big win 💰 today", emoji_on=False); g2.pop("emoji")
        self.assertNotIn("💰", CS.title_box(g2, self.G)[0]); self.assertEqual(CS.title_emoji(g2, self.G, 1080, lambda e: "x"), [])

    def test_pick_emoji_prefix(self):
        self.assertEqual(CS.pick_emoji(["Laughing", "hard"]), ["😂"]); self.assertEqual(CS.pick_emoji(["nothing", "here"]), [])


if __name__ == "__main__":
    unittest.main()
