"""Run 51326272201 fixes (owner 2026-12-23): a video is never cropped.
c6: ScreenParser gave a Video box for only part of the player (626-1025, 399 px) while the player is 625-1170 (545 px):
    the crop was sized to the 399 px box at zoom max 2.5 and cut the video -> the focus target is the whole media box
    (+ the post column width), the segment crop holds every sample's target, zoom follows from that.
c2 seg 1: a 1076 px tall vertical video in a 612 x 712 crop (sidebar wall + panel aspect) -> fit inside (whole video,
    blurred fill), never cut.
Cam edges: the window crop never reaches into the cam (even rounding inward + guard); refine_cam trims page rows.
stdlib except the Pixels class (numpy)."""
import unittest
from framing.interface import Box, Sample, Shot, OUT_W, OUT_H
from framing import focus as FO
from framing.registry import route

W, H = 1920, 1080
CAM = Box(0, 730, 617, 1080, "Image", 0.3)                     # TJR: cam picture bottom-left
FACE = Box(240, 830, 360, 990, "face")
PAGE = Box(616, 0, 1646, 1080, "Image", 0.46)
SIDE = Box(1232, 0, 1646, 1080, "Side Bar", 0.4)
VID_PART = Box(626, 241, 1025, 551, "Video", 0.3)               # c6: ScreenParser Video box, part of the player
PLAYER = Box(625, 241, 1170, 551, "Image", 0.3)                  # c6: the whole player (pixel media block / Image box)
CFG = {"zoom": {"mode": "fit_content", "max": 2.5, "min": 1.0, "margin_px": 16}, "include_header": True,
       "follow": {"mode": "targets", "pan_px_s": 600, "hold_px": 24}, "cam": {"max_frac": 0.42}}


def mk(regs_at, t_end=20):
    return Shot("fit_s1", 0, t_end, W, H, [Sample(t, [CAM, *regs], [FACE]) for t, regs in regs_at], [])


def inside(b, x, y, w, h, tol=1):
    return b[0] >= x - tol and b[2] <= x + w + tol and b[1] >= y - tol and b[3] <= y + h + tol


class C6(unittest.TestCase):
    def test_truncated_video_box_widened_to_player(self):
        f = FO.select([CAM, PAGE, SIDE, VID_PART, PLAYER], CAM, W, H)
        self.assertEqual(f["kind"], "Video")
        self.assertLessEqual(f["box"].x1, 626); self.assertGreaterEqual(f["box"].x2, 1170)
        self.assertIn("widened", f["why"])

    def test_pixel_media_block_merges_with_video_box(self):
        col = FO.key(Box(616, 0, 1232, 1080))
        lay = {"media": {col: [Box(625, 241, 1170, 551, "Media")]}}
        f = FO.select([CAM, PAGE, SIDE, VID_PART], CAM, W, H, layout=lay, motion={"625,241,1170,551": 0.1})
        self.assertEqual(f["kind"], "Video"); self.assertGreaterEqual(f["box"].w, 545)
        self.assertEqual(sum(1 for c in f["candidates"] if c["kind"] == "Media"), 0)   # duplicate dropped

    def test_c6_geometry_whole_player_and_zoom_from_it(self):
        regs = [PAGE, SIDE, VID_PART, PLAYER]
        r = route(mk([(t, regs) for t in (1, 5, 9, 13, 17)]), cfg=CFG, force_cam_h=614)
        sg = r.window["segments"]; self.assertEqual(len(sg), 1); s = sg[0]
        self.assertTrue(s["target_whole"], s); self.assertFalse(s["video_cut"]); self.assertIsNone(s.get("fit"))
        self.assertLess(s["scale"], 2.0, "zoom follows the 545 px player (+ column), not the 399 px box")
        self.assertGreaterEqual(s["w"], 545)
        for tg in r.targets:
            x, y, w, h = tg["crop"]
            self.assertTrue(inside(tg["box"], x, y, w, h), tg); self.assertGreaterEqual(x, CAM.x2); self.assertLessEqual(x + w, SIDE.x1)

    def test_segment_crop_holds_every_sample(self):
        """Mixed samples (truncated box most of the time, whole player once): the segment crop is sized for the widest,
        so the t=13 sample (run 51326272201 c6: t=56.33 'Media 625-1170 outside crop 432 px') is whole too."""
        part, whole = [PAGE, SIDE, VID_PART], [PAGE, SIDE, Box(625, 241, 1170, 551, "Video", 0.3)]
        r = route(mk([(1, part), (5, part), (9, part), (13, whole), (17, part)]), cfg=CFG, force_cam_h=614)
        s = r.window["segments"][0]
        self.assertTrue(s["target_whole"], s); self.assertFalse(s["video_cut"])
        for tg in r.targets:
            x, y, w, h = tg["crop"]; self.assertTrue(inside(tg["box"], x, y, w, h), tg)

    def test_post_column_width_in_view(self):
        r = route(mk([(t, [PAGE, SIDE, Box(660, 241, 1100, 520, "Video", 0.3)]) for t in (1, 5, 9)]), cfg=CFG, force_cam_h=614)
        tg = r.targets[0]; x, y, w, h = tg["crop"]
        self.assertLessEqual(x, 630); self.assertGreaterEqual(x + w, 1170)    # the post text width (column) whole


