"""Focus target + per-segment crop (framing/focus.py, facecam_screen zoom fit_content). stdlib only; pixel helpers skip
without numpy."""
import unittest
from framing.interface import Box, Sample, Shot, OUT_W, OUT_H
from framing import focus as FO
from framing.registry import route

W, H = 1920, 1080
CAM = Box(0, 730, 617, 1080, "Image", 0.3)
FACE = Box(240, 830, 360, 990, "face")
PAGE = Box(616, 0, 1646, 1080, "Image", 0.46)                   # ScreenParser: one box for the whole X page (run 3)
SIDE = Box(1232, 0, 1646, 1080, "Side Bar", 0.4)
VID = Box(626, 170, 1170, 507, "Video", 0.3)                    # the post's video (c5, 544 px wide)
VID2 = Box(672, 640, 1170, 1000, "Video", 0.3)                  # another post's video further down
HDR = [Box(630, 66, 680, 112, "Avatar", 0.3), Box(690, 70, 900, 110, "Text", 0.3)]
CFG = {"zoom": {"mode": "fit_content", "max": 2.5, "min": 1.0, "margin_px": 16}, "include_header": True,
       "follow": {"mode": "targets", "pan_px_s": 600, "hold_px": 24}, "cam": {"max_frac": 0.42}}


def mk(regs_at, words=None, t_end=20):
    smp = [Sample(t, [CAM, *regs], [FACE]) for t, regs in regs_at]
    return Shot("f_s1", 0, t_end, W, H, smp, words or [])


class Select(unittest.TestCase):
    def test_page_wide_box_rejected(self):
        wide = Box(300, 0, 1900, 1080, "Image", 0.5)               # > 0.7 of the frame
        f = FO.select([CAM, wide], CAM, W, H)
        self.assertTrue(f is None or f["box"].w <= 0.7 * W, f)
        f = FO.select([CAM, PAGE, SIDE, VID], CAM, W, H)
        self.assertEqual(f["kind"], "Video")
        self.assertFalse(any(c["box"] == [616, 0, 1646, 1080] for c in f["candidates"]), "page box reaching over the sidebar is no target")

    def test_post_column_from_sidebar_box(self):
        f = FO.select([CAM, PAGE, SIDE], CAM, W, H)
        self.assertEqual(f["kind"], "Column")
        self.assertLessEqual(f["box"].x2, SIDE.x1); self.assertEqual(f["sidebar_x"], SIDE.x1)

    def test_post_column_from_whitespace_gap(self):
        n = int(PAGE.w); prof = [0.6] * n
        for i in range(1174 - 616, 1232 - 616): prof[i] = 0.01        # gap between main column and sidebar
        for i in range(1232 - 616, n): prof[i] = 0.25                 # sidebar cards
        col, how, sbx = FO.post_column(PAGE, [], W, prof)
        self.assertTrue(1165 <= col.x2 <= 1180, (col, how)); self.assertTrue(sbx and 1225 <= sbx <= 1240, sbx)
        self.assertIn("gap", how)

    def test_gap_tolerates_overlay(self):
        n = int(PAGE.w); prof = [0.6] * n
        for i in range(1174 - 616, 1232 - 616): prof[i] = 0.11        # caption text crossing the gap
        for i in range(1232 - 616, n): prof[i] = 0.3
        g = FO.find_gap(prof, 616)
        self.assertTrue(g and 1160 <= g[0] <= 1185, g)

    def test_no_sidebar_evidence_keeps_page(self):
        col, how, sbx = FO.post_column(Box(616, 0, 1180, 1080, "Image"), [], W, None)
        self.assertEqual((col.x1, col.x2, sbx), (616, 1180, None))

    def test_motion_picks_playing_video(self):
        f = FO.select([CAM, PAGE, SIDE, VID, VID2], CAM, W, H, motion={FO.key(VID2): 0.2, FO.key(VID): 0.0})
        self.assertEqual(FO.key(f["box"]), FO.key(VID2))
        f = FO.select([CAM, PAGE, SIDE, VID, VID2], CAM, W, H, motion={FO.key(VID2): 0.2, "_scroll": True})
        self.assertIn("Video", f["kind"])                              # a scroll is not a playing video: no motion bonus

    def test_cam_never_target(self):
        f = FO.select([CAM, Box(10, 740, 600, 1070, "Video")], CAM, W, H)
        self.assertIsNone(f)


class Crop(unittest.TestCase):
    A = OUT_W / (OUT_H - 612)

    def test_video_fully_visible_with_header(self):
        hdr = Box(626, 60, 1170, 170, "Header")
        c = FO.crop_for(VID, FO.union([VID, hdr]), CAM, W, H, self.A, zmax=2.5)
        self.assertTrue(c["fits"]); self.assertLessEqual(c["x"], VID.x1); self.assertGreaterEqual(c["x"] + c["w"], VID.x2)
        self.assertLessEqual(c["y"], hdr.y1); self.assertLessEqual(c["x"] + c["w"], SIDE.x1)   # no sidebar
        self.assertLessEqual(c["scale"], 2.5 + 1e-3); self.assertGreater(c["scale"], 1.7)
        self.assertAlmostEqual(c["w"] / c["h"], self.A, delta=0.01)

    def test_zoom_cap(self):
        small = Box(900, 300, 1100, 420, "Video")
        c = FO.crop_for(small, small, CAM, W, H, self.A, zmax=2.0)
        self.assertLessEqual(c["scale"], 2.0 + 1e-6); self.assertTrue(c["fits"])

    def test_never_includes_cam(self):
        v = Box(560, 600, 1000, 900, "Video")                           # touches the cam's column
        c = FO.crop_for(v, v, CAM, W, H, self.A, zmax=2.5)
        self.assertFalse(c["cam_overlap"])

    def test_wide_video_grows_cam_panel_to_stay_whole(self):
        v = Box(660, 150, 1640, 700, "Video")                           # 980 px video: at cam_h 612 the aspect would cut it
        r = route(mk([(1, [v]), (6, [v])]), cfg=CFG)
        s = r.window["segments"][0]
        self.assertTrue(s["target_whole"], s); self.assertFalse(s["video_cut"])
        self.assertGreater(r.cam_h, 612); self.assertLessEqual(r.cam_h, 840)


