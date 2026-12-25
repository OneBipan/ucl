"""Fixes of the run-51808525751 defects (2026-12-25), repo renderer path:
 c4 end 0.05 s after 'what?' with the next word bleeding in -> cuts.ending.snap (end / start to the nearest clean pause)
 c5 chart column 1126 px in a 1080 px window -> framing.zoom.min_fit (shown whole, page-colour fill); content_centered
    read the chart's cursor lines as dividers -> is_chart (a light price chart is no page; pages keep being measured)
 c1 5 px near-white top band -> render_bridge.frame_border + face_crop drawn without the border
 FAIL clips had no public still -> bulk.yml stills for FAIL
 title over the tweet -> text_placement counts page_text; owner-written titles are not judged by the hook gate."""
import json, os, unittest
from bulk import endings as EN, spec as SP, qa_output as Q, render_bridge as RB

try:
    import numpy as np
except Exception: np = None
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WS = [{"w": "And", "s": 0.5, "e": 0.7}, {"w": "she", "s": 0.75, "e": 1.0}, {"w": "was", "s": 1.05, "e": 1.3}, {"w": "rich.", "s": 1.35, "e": 1.8},
      {"w": "Like", "s": 2.3, "e": 2.5}, {"w": "what?", "s": 2.55, "e": 3.0}, {"w": "No", "s": 3.0, "e": 3.3}, {"w": "way.", "s": 3.3, "e": 3.6},
      {"w": "Okay", "s": 4.4, "e": 4.7}]


def mini_plan(a, b, D=None):
    D = D if D is not None else round(b - a, 3)
    return {"duration": D, "video": [{"clips": [{"in": a, "out": b, "at": 0.0}], "layout": {"panel": {"win": {"segs_out": [{"t0": 0.0, "t1": D, "keys": [[0.0, 10, 20], [D, 10, 20]]}]}, "keys": [[0.0, 10, 20]]},
                                                                                "cam": {"cam_keys": [[0.0, 1, 2]]}}}],
            "audio": {"layers": [{"clips": [{"in": a, "out": b, "at": 0.0}]}], "sfx": [], "bleeps": []},
            "director": {"beats": [{"s": a, "e": b, "at": 0.0}]}, "graphics": [{"id": "title_box", "t0": 0, "t1": D}, {"id": "flash", "t0": 1.0, "t1": 1.1}]}


class TestSnap(unittest.TestCase):
    S = SP.resolve("tjr", "facecam_screen", "render.engine=repo,cuts.min_len=1")

    def test_end_inside_word_moves_to_a_clean_sentence_end(self):
        P = mini_plan(0.4, 3.05); r = EN.snap_plan(P, WS, self.S)
        self.assertIn("cut inside a word", r["end"]["problems"]); self.assertTrue(r["end"]["complete"])
        self.assertAlmostEqual(P["director"]["beats"][0]["e"], 2.05, places=2)       # after 'rich.' + tail, before 'Like' - guard
        self.assertEqual(EN.end_problems(WS, P["director"]["beats"][0]["e"], EN.params(self.S)), [])
        self.assertAlmostEqual(P["duration"], 1.65, places=2); self.assertAlmostEqual(P["graphics"][0]["t1"], 1.65, places=2)

    def test_bleed_with_no_room_and_min_len_kept(self):
        S = SP.resolve("tjr", "facecam_screen", "render.engine=repo,cuts.min_len=10")
        P = mini_plan(0.4, 3.05); r = EN.snap_plan(P, WS, S)
        self.assertEqual(P["duration"], 2.65); self.assertNotIn("applied_s", r["end"])       # never shorter than cuts.min_len

    def test_clean_end_untouched(self):
        P = mini_plan(0.4, 2.05); r = EN.snap_plan(P, WS, self.S)
        self.assertEqual(r["end"]["why"], "clean"); self.assertEqual(P["duration"], 1.65)

    def test_start_inside_word_shifts_everything(self):
        P = mini_plan(2.4, 4.3); r = EN.snap_plan(P, WS, self.S)
        self.assertIn("start inside a word", r["start"]["problems"]); new = r["start"]["new"]
        self.assertTrue(1.88 - 1e-6 <= new <= 2.24 + 1e-6, new)                              # in the pause before 'Like', clean of 'rich.'
        d = new - 2.4
        self.assertAlmostEqual(P["video"][0]["clips"][0]["in"], new, places=2); self.assertAlmostEqual(P["duration"], 1.9 - d, places=2)
        self.assertEqual(P["video"][0]["layout"]["panel"]["win"]["segs_out"][0]["t0"], 0.0)

    def test_shift_and_extend_helpers(self):
        P = mini_plan(1.0, 6.0); EN.shift_plan_start(P, 0.5)
        self.assertEqual(P["video"][0]["clips"][0]["in"], 1.5); self.assertEqual(P["duration"], 4.5); self.assertEqual(P["graphics"][1]["t0"], 0.5)
        self.assertEqual(P["graphics"][0]["t1"], 4.5)
        self.assertEqual(EN.extend_plan_end(P, 0.4), 0.4); self.assertEqual(P["video"][0]["clips"][0]["out"], 6.4); self.assertEqual(P["duration"], 4.9)
        self.assertEqual(EN.shift_plan_start(mini_plan(0.2, 3.0), -0.5), 0.0)            # no source before 0

    def test_off_on_engine_default(self):
        self.assertFalse(SP.resolve("_default", None)["cuts"]["ending"]["snap"]["enabled"])
        self.assertEqual(EN.snap_plan(mini_plan(0.4, 3.05), WS, SP.resolve("_default", None))["why"], "off")