class C2Seg1(unittest.TestCase):
    TALL = Box(618, 3, 1186, 1079, "Video", 0.3)               # vertical video 568 x 1076

    def test_tall_video_fit_inside_not_cut(self):
        r = route(mk([(t, [PAGE, SIDE, self.TALL]) for t in (1, 5, 9)]), cfg=CFG, force_cam_h=664)
        s = r.window["segments"][0]
        self.assertTrue(s["fit"], s); self.assertTrue(s["target_whole"]); self.assertFalse(s["video_cut"])
        self.assertGreaterEqual(s["h"], 1076 - 2)
        panel_h = OUT_H - 664
        self.assertAlmostEqual(s["scale"], min(OUT_W / s["w"], panel_h / s["h"]), 3)
        self.assertLessEqual(s["h"] * s["scale"], panel_h + 1); self.assertLessEqual(s["w"] * s["scale"], OUT_W + 1)
        for tg in r.targets:
            x, y, w, h = tg["crop"]
            self.assertTrue(inside(tg["box"], x, y, w, h), tg); self.assertTrue(tg.get("fit"))
            self.assertGreaterEqual(x, CAM.x2)

    def test_crop_for_fit_dict(self):
        A = OUT_W / (OUT_H - 664)
        c = FO.crop_for(self.TALL, self.TALL, CAM, W, H, A, zmax=2.5, wall_x=1232)
        self.assertTrue(c["fit"]); self.assertTrue(c["fits"]); self.assertFalse(c["cam_overlap"])
        self.assertEqual(c["fit"]["fill"], "blur")
        self.assertGreaterEqual(c["fit"]["ox"], 0); self.assertGreaterEqual(c["fit"]["oy"], 0)

    def test_wide_enough_video_no_fit(self):
        A = OUT_W / (OUT_H - 614)
        c = FO.crop_for(Box(625, 241, 1170, 551, "Video"), Box(616, 140, 1180, 551), CAM, W, H, A, zmax=2.5, wall_x=1232)
        self.assertIsNone(c["fit"]); self.assertTrue(c["fits"])


class CamEdge(unittest.TestCase):
    def test_crop_never_reaches_into_cam(self):
        cam = Box(0, 700, 619, 1080, "Image")                     # odd edge
        v = Box(619, 300, 1100, 600, "Video")
        for vv in (v, Box(619, 500, 1100, 900, "Video")):           # above the cam / right of it
            c = FO.crop_for(vv, vv, cam, W, H, OUT_W / (OUT_H - 612), zmax=2.5)
            g = FO.CAM_GUARD
            touch = c["x"] < cam.x2 + g and c["y"] + c["h"] > cam.y1 - g
            self.assertFalse(touch, c); self.assertEqual(c["x"] % 2, 0); self.assertEqual(c["y"] % 2, 0); self.assertFalse(c["cam_overlap"])

    def test_even_helpers(self):
        self.assertEqual((FO.ceil_even(617), FO.ceil_even(618), FO.ceil_even(617.2)), (618, 618, 618))
        self.assertEqual((FO.floor_even(1233), FO.floor_even(1232), FO.floor_even(1231.9)), (1232, 1232, 1230))


try:
    import numpy as np
except Exception:
    np = None


@unittest.skipIf(np is None, "numpy not installed (CI stdlib job)")
class Pixels(unittest.TestCase):
    def frame(self, seed=0):
        g = np.full((H, W), 254, np.uint8)                              # page white
        yy, xx = np.mgrid[0:350, 0:620].astype(np.float32)             # smooth camera-like picture, rows 730..1080, cols 0..620
        cam = (110 + 60 * np.sin(xx / 37.0 + 1.0 + 0.3 * seed) * np.cos(yy / 23.0) + 0.05 * xx).astype(np.uint8)
        g[730:1080, 0:620] = cam
        return g

    def test_refine_trims_page_rows_and_grows_to_real_edge(self):
        box = Box(0, 724, 617, 1080, "Image")                          # 6 page rows above, 3 cam cols outside
        rc = FO.refine_cam([self.frame(0), self.frame(1)], box)
        self.assertEqual(rc.y1, 730); self.assertEqual(rc.x2, 620); self.assertEqual(rc.y2, 1080); self.assertEqual(rc.x1, 0)

    def test_refine_trims_dark_border(self):
        g = self.frame(); g[730:734, 0:620] = 8                         # 4 px black border on top of the cam
        rc = FO.refine_cam([g], Box(0, 730, 620, 1080))
        self.assertEqual(rc.y1, 734)

    def test_refine_keeps_exact_box(self):
        rc = FO.refine_cam([self.frame()], Box(0, 730, 620, 1080))
        self.assertEqual((rc.x1, rc.y1, rc.x2, rc.y2), (0, 730, 620, 1080))

    def test_router_uses_refined_cam(self):
        smp = [Sample(t, [Box(0, 724, 617, 1080, "Image", 0.3), PAGE, SIDE, Box(625, 241, 1170, 551, "Video", 0.3)], [FACE]) for t in (1, 5)]
        for s in smp: s.pix = self.frame(int(s.t))
        r = route(Shot("px", 0, 8, W, H, smp, []), cfg=CFG)
        self.assertGreaterEqual(r.cam.y1, 730); self.assertLessEqual(r.cam.x2, 620)
        for tg in r.targets: self.assertGreaterEqual(tg["crop"][0], 620 + FO.CAM_GUARD)


if __name__ == "__main__":
    unittest.main()
