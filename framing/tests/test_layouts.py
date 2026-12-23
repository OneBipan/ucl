"""Layout registry + the new crop layouts (stdlib only). TJR's spec routes exactly as before."""
import json, os, unittest
from framing.interface import Box, Sample, Shot
from framing.registry import route, layout_for, LAYOUT_FUNCS, METHODS
from framing.methods import full_frame, podcast_split, gaming_facecam, passthrough, sports_follow
from framing import follow as FW
from bulk import layouts as LY, spec as SP

W, H = 1920, 1080


def face(cx, cy, h=300):
    return Box(cx - h * 0.4, cy - h / 2, cx + h * 0.4, cy + h / 2, "face")


def shot(samples, w=W, h=H):
    return Shot("t_s1", 0, 30, w, h, list(samples), [], {})


def cfg_of(t):
    return SP.resolve("_default", None, f"type={t}")["framing"]


class Registry(unittest.TestCase):
    def test_functions_match_catalogue(self):
        self.assertEqual(set(LAYOUT_FUNCS), set(LY.LAYOUTS))

    def test_tjr_routes_like_before(self):
        cfg = SP.resolve("tjr", "facecam_screen")["framing"]
        self.assertEqual(layout_for("facecam_screen", cfg), "facecam_screen")
        self.assertIs(LAYOUT_FUNCS["facecam_screen"], METHODS["facecam_screen"])
        for t in ("talking_head", "podcast_multi", "gameplay", "irl", "vertical", "slides", "unknown"):
            self.assertIsNone(layout_for(t, cfg), t)              # old route: marked fallback

    def test_disabled_layout_not_used(self):
        cfg = {"layout_for": {"irl": "full_frame"}, "layouts": {"full_frame": {"enabled": False}}}
        self.assertIsNone(layout_for("irl", cfg))

    def test_talking_head_routes_to_full_frame_for_irl_type(self):
        s = shot([Sample(t, [], [face(400 + 100 * t, 500)]) for t in range(0, 10, 2)])
        r = route(s, cfg=cfg_of("irl"))
        self.assertEqual(r.footage_type, "talking_head")
        self.assertEqual(r.method, "full_frame")
        self.assertTrue(any("layout: full_frame" in x for x in r.reasons))
        r0 = route(s)                                               # no spec: old marked fallback
        self.assertTrue(r0.fallback)


