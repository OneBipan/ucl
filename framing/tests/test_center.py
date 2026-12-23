"""Centred content column (owner 2026-12-23, run 51380791886 c6): the lower panel showed the post flush left (crop began
at the cam region edge x620; post text / avatar start ~x620, player x626) and, on the right, empty page, the column
divider (~x1191) and a sliver of the sidebar (~x1221). Now: content_extent() finds the post's exact x-extent (dividers,
sidebar, cursor excluded), crop_for() centres the crop on it with equal margins (framing.margin_pct of the crop width),
source px only between the walls, page-colour side fill for whatever the source cannot give.
Synthetic c6 source (numpy) rebuilt from the run 5 output frames mapped back to source px (scale 1.7763, crop x620)."""
import unittest
from framing.interface import Box, Sample, Shot
from framing import focus as FO
from framing.registry import route

try:
    import numpy as np
except Exception:          # pragma: no cover
    np = None

W, H = 1920, 1080
CAM = Box(0, 730, 617, 1080, "Image", 0.3)
FACE = Box(240, 830, 360, 990, "face")
PAGE = Box(616, 0, 1646, 1080, "Image", 0.46)
SIDE = Box(1232, 0, 1646, 1080, "Side Bar", 0.4)
VID_PART = Box(626, 241, 1025, 551, "Video", 0.3)
PLAYER = Box(625, 241, 1170, 551, "Image", 0.3)
CFG = {"zoom": {"mode": "fit_content", "max": 2.5, "min": 1.0, "margin_px": 16}, "include_header": True,
       "follow": {"mode": "targets", "pan_px_s": 600, "hold_px": 24}, "cam": {"max_frac": 0.42}}
POST_X1, POST_X2, DIV_L, DIV_R, SIDE_X, CURSOR = 620, 1176, 604, 1190, 1221, (1205, 1217)


def c6_source(seed=6):
    """Grey + BGR 1920x1080 stand-in: white page, left nav text (300-560) and its divider x604 above the cam, post column
    (avatar 620, text 620..~1150, player 625-1170, action icons to 1176, separators 620-1176), right divider x1190-1191,
    cursor 1205-1217, sidebar from 1221 (card border + text), cam bottom-left 0-617 x 730-1080."""
    r = np.random.default_rng(seed)
    g = np.full((H, W), 255, np.uint8)
    g[:, DIV_L:DIV_L + 1] = 239; g[:, DIV_R:DIV_R + 2] = 239                        # column dividers (light grey)
    for y in range(60, 700, 52): g[y:y + 18, 300:300 + int(r.integers(120, 260))] = 30   # left nav entries
    g[150:190, POST_X1:660] = 40                                                    # avatar
    g[152:168, 670:900] = 30; g[172:186, 670:820] = 120                             # name / handle
    for y, x2 in ((200, 1150), (226, 1100)): g[y:y + 16, POST_X1:x2] = 35           # post text
    g[241:551, 625:1170] = r.integers(0, 200, (310, 545), dtype=np.uint8)           # player
    for y, x2 in ((570, 1120), (596, 1000)): g[y:y + 16, POST_X1:x2] = 35
    g[620:621, POST_X1:POST_X2] = 239; g[700:701, POST_X1:POST_X2] = 239            # separators
    for x in (622, 760, 900, 1040, 1158): g[640:660, x:x + 18] = 60                 # action icons (last ends 1176)
    g[600:626, CURSOR[0]:CURSOR[1]] = 20                                            # mouse cursor
    g[:, SIDE_X:SIDE_X + 2] = 225                                                   # sidebar card border
    for y in range(30, 1000, 40): g[y:y + 14, 1240:1240 + int(r.integers(150, 340))] = 40
    g[730:1080, 0:617] = r.integers(40, 220, (350, 617), dtype=np.uint8)            # cam picture
    bgr = np.repeat(g[:, :, None], 3, axis=2)
    return g, bgr


def shot(g, bgr, regs, ts=(1, 5, 9, 13, 17)):
    ss = []
    for t in ts:
        s = Sample(t, [CAM, *regs], [FACE]); s.pix = g; s.pix_rgb = bgr; s.pix_next = g; ss.append(s)
    return Shot("c6_s1", 0, 20, W, H, ss, [])