class TestChart(unittest.TestCase):
    def setUp(self):
        if np is None: self.skipTest("numpy missing")

    def chart(self, W=1080, H=1000, axis=900):
        p = np.full((H, W), 254, np.float32)
        for y in (100, 260, 420, 590, 760):
            p[y:y + 2, 0:axis] = 120                                   # price lines ending at the axis
        for y in range(20, H - 20, 32):
            p[y:y + 9, axis + 6:axis + 30] = 60                         # axis labels at a regular pitch
        p[:, 430:432] = 150; p[:, 455:458] = 30                          # cursor / crosshair lines
        for x in range(40, 860, 7): p[300 + (x % 90):360 + (x % 90), x:x + 2] = 40   # candles
        return p

    def page(self, W=1080, H=1000):
        p = np.full((H, W), 254, np.float32)
        for k, y in enumerate(range(40, H - 40, 34)):
            if k % 6 == 5: p[y:y + 1, 20:1060] = 200; continue          # post separators
            p[y:y + 14, 40:40 + (600 + 31 * k) % 980] = 40               # text lines
        p[:, 10:12] = 200; p[:, 1066:1068] = 200                        # column borders
        return p

    def test_chart_vs_page(self):
        self.assertTrue(Q.is_chart(self.chart())); self.assertFalse(Q.is_chart(self.page()))
        p = self.chart(); p[:, 905:] = 254                               # no labelled axis behind the lines: not a chart
        self.assertFalse(Q.is_chart(p))

    def test_content_centered_skips_chart_frames_only(self):
        im = np.stack([np.vstack([np.full((840, 1080), 90, np.float32), self.chart(H=1080)])] * 3, axis=2).astype(np.uint8)
        r = Q.content_centered([(1.0, im), (2.0, im)], 840)
        self.assertEqual(r["status"], "SKIPPED"); self.assertTrue(all(f.get("chart") for f in r["evidence"]["frames"]))
        pg = self.page(H=1080); pg[:, 600:1080] = 254                    # an off-centre page is still measured: REVIEW
        im2 = np.stack([np.vstack([np.full((840, 1080), 90, np.float32), pg])] * 3, axis=2).astype(np.uint8)
        self.assertEqual(Q.content_centered([(1.0, im2), (2.0, im2)], 840)["status"], "REVIEW")