class Segments(unittest.TestCase):
    def it(self, t, b): return {"t": t, "focus": b}

    def test_split_on_target_change_and_cut_at_sentence(self):
        words = [{"w": "look", "s": 5.0, "e": 5.3}, {"w": "this.", "s": 5.4, "e": 5.8}, {"w": "And", "s": 6.6, "e": 6.8}, {"w": "now", "s": 6.9, "e": 7.2}]
        items = [self.it(1, VID), self.it(3, VID), self.it(5, VID), self.it(7, VID2), self.it(9, VID2), self.it(11, VID2)]
        sg = FO.build_segments(items, 0, 12, words)
        self.assertEqual(len(sg), 2)
        self.assertAlmostEqual(sg[1]["t0"], 6.2, delta=0.01); self.assertEqual(sg[1]["cut"], "sentence end")
        self.assertEqual(sg[0]["t0"], 0); self.assertEqual(sg[-1]["t1"], 12)

    def test_short_segment_merged(self):
        items = [self.it(1, VID), self.it(3, VID), self.it(4.2, VID2), self.it(5, VID), self.it(8, VID)]
        sg = FO.build_segments(items, 0, 10, [])
        self.assertTrue(all(s["t1"] - s["t0"] >= 2.0 for s in sg), [(s["t0"], s["t1"]) for s in sg])
        self.assertEqual(len(sg), 1)

    def test_small_drift_same_segment(self):
        moved = Box(VID.x1, VID.y1 + 30, VID.x2, VID.y2 + 30, "Video")
        sg = FO.build_segments([self.it(1, VID), self.it(4, moved)], 0, 6, [])
        self.assertEqual(len(sg), 1)


class Router(unittest.TestCase):
    def test_segments_through_router(self):
        regs1 = [PAGE, SIDE, VID, *HDR]; regs2 = [PAGE, SIDE, VID2]
        words = [{"w": "watch.", "s": 6.0, "e": 6.4}, {"w": "Then", "s": 7.2, "e": 7.4}]
        r = route(mk([(1, regs1), (3, regs1), (5, regs1), (8, regs2), (11, regs2), (14, regs2)], words, 16), cfg=CFG)
        segs = r.window["segments"]
        self.assertEqual(r.window["zoom"], "focus"); self.assertEqual(len(segs), 2)
        self.assertTrue(6.4 <= segs[1]["t0"] <= 7.2, segs[1]["t0"])
        for s in segs:
            self.assertLessEqual(s["scale"], 2.5 + 1e-3); self.assertTrue(s["target_whole"]); self.assertFalse(s["sidebar_in_window"])
            self.assertEqual(s["kind"], "Video")
            for t, x, y in s["path"]:
                self.assertLessEqual(x + s["w"], SIDE.x1)
        self.assertEqual(r.cam_h + r.window["panel_h"], OUT_H)
        for s in segs: self.assertAlmostEqual(s["w"] / s["h"], OUT_W / r.window["panel_h"], delta=0.01)
        self.assertLessEqual(segs[0]["path"][0][2], HDR[0].y1)        # author line in view

    def test_zoom_never_exceeds_spec_max(self):
        tiny = Box(900, 400, 1100, 550, "Video")                    # 200 px: 5.4x wanted
        r = route(mk([(1, [tiny]), (5, [tiny])]), cfg=dict(CFG, zoom=dict(CFG["zoom"], max=1.8)))
        self.assertTrue(all(s["scale"] <= 1.8 + 1e-3 for s in r.window["segments"]))

    def test_force_cam_h(self):
        r = route(mk([(1, [PAGE, SIDE, VID])]), cfg=CFG, force_cam_h=700)
        self.assertEqual(r.cam_h, 700); self.assertEqual(r.window["panel_h"], 1220)


try:
    import numpy as np
except Exception:
    np = None


@unittest.skipIf(np is None, "numpy not installed (CI stdlib job)")
class Pixels(unittest.TestCase):
    def page(self):
        g = np.full((H, W), 250, np.uint8)
        g[560:1000, 630:1160:7] = 40                                  # column text texture below the post
        g[170:507, 626:1170] = 60                                     # video block
        g[100:115, 640:900] = 20                                      # author line
        g[132:146, 640:1100] = 30                                     # post text line
        g[:, 1240:1630:9] = 80                                        # sidebar texture
        return g

    def test_pixel_layout_finds_column_media_and_motion(self):
        a = self.page(); b = a.copy(); b[250:400, 700:1100] = 200       # video frame changed
        lay, mot = FO.pixel_layout([CAM, PAGE], CAM, a, b, W, H)
        f = FO.select([CAM, PAGE], CAM, W, H, layout=lay, motion=mot)
        self.assertEqual(f["kind"], "Video"); self.assertTrue(abs(f["box"].x1 - 626) < 12 and abs(f["box"].x2 - 1170) < 12, f["box"])
        self.assertTrue(f["sidebar_x"] and 1160 < f["sidebar_x"] < 1250, f["sidebar_x"])
        top = FO.header_top(a, f["column"], f["box"].y1, 220)
        self.assertTrue(top is not None and top <= 100, top)


if __name__ == "__main__":
    unittest.main()
