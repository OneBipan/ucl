"""Zoom-to-content (spec framing.zoom.mode fit_content) for facecam_screen. stdlib only."""
import unittest
from framing.interface import Box, Sample, Shot, OUT_W, OUT_H
from framing.registry import route
from framing import focus as FO

W, H = 1920, 1080
CAM = Box(0, 730, 617, 1080, "Image", 0.3)                       # TJR layout: cam picture bottom-left
FACE = Box(240, 830, 360, 990, "face")
COL = Box(617, 140, 1192, 1080, "Image", 0.2)                    # post column 575 px wide (c5 geometry)
HDR = [Box(625, 80, 680, 130, "Avatar", 0.3), Box(690, 85, 900, 125, "Text", 0.3)]   # author line above the post
SIDE_R = Box(1300, 0, 1920, 1080, "Side Bar", 0.5)
SIDE_L = Box(0, 0, 280, 700, "Side Bar", 0.5)
CFG = {"zoom": {"mode": "fit_content", "max": 2.0, "min": 1.0, "margin_px": 16}, "include_header": True, "header_max_px": 220,
       "header_pad_px": 90, "follow": {"mode": "targets", "pan_px_s": 600, "hold_px": 24}, "cam": {"max_frac": 0.42}}


def shot(regs, n=4):
    return Shot("z_s1", 0, 20, W, H, [Sample(1 + 4 * i, [CAM, *regs], [FACE]) for i in range(n)], [])


class Zoom(unittest.TestCase):
    def test_post_column_fills_width(self):
        r = route(shot([COL, *HDR, SIDE_R, SIDE_L]), cfg=CFG)
        ww = r.window["w"]
        self.assertTrue(580 <= ww <= 640, ww)          # column 575 + 4 % margin per side
        self.assertAlmostEqual(r.window["scale"], OUT_W / ww, 3)
        for k in r.path:
            # whole column; a column box touching the cam (x1 == cam x2) loses at most the cam guard + even rounding (the
            # window never reaches into the cam: run 51326272201 c4 strip)
            self.assertLessEqual(k.x, COL.x1 + FO.CAM_GUARD + 1); self.assertGreaterEqual(k.x + ww, COL.x2)
            self.assertGreaterEqual(k.x, CAM.x2)
            self.assertLessEqual(k.x + ww, SIDE_R.x1)                                          # right sidebar cut away
            self.assertLessEqual(k.y, HDR[0].y1)                                               # author header included
        self.assertTrue(r.targets[0].get("header"))

    def test_no_gap_and_constant_zoom(self):
        r = route(shot([COL, *HDR]), cfg=CFG)
        self.assertEqual(r.cam_h + r.window["panel_h"], OUT_H)
        self.assertAlmostEqual(r.window["h"] * r.window["scale"], r.window["panel_h"], delta=3)
        self.assertEqual(len({(r.window["w"], r.window["h"])}), 1)

    def test_zoom_never_exceeds_max(self):
        narrow = Box(900, 100, 1150, 1080, "Image", 0.2)            # 250 px picture: 1080/250 = 4.3x wanted
        r = route(shot([narrow]), cfg=dict(CFG, zoom=dict(CFG["zoom"], max=1.6)))
        self.assertLessEqual(r.window["scale"], 1.6 + 1e-3)
        self.assertGreaterEqual(r.window["w"], int(OUT_W / 1.6) // 2 * 2)

    def test_cam_not_shown_twice(self):
        r = route(shot([COL, *HDR, SIDE_L]), cfg=CFG)
        for k in r.path:
            ov = max(0, min(k.x + r.window["w"], CAM.x2) - max(k.x, CAM.x1)) * max(0, min(k.y + r.window["h"], CAM.y2) - max(k.y, CAM.y1))
            self.assertEqual(ov, 0, k)

    def test_none_mode_is_old_behaviour(self):
        a = route(shot([COL, *HDR, SIDE_R]))
        b = route(shot([COL, *HDR, SIDE_R]), cfg=dict(CFG, zoom={"mode": "none"}, include_header=False))
        self.assertEqual((a.window["w"], a.window["h"], a.cam_h), (b.window["w"], b.window["h"], b.cam_h))
        self.assertEqual([(k.x, k.y) for k in a.path], [(k.x, k.y) for k in b.path])
        self.assertEqual(a.window["w"], 1080); self.assertEqual(a.window["scale"], 1.0)

    def test_wide_content_stays_native(self):
        wide = Box(650, 0, 1850, 1080, "Panel", 0.2)
        r = route(shot([wide]), cfg=CFG)
        self.assertEqual(r.window["w"], 1080); self.assertEqual(r.window["scale"], 1.0)

    def test_header_assumed_when_not_detected(self):
        pic = Box(640, 300, 1180, 600, "Image", 0.2)                 # a picture in the post, no author boxes detected
        r = route(shot([pic]), cfg=CFG)
        self.assertEqual(r.targets[0].get("header_kind"), "HeaderAssumed")
        self.assertLessEqual(r.path[0].y, pic.y1 - 90)

    def test_force_window_shared(self):
        r = route(shot([COL]), cfg=CFG, force_window=(700, 540, 840))
        self.assertEqual((r.window["w"], r.window["h"], r.cam_h), (700, 540, 840))

    def test_follow_none_holds(self):
        far = Box(1250, 140, 1800, 1080, "Image", 0.2)
        smp = [Sample(1, [CAM, COL], [FACE]), Sample(9, [CAM, far], [FACE])]
        r = route(Shot("z", 0, 10, W, H, smp, []), cfg=dict(CFG, follow={"mode": "none"}))
        self.assertEqual(len({(k.x, k.y) for k in r.path}), 1)


if __name__ == "__main__":
    unittest.main()
