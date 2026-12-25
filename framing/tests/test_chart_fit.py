"""Chart / wide-column fit (spec framing.zoom.min_fit, repo renderer only; run 51808525751 c5: a 1126 px chart column in a
1080 px window lost its price axis). focus.crop_for(fit_wide < 1): a target wider than the window at scale 1 is shown
whole, scaled down to no less than fit_wide, with equal side margins; below fit_wide it is cut as before; fit_wide = 1
(the default and the engine path) leaves every crop exactly as before. stdlib only."""
import unittest
from framing.interface import Box, Sample, Shot
from framing import focus as FO
from framing.registry import route

W, H = 1920, 1080
CAM = Box(0, 730, 617, 1080, "Image", 0.3)                       # TJR: cam picture bottom-left
FACE = Box(240, 830, 360, 990, "face")
CHART = Box(624, 0, 1750, 1080, "Column", 0.5)                    # c5: 1126 px chart column
ASPECT = 1080 / (1920 - 614)
CFG = {"zoom": {"mode": "fit_content", "max": 2.5, "min": 1.0, "margin_px": 16}, "include_header": True,
       "follow": {"mode": "targets", "pan_px_s": 600, "hold_px": 24}, "cam": {"max_frac": 0.42}}


def cfg(min_fit=None):
    c = {k: (dict(v) if isinstance(v, dict) else v) for k, v in CFG.items()}
    if min_fit is not None: c["zoom"]["min_fit"] = min_fit
    return c


def shot(regs):
    return Shot("chart_s1", 0, 20, W, H, [Sample(t, [CAM, *regs], [FACE]) for t in (1, 5, 9, 13, 17)], [])


class CropFor(unittest.TestCase):
    def test_default_unchanged_chart_is_cut(self):
        a = FO.crop_for(CHART, CHART, CAM, W, H, ASPECT, zmax=2.5)
        b = FO.crop_for(CHART, CHART, CAM, W, H, ASPECT, zmax=2.5, fit_wide=1.0)
        self.assertEqual(a, b)                                       # fit_wide=1.0 == no argument (engine path)
        self.assertIsNone(a["fit"]); self.assertFalse(a["fits"]); self.assertLess(a["w"], CHART.w)

    def test_min_fit_shows_whole_chart_with_equal_margins(self):
        r = FO.crop_for(CHART, CHART, CAM, W, H, ASPECT, zmax=2.5, fit_wide=0.8)
        self.assertTrue(r["fits"]); self.assertIsNotNone(r["fit"])
        self.assertLessEqual(r["x"], CHART.x1); self.assertGreaterEqual(r["x"] + r["w"], CHART.x2)
        self.assertEqual(CHART.x1 - r["x"], r["x"] + r["w"] - CHART.x2)            # equal side margins
        self.assertGreaterEqual(r["x"], CAM.x2)                                   # never reaches into the cam
        self.assertGreaterEqual(r["fit"]["s"], 0.8); self.assertLess(r["fit"]["s"], 1.0)
        self.assertAlmostEqual(r["fit"]["s"], 1080 / r["w"], places=3)
        self.assertEqual(r["fit"]["fill"], "blur")                                 # no page colour known: blurred fill

    def test_page_colour_fill_when_centre_known(self):
        r = FO.crop_for(CHART, CHART, CAM, W, H, ASPECT, zmax=2.5, fit_wide=0.8, centre={"x1": 624, "x2": 1750, "bg_rgb": [254, 254, 254]})
        self.assertEqual(r["fit"]["fill"], "page"); self.assertEqual(r["fit"]["color"], [254, 254, 254])
        r = FO.crop_for(CHART, CHART, CAM, W, H, ASPECT, zmax=2.5, fit_wide=0.8, centre={"x1": 624, "x2": 1750, "bg": 30})
        self.assertEqual(r["fit"]["color"], [30, 30, 30])

    def test_too_wide_for_min_fit_is_cut_as_before(self):
        cam = Box(0, 730, 400, 1080, "Image", 0.3)
        wide = Box(410, 0, 1810, 1080, "Column", 0.5)                            # 1400 px: whole would need s 0.77 < 0.8
        a = FO.crop_for(wide, wide, cam, W, H, ASPECT, zmax=2.5, fit_wide=0.8)
        b = FO.crop_for(wide, wide, cam, W, H, ASPECT, zmax=2.5)
        self.assertEqual(a, b); self.assertIsNone(a["fit"])
        c = FO.crop_for(wide, wide, cam, W, H, ASPECT, zmax=2.5, fit_wide=0.75)   # a lower floor lets it fit
        self.assertIsNotNone(c["fit"]); self.assertGreaterEqual(c["fit"]["s"], 0.75)

    def test_target_that_fits_is_untouched(self):
        col = Box(700, 0, 1500, 1080, "Column", 0.5)                               # 800 px: fits at scale >= 1
        self.assertEqual(FO.crop_for(col, col, CAM, W, H, ASPECT, zmax=2.5, fit_wide=0.8),
                         FO.crop_for(col, col, CAM, W, H, ASPECT, zmax=2.5))

    def test_video_keeps_its_own_fit_rule(self):
        vid = Box(640, 100, 1800, 760, "Video", 0.5)
        a = FO.crop_for(vid, vid, CAM, W, H, ASPECT, zmax=2.5, fit_wide=0.8)
        b = FO.crop_for(vid, vid, CAM, W, H, ASPECT, zmax=2.5)
        self.assertEqual(a, b); self.assertEqual(a["fit"]["fill"], "blur")         # video: whole, blurred fill, never page fill


class Route(unittest.TestCase):
    def test_segment_fit_only_with_min_fit(self):
        on = route(shot([CHART]), cfg=cfg(0.8), force_cam_h=614).window["segments"]
        off = route(shot([CHART]), cfg=cfg(), force_cam_h=614).window["segments"]
        one = route(shot([CHART]), cfg=cfg(1.0), force_cam_h=614).window["segments"]
        self.assertEqual(len(on), 1); self.assertTrue(on[0]["target_whole"]); self.assertIsNotNone(on[0]["fit"])
        self.assertGreaterEqual(on[0]["fit"]["s"], 0.8); self.assertGreaterEqual(on[0]["w"], CHART.w)
        self.assertEqual(off, one)                                                 # min_fit 1.0 == key absent
        self.assertFalse(off[0]["target_whole"]); self.assertIsNone(off[0]["fit"])


if __name__ == "__main__":
    unittest.main()