class TestQaText(unittest.TestCase):
    def test_text_placement_page_text_and_items(self):
        fr = {"spec_applied": [{"clip": "x_c1.mp4", "placement": {"title": {"band": [700, 850], "over": ["page_text"], "mode": "auto_avoid:least_covered",
                                                                              "level": "auto_avoid", "moved_px": 120, "requested": 800, "busy": 0.2}}}]}
        r = Q.text_placement(fr, "x_c1.mp4"); self.assertEqual(r["status"], "REVIEW"); self.assertIn("title over page_text", r["evidence"]["issues"])
        fr["spec_applied"][0]["placement"]["title"]["over"] = []
        self.assertEqual(Q.text_placement(fr, "x_c1.mp4")["status"], "PASS")
        fr["spec_applied"][0]["placement"]["items"] = [{"item": "item1", "band": [10, 50], "over": ["face_cam"]}]
        self.assertEqual(Q.text_placement(fr, "x_c1.mp4")["status"], "REVIEW")

    def test_owner_title_not_judged(self):
        P = {"graphics": [{"id": "title_box", "text": "crazy", "owner_text": True}]}
        r = Q.title_text(P, [], {}, SP.resolve("tjr", "facecam_screen"))
        self.assertEqual(r["status"], "SKIPPED"); self.assertIn("owner-written", r["evidence"]["why"])

    def test_output_format_check_registered(self):
        from bulk import qa_registry as QR
        self.assertIn("output_format", QR.ids())
        with open(Q.__file__, encoding="utf-8") as f: self.assertIn('c("output_format", "REVIEW"', f.read())


class TestBridge(unittest.TestCase):
    def test_frame_border(self):
        if np is None: self.skipTest("numpy missing")
        rs = np.random.RandomState(0)
        g = [rs.randint(0, 255, (1080, 1920)).astype(np.uint8) for _ in range(5)]
        for x in g: x[0:3, :] = 251
        self.assertEqual(RB.frame_border(g), {"top": 3})
        g2 = [x.copy() for x in g]
        for x in g2: x[0:200, :] = 251                                    # a wide flat area (sky): no border
        self.assertEqual(RB.frame_border(g2), {})

    def test_page_fill_fit(self):
        f = RB.fit_tail("a", "b", 1138, 1064, 1080, 1080, {"s": 0.949, "fill": "page", "color": [254, 254, 254]})
        self.assertEqual(len(f), 1); self.assertIn("pad=1080:1080", f[0]); self.assertIn("0xFEFEFE", f[0])
        self.assertIn("boxblur", "".join(RB.fit_tail("a", "b", 600, 900, 1080, 1080, {"s": 1.2})))

    def test_placement_from_render(self):
        RB.STATE["applied"] = [{"clip": "x_c1.mp4", "placement": {"title": {"mode": "free_band"}}}]
        RB.placement_from_render("x_c1.mp4", {"text": {"resolved": [{"kind": "title", "cy": 600, "band": [520, 680], "mode": "moved", "over": ["text"],
                                                                     "why": "w", "moved_px": 100, "requested": 700, "busy": 0.0}]}})
        t = RB.STATE["applied"][0]["placement"]["title"]
        self.assertEqual((t["y"], t["mode"], t["over"]), (600, "auto_avoid:moved", ["extra"]))

    def test_min_fit_gated_to_repo(self):
        with open(os.path.join(REPO, "bulk", "render_bridge.py"), encoding="utf-8") as f: src = f.read()
        self.assertIn('STATE.get("render_engine") != "repo" and float(((cfg.get("zoom") or {}).get("min_fit", 1.0))) < 1.0', src)


class TestWorkflow(unittest.TestCase):
    def test_fail_clips_get_public_stills(self):
        p = os.path.join(REPO, ".github", "workflows", "bulk.yml")
        if not os.path.exists(p): self.skipTest(".github not checked out (CI sparse checkout)")
        with open(p, encoding="utf-8") as f: y = f.read()
        self.assertIn('{ [ "$PUB" = REVIEW ] || [ "$PUB" = FAIL ]; }', y)
        self.assertIn("_fail_at_${T}s.jpg", y); self.assertIn('"$P/${FID}_c${N}_${LOW}.jpg"', y)
        self.assertNotIn("clip.enc\n          path: ${{ runner.temp }}/pub", y)          # encrypted outputs never go public


if __name__ == "__main__":
    unittest.main()
