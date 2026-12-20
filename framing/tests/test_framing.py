"""Unit tests for the framing router (stdlib only): python -m unittest discover -s framing/tests -t ."""
import unittest
from framing.interface import Box, Sample, Shot, HANDOFF_BELOW, OUT_H
from framing.registry import route, METHODS
from framing.interface import TYPES

W, H = 1920, 1080


def cam_sample(t, cx, cy, extra=(), cw=600, ch=340):
    cam = Box(cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2, "Image", 0.4)
    face = Box(cx - 60, cy - 80, cx + 60, cy + 60, "face")
    return Sample(t, [cam, *extra], [face])


def shot(samples, words=(), **hints):
    return Shot("t_s1", 0, 30, W, H, list(samples), list(words), hints)


POST = Box(700, 0, 1270, 1080, "Image", 0.12)
VIDEO = Box(720, 200, 1250, 500, "Video", 0.3)


class Facecam(unittest.TestCase):
    def test_cam_anywhere(self):
        for cx, cy in [(300, 170), (1620, 170), (300, 910), (1620, 910), (960, 540), (1300, 700)]:
            extra = [Box(0, 0, 500, 1080, "Image", 0.2)] if cx > 1000 else [Box(1300, 0, 1880, 1080, "Image", 0.2)]
            r = route(shot([cam_sample(t, cx, cy, extra) for t in (1, 5, 9)]))
            self.assertEqual(r.footage_type, "facecam_screen", (cx, cy))
            self.assertTrue(r.cam.contains(cx, cy), (cx, cy, r.cam))

    def test_cam_moves_between_shots_and_within(self):
        a = route(shot([cam_sample(t, 300, 910, [POST]) for t in (1, 5)]))
        b = route(shot([cam_sample(t, 1620, 170, [POST]) for t in (1, 5)]))
        self.assertLess(a.cam.cx, 960); self.assertGreater(b.cam.cx, 960)
        moving = route(shot([cam_sample(1, 300, 910, [POST]), cam_sample(5, 1620, 170, [POST])]))
        self.assertTrue(any("split the shot" in x for x in moving.reasons))

    def test_cam_panel_fixed_window_native_no_zoom(self):
        r = route(shot([cam_sample(t, 300, 910, [POST]) for t in (1, 5, 9)]))
        self.assertEqual(r.layout, "cam_top_window")
        self.assertEqual(r.window["w"], 1080)                       # native scale: 1080 source px -> 1080 output px
        self.assertEqual(r.cam_h + r.window["h"], OUT_H)  # no black gap
        self.assertEqual(r.path[0].x, int(POST.x1))                 # starts at the post's left edge

    def test_embedded_video_whole(self):
        vid = Box(900, 100, 1700, 500, "Video", 0.3)                 # video right of the post edge
        post = Box(700, 0, 1270, 1080, "Image", 0.12)
        r = route(shot([cam_sample(t, 300, 910, [post, vid]) for t in (1, 5)], [{"w": "watch", "s": 1, "e": 1.2}]))
        x = r.path[0].x
        self.assertLessEqual(x, vid.x1); self.assertGreaterEqual(x + r.window["w"], vid.x2)

    def test_transcript_prefers_video_over_post(self):
        vid = Box(200, 600, 600, 900, "Video", 0.3); vid2 = Box(1400, 100, 1800, 400, "Video", 0.3)
        r = route(shot([cam_sample(1, 1620, 910, [POST, vid, vid2], cw=400, ch=300)], [{"w": "video", "s": 1, "e": 1.3}]))
        self.assertEqual(r.targets[0]["label"], "Video")

    def test_smooth_pan_only(self):
        far = Box(100, 0, 600, 1080, "Image", 0.2)
        r = route(shot([cam_sample(1, 1620, 910, [POST]), cam_sample(10, 1620, 910, [far])]))
        self.assertGreaterEqual(len(r.path), 3)                     # hold key + arrival key = eased pan
        for a, b in zip(r.path, r.path[1:]):
            if b.t > a.t: self.assertLessEqual(abs(b.x - a.x) / (b.t - a.t), 600 + 1)
        self.assertEqual(len({(r.window["w"], r.window["h"])}), 1)  # constant window: no zoom

    def test_wide_target_hands_off(self):
        wide = Box(100, 0, 1300, 1080, "Image", 0.15)               # 1200 px wide, clear of the cam
        r = route(shot([cam_sample(t, 1620, 910, [wide]) for t in (1, 5)]))
        self.assertLess(r.confidence, HANDOFF_BELOW); self.assertIsNotNone(r.handoff)
        self.assertEqual(r.path[0].x, 100)                          # left edge kept, not right-aligned

    def test_page_box_over_cam_is_trimmed(self):
        page = Box(0, 0, 1269, 1080, "Image", 0.2)                   # page box that also covers a bottom-left cam
        r = route(shot([cam_sample(t, 300, 910, [page]) for t in (1, 5)]))
        self.assertGreaterEqual(r.path[0].x, 600 - 24)                # right of the DETECTED cam box (0-600), never shows it

    def test_no_content_hands_off(self):
        r = route(shot([cam_sample(t, 300, 910) for t in (1, 5)]))
        self.assertIsNotNone(r.handoff)

    def test_nav_list_items_not_content(self):
        nav = [Box(360, 60 + 40 * i, 460, 90 + 40 * i, "List Item", 0.2) for i in range(10)]
        r = route(shot([cam_sample(1, 300, 910, nav)]))
        self.assertEqual(r.targets, [])