class FullFrame(unittest.TestCase):
    def test_crop_size(self):
        self.assertEqual(FW.crop_size(1920, 1080), (606, 1080))
        self.assertEqual(FW.crop_size(1080, 1920), (1080, 1920))

    def test_follows_face_speed_limited(self):
        s = shot([Sample(t, [], [face(300 if t < 4 else 1600, 500)]) for t in (0, 2, 4, 5, 6, 8, 10)])
        r = full_frame.frame(s, "irl", cfg={"layouts": {"full_frame": {"pan_px_s": 300, "hold_frac": 0.08}}})
        xs = [(k.t, k.x) for k in r.path]
        self.assertEqual(xs[0], (0, 0))                             # face at 300 -> window clamped at 0
        for (t0, x0), (t1, x1) in zip(xs, xs[1:]):
            self.assertLessEqual(abs(x1 - x0), 300 * (t1 - t0) + 1)
        self.assertEqual(xs[-1][1], 1600 - 303)                    # reached the face centre: x = cx - w/2
        self.assertEqual(r.window["w"], 606); self.assertEqual(r.window["render"], "geometry")
        self.assertGreaterEqual(r.confidence, 0.85)

    def test_hold_small_moves(self):
        s = shot([Sample(t, [], [face(900 + (10 if t % 2 else -10), 500)]) for t in range(8)])
        r = full_frame.frame(s, "irl", cfg={"layouts": {"full_frame": {}}})
        self.assertEqual(len({k.x for k in r.path}), 1)

    def test_no_face_centre(self):
        r = full_frame.frame(shot([Sample(t, [], []) for t in range(3)]), "irl")
        self.assertEqual(r.path[0].x, (W - 606) // 2)


class Podcast(unittest.TestCase):
    def two(self, act=None):
        return shot([Sample(t, [], [face(480, 450, 260), face(1440, 460, 250)], activity=(act(t) if act else [])) for t in range(0, 12, 2)])

    def test_split(self):
        r = podcast_split.frame(self.two(), "podcast_multi", cfg={"layouts": {"podcast_split": {"mode": "split"}}})
        self.assertEqual(r.layout, "podcast:split")
        p = r.window["panels"]
        self.assertEqual(len(p), 2); self.assertEqual(p[0]["out"], [0, 0, 1080, 960]); self.assertEqual(p[1]["out"], [0, 960, 1080, 1920])
        self.assertLess(p[0]["box"][0], 960); self.assertGreater(p[1]["box"][2], 960)
        for q in p:
            b = q["box"]; self.assertAlmostEqual((b[2] - b[0]) / (b[3] - b[1]), 1080 / 960, delta=0.02)
            self.assertTrue(0 <= b[0] and b[2] <= W and 0 <= b[1] and b[3] <= H)

    def test_active_speaker_switches_with_min_gap(self):
        act = lambda t: [(480, 450)] * 3 if t < 6 else [(1440, 460)] * 3
        r = podcast_split.frame(self.two(act), "podcast_multi", cfg={"layouts": {"podcast_split": {"mode": "active_speaker", "switch_min_s": 2}}})
        self.assertEqual(r.layout, "podcast:active_speaker")
        self.assertEqual([x["speaker"] for x in r.window["switches"]], [0, 1])
        self.assertEqual(r.path[1].t, 6)

    def test_active_without_activity_falls_back_to_split(self):
        r = podcast_split.frame(self.two(), "podcast_multi", cfg={"layouts": {"podcast_split": {"mode": "active_speaker"}}})
        self.assertEqual(r.layout, "podcast:split"); self.assertTrue(any("no activity data" in x for x in r.reasons))

    def test_one_seat_full_frame(self):
        r = podcast_split.frame(shot([Sample(t, [], [face(900, 450)]) for t in range(3)]), "podcast_multi")
        self.assertEqual(r.method, "full_frame"); self.assertIn("1 seat(s)", r.reasons[0])


class Gaming(unittest.TestCase):
    def test_cam_top_gameplay_follows_action_outside_cam(self):
        cam = Box(1500, 760, 1900, 1060, "Image", 0.4)
        smp = [Sample(t, [cam], [Box(1640, 820, 1760, 960, "face")], activity=[(400, 500), (420, 520), (1700, 900)]) for t in range(0, 10, 2)]
        r = gaming_facecam.frame(shot(smp), "facecam_screen", cfg={"layouts": {"gaming_facecam": {"cam_frac": 0.3}}})
        self.assertEqual(r.layout, "gaming:cam_top"); self.assertEqual(r.cam_h, 576); self.assertEqual(r.window["panel_h"], 1344)
        self.assertAlmostEqual(r.cam.w / r.cam.h, 1080 / 576, delta=0.02)
        self.assertLess(r.path[0].x + r.window["w"] / 2, 800)       # centred on the action at x ~410, cam point ignored

    def test_gameplay_only(self):
        r = gaming_facecam.frame(shot([Sample(t, [], []) for t in range(3)]), "gameplay")
        self.assertEqual(r.layout, "gaming:gameplay_only"); self.assertEqual(r.cam_h, 0)


class Passthrough(unittest.TestCase):
    def test_vertical_native(self):
        r = passthrough.frame(shot([Sample(0, [], [])], 1080, 1920), "vertical")
        self.assertEqual(r.window["scale"], 1.0); self.assertEqual(r.window["pad_px"], 0); self.assertEqual(r.confidence, 0.9)

    def test_tall_crop_and_landscape_pad(self):
        r = passthrough.frame(shot([Sample(0, [], [])], 720, 1600), "vertical")
        self.assertEqual(r.window["fit"], "crop"); self.assertEqual(r.window["h"], 1280)
        r2 = passthrough.frame(shot([Sample(0, [], [])], 1920, 1080), "talking_head", cfg={"layouts": {"passthrough": {"fit": "black_pad"}}})
        self.assertEqual(r2.window["fit"], "black_pad"); self.assertEqual(r2.window["pad_px"], 656)


class Sports(unittest.TestCase):
    def test_follows_activity(self):
        smp = [Sample(t, [], [], activity=[(200 + 150 * t, 600)]) for t in range(0, 10)]
        r = sports_follow.frame(shot(smp), "unknown", cfg={"layouts": {"sports_follow": {"pan_px_s": 500, "hold_frac": 0.12}}})
        self.assertGreater(r.path[-1].x, r.path[0].x)
        self.assertEqual(r.layout, "sports:follow_action")

    def test_route_unknown_to_sports_for_sports_type(self):
        smp = [Sample(t, [], [], activity=[(1000, 600)]) for t in range(3)]
        r = route(shot(smp), cfg=cfg_of("sports"))
        self.assertEqual(r.footage_type, "unknown"); self.assertEqual(r.method, "sports_follow")


if __name__ == "__main__":
    unittest.main()