@unittest.skipIf(np is None, "numpy missing")
class ContentExtent(unittest.TestCase):
    def setUp(self): self.g, self.bgr = c6_source()

    def test_c6_extent_walls_exclude_divider_cursor_sidebar(self):
        e = FO.content_extent(self.g, Box(616, 0, 1232, 1080, "Column"), PLAYER, CAM, W, H, 1232, rgb=self.bgr)
        self.assertIsNotNone(e)
        self.assertEqual(e["x1"], POST_X1); self.assertEqual(e["x2"], POST_X2)
        self.assertEqual(e["wall_r"], DIV_R, e)                                   # the divider, never the cursor / sidebar
        self.assertEqual(e["wall_l"], DIV_L + 1, e)                               # left divider above the cam
        self.assertEqual(e["cam_rows"], (730, 1080)); self.assertEqual(e["bg"] // 4, 255 // 4)

    def test_no_page_background_no_extent(self):
        noisy = np.random.default_rng(1).integers(0, 255, (H, W), dtype=np.uint8)
        self.assertIsNone(FO.content_extent(noisy, Box(616, 0, 1232, 1080), PLAYER, CAM, W, H))

    def test_margin_rule(self):
        m = FO.centre_margin(556, 0.03, 6)
        self.assertAlmostEqual(m / (556 + 2 * m), 0.03, places=3)
        self.assertEqual(FO.centre_margin(100, 0.0, 6), 6.0)


@unittest.skipIf(np is None, "numpy missing")
class C6Centred(unittest.TestCase):
    def setUp(self):
        self.g, self.bgr = c6_source()
        self.r = route(shot(self.g, self.bgr, [PAGE, SIDE, VID_PART, PLAYER]), cfg=CFG, force_cam_h=614)
        self.s = self.r.window["segments"][0]

    def test_equal_margins_no_divider_no_sidebar(self):
        s = self.s; x = s["path"][0][1]; w = s["w"]; c = s["centre"]
        self.assertIsNotNone(c, self.r.reasons)
        ml, mr = POST_X1 - x, x + w - POST_X2
        self.assertLessEqual(abs(ml - mr), 2, (ml, mr))
        self.assertGreaterEqual(min(ml, mr), 6)
        self.assertAlmostEqual(ml / w, 0.03, delta=0.006)
        src = c["src"]
        self.assertGreaterEqual(src[0], DIV_L + 1); self.assertLessEqual(src[1], DIV_R)   # no divider, cursor, sidebar
        fill = s.get("side_fill") or {"l": 0, "r": 0}
        self.assertEqual(src[0] - x, fill["l"]); self.assertEqual(x + w - src[1], fill["r"])
        for v in (x, w, s["h"], fill["l"], fill["r"]): self.assertEqual(v % 2, 0)

    def test_video_whole_and_cam_clear(self):
        s = self.s; x, y = s["path"][0][1], s["path"][0][2]
        self.assertTrue(s["target_whole"]); self.assertFalse(s["video_cut"]); self.assertIsNone(s.get("fit"))
        self.assertTrue(x <= 625 and x + s["w"] >= 1170 and y <= 241 and y + s["h"] >= 551)
        self.assertLessEqual(y + s["h"], CAM.y1)        # the crop reaches left of x618 only on rows clear of the cam
        self.assertLessEqual(s["scale"], 2.5)

    def test_cam_rows_keep_source_right_of_cam(self):
        """A crop whose rows meet the cam takes no source px left of the cam edge: that side is page-colour fill."""
        e = FO.content_extent(self.g, Box(616, 0, 1232, 1080, "Column"), PLAYER, CAM, W, H, 1232, rgb=self.bgr)
        c = FO.crop_for(PLAYER, Box(620, 141, 1176, 900), CAM, W, H, 1080 / (1920 - 614), 2.5, 1.0, 0.04, centre=e)
        self.assertIsNotNone(c.get("centre"))
        if c["y"] + c["h"] > CAM.y1: self.assertGreaterEqual(c["centre"]["src"][0], CAM.x2)
        self.assertLessEqual(abs(c["centre"]["margin_l"] - c["centre"]["margin_r"]), 2)
        self.assertFalse(c["cam_overlap"])

    def test_off_switch_keeps_old_crop(self):
        cfg = dict(CFG, center_content=False)
        r = route(shot(self.g, self.bgr, [PAGE, SIDE, VID_PART, PLAYER]), cfg=cfg, force_cam_h=614)
        self.assertIsNone(r.window["segments"][0].get("centre"))

    def test_no_pixels_unchanged(self):
        ss = [Sample(t, [CAM, PAGE, SIDE, VID_PART, PLAYER], [FACE]) for t in (1, 5, 9)]
        r = route(Shot("np", 0, 10, W, H, ss, []), cfg=CFG, force_cam_h=614)
        self.assertIsNone(r.window["segments"][0].get("centre"))


@unittest.skipIf(np is None, "numpy missing")
class EdgeCases(unittest.TestCase):
    def test_column_touching_cam_gets_page_fill_not_shift(self):
        """Cam over the full height left of the post (no page left of x618 on any row): the left margin cannot come from
        the source, so it is page-colour fill and the margins stay equal (no off-centre shift)."""
        g, bgr = c6_source(); cam = Box(0, 0, 617, 1080, "Image", 0.3)
        g[:, 0:617] = np.random.default_rng(3).integers(40, 220, (1080, 617), dtype=np.uint8); bgr = np.repeat(g[:, :, None], 3, axis=2)
        ss = []
        for t in (1, 5, 9):
            sm = Sample(t, [cam, PAGE, SIDE, VID_PART, PLAYER], [Box(240, 300, 360, 460, "face")]); sm.pix = g; sm.pix_rgb = bgr; sm.pix_next = g; ss.append(sm)
        r = route(Shot("edge", 0, 10, W, H, ss, []), cfg=CFG, force_cam_h=614)
        s = r.window["segments"][0]; c = s["centre"]; x = s["path"][0][1]
        self.assertIsNotNone(c, r.reasons)
        self.assertLessEqual(abs(c["margin_l"] - c["margin_r"]), 2)
        self.assertGreaterEqual(c["src"][0], 618)                       # never cam px
        self.assertGreater(s["side_fill"]["l"], 0); self.assertEqual(s["side_fill"]["color"], [255, 255, 255])
        self.assertEqual(x + s["side_fill"]["l"], c["src"][0])

    def test_text_post_column_target_centred(self):
        g, bgr = c6_source()
        g[241:551, 625:1170] = 255; bgr = np.repeat(g[:, :, None], 3, axis=2)       # no player: a text post
        r = route(shot(g, bgr, [PAGE, SIDE], ts=(1, 5, 9)), cfg=CFG, force_cam_h=614)
        s = r.window["segments"][0]; c = s.get("centre")
        self.assertIsNotNone(c, r.reasons)
        self.assertEqual(c["content"], [POST_X1, POST_X2])
        self.assertLessEqual(abs(c["margin_l"] - c["margin_r"]), 2)
        self.assertLessEqual(c["src"][1], DIV_R)


if __name__ == "__main__":
    unittest.main()