class Router(unittest.TestCase):
    def test_every_type_registered(self):
        self.assertEqual(set(METHODS), set(TYPES))

    def test_talking_head_fallback_marked(self):
        big = Sample(1, [], [Box(800, 200, 1100, 600, "face")])
        r = route(shot([big, Sample(5, [], [Box(800, 200, 1100, 600, "face")])], reelsaw_layout="face"))
        self.assertEqual(r.footage_type, "talking_head"); self.assertTrue(r.fallback)
        self.assertEqual(r.layout, "reelsaw:face"); self.assertIsNotNone(r.handoff)

    def test_podcast_and_vertical(self):
        two = [Sample(t, [], [Box(300, 200, 500, 450, "face"), Box(1300, 200, 1500, 450, "face")]) for t in (1, 5)]
        self.assertEqual(route(shot(two)).footage_type, "podcast_multi")
        v = Shot("v", 0, 5, 1080, 1920, [Sample(1, [], [])])
        r = route(v); self.assertEqual(r.footage_type, "vertical"); self.assertTrue(r.fallback)

    def test_handoff_is_self_contained(self):
        r = route(shot([cam_sample(1, 300, 910)]))
        h = r.handoff
        for k in ("kind", "shot_id", "span", "question", "choices", "proposal", "reasons"): self.assertIn(k, h)


if __name__ == "__main__":
    unittest.main()


class Tolerance(unittest.TestCase):
    def test_one_px_over_is_centred_not_handed_off(self):
        post = Box(700, 0, 1781, 1080, "Image", 0.12)              # 1081 px: 1 px wider than the window
        r = route(shot([cam_sample(t, 300, 910, [post]) for t in (1, 5, 9)]))
        self.assertIsNone(r.handoff)
        self.assertFalse(any("wider than the window" in x for x in r.reasons))

    def test_chart_panel_is_a_target(self):
        chart = Box(620, 60, 1900, 1040, "Figure", 0.3)             # one big chart, no text column, no picture
        r = route(shot([cam_sample(t, 300, 910, [chart]) for t in (1, 5)]))
        self.assertEqual(r.targets[0]["label"], "Panel")


class EmbeddedVideo(unittest.TestCase):
    def test_small_face_in_video_is_not_the_cam(self):
        from framing.interface import Sample
        cam = Box(1500, 760, 1900, 1060, "Image", 0.4); cface = Box(1650, 820, 1760, 950, "face")
        vid = Box(500, 100, 1400, 700, "Video", 0.4); vface = Box(900, 300, 960, 370, "face")   # IRL footage: small person
        r = route(Shot("t", 0, 30, W, H, [Sample(t, [cam, vid], [cface, vface]) for t in (1, 5, 9)], [], {}))
        self.assertTrue(r.cam.contains(1700, 880))
        self.assertEqual(r.targets[0]["label"], "Video")


class TwoCameras(unittest.TestCase):
    def test_guest_camera_hands_off(self):
        cam = Box(0, 760, 420, 1060, "Image", 0.4); f1 = Box(150, 820, 260, 950, "face")
        guest = Box(700, 40, 1200, 400, "Video", 0.4); f2 = Box(900, 120, 1010, 260, "face")
        r = route(Shot("t", 0, 30, W, H, [Sample(t, [cam, guest, POST], [f1, f2]) for t in (1, 5, 9)], [], {}))
        self.assertIsNotNone(r.handoff)
        self.assertTrue(any("two or more cameras" in x for x in r.reasons))
