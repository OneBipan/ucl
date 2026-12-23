"""Text placement engine (bulk/placement.py), stdlib only. Geometry modelled on tjr5 c5 (cam bottom-left 82,730 450x350,
post column 617-1191 px) in the zoomed layout (window 606 px -> scale 1.78)."""
import unittest
from bulk import placement as PL

PLATFORM = {"targets": ["tiktok", "reels", "shorts"], "safe_zones": {"tiktok": {"top": 130, "bottom": 420, "left": 40, "right": 140},
            "reels": {"top": 110, "bottom": 400, "left": 40, "right": 130}, "shorts": {"top": 100, "bottom": 360, "left": 40, "right": 130}}}


def c5_rec(header=True, faces=True):
    tg = {"t": 9.3, "box": [617, 140, 1191, 1080], "label": "Image"}
    if header: tg["header"] = [617, 50, 1191, 140]
    return {"used": "router", "window": [606, 732], "scale": 1.7822, "panel_h": 1306, "cam_h": 614, "cam_crop": [450, 256],
            "cam_pos": [[9.3, 26.09, 82, 760]], "shots": [{"path": [{"t": 9.3, "x": 602, "y": 34}]}],
            "targets": [tg], "faces": [{"t": 9.3, "box": [240, 830, 360, 990]}] if faces else []}


class Margins(unittest.TestCase):
    def test_union(self):
        self.assertEqual(PL.safe_margins(PLATFORM), {"top": 130, "bottom": 420, "left": 40, "right": 140})
        self.assertEqual(PL.safe_margins({}), {"top": 0, "bottom": 0, "left": 0, "right": 0})


class Choose(unittest.TestCase):
    def test_seam_when_free(self):
        r = PL.choose([[0, 100, 1080, 500]], {"top": 0, "bottom": 0}, 150, seam=800)
        self.assertEqual((r["mode"], r["y"]), ("seam", 800))

    def test_nearest_free_band_when_seam_blocked(self):
        r = PL.choose([[0, 700, 1080, 1700]], {"top": 100, "bottom": 300}, 150, seam=800)
        self.assertEqual(r["mode"], "free_band"); self.assertLessEqual(r["band"][1], 700); self.assertGreaterEqual(r["band"][0], 100)

    def test_never_over_face(self):
        face = [400, 300, 700, 650]
        r = PL.choose([face], {"top": 0, "bottom": 0}, 200, seam=500)
        self.assertTrue(r["band"][1] <= face[1] or r["band"][0] >= face[3], r)

    def test_safe_zone_respected(self):
        r = PL.choose([[0, 300, 1080, 1920]], {"top": 130, "bottom": 420}, 120, seam=1700)
        self.assertGreaterEqual(r["band"][0], 130); self.assertLessEqual(r["band"][1], 1920 - 420)

    def test_no_room(self):
        r = PL.choose([[0, 0, 1080, 1920]], {}, 100, seam=900)
        self.assertEqual(r["mode"], "no_room"); self.assertEqual(r["y"], 900)

    def test_side_blocker_ignored_when_text_narrow(self):
        r = PL.choose([[0, 700, 60, 900]], {"top": 0, "bottom": 0, "left": 80, "right": 80}, 150, box_w=800, seam=800)
        self.assertEqual(r["mode"], "seam")


def focus_rec():
    """Zoom-to-focus record (framing/focus.py): c5 post video 626,170-1170,507 + author line, crop 604x730
    (scale 1.788) at 596,0 as framing/focus.crop_for gives it (screen top), cam panel 612, face in the cam."""
    tg = {"t": 9.0, "box": [626, 170, 1170, 507], "label": "Video", "kind": "focus", "header": [626, 66, 1170, 170], "crop": [596, 0, 604, 730]}
    return {"used": "router", "window": [604, 730], "scale": 1.788, "panel_h": 1308, "cam_h": 612, "cam_crop": [616, 350],
            "cam_pos": [[0, 30, 0, 730]], "shots": [{"path": [{"t": 9.0, "x": 596, "y": 0}]}], "targets": [tg],
            "faces": [{"t": 9.0, "box": [240, 830, 360, 990]}], "segments": [{"t0": 0, "t1": 30, "w": 604, "h": 730, "scale": 1.788}]}


class FocusPlacement(unittest.TestCase):
    def test_never_over_face_or_focus(self):
        g = PL.geometry(focus_rec(), seam=612); m = PL.safe_margins(PLATFORM)
        foc = next(b for b in g["blockers"] if b["kind"] == "focus")["box"]
        self.assertTrue(895 < foc[1] < 920 and 1515 < foc[3] < 1540, foc)   # the video in output px
        t = PL.place(g, m, 612, 185, box_w=900, role="title_cam")
        self.assertNotEqual(t["mode"], "no_room"); self.assertFalse(set(t["over"]) & set(PL.HARD), t)
        self.assertLessEqual(t["band"][0], 612)                              # title starts in the cam panel
        c = PL.place(g, m, 612, 154, extra=[[0, t["band"][0], 1080, t["band"][1]]])
        self.assertFalse(set(c["over"]) & set(PL.HARD), c)
        self.assertTrue(c["band"][0] >= t["band"][1] or c["band"][1] <= t["band"][0], (c, t))   # no text on text

    def test_strict_when_room(self):
        rec = focus_rec(); rec["faces"] = [{"t": 9.0, "box": [250, 760, 330, 860]}]    # small face high in the cam
        g = PL.geometry(rec, seam=612); c = PL.place(g, PL.safe_margins(PLATFORM), 612, 154)
        self.assertEqual(c["level"], "strict"); self.assertEqual(c["over"], [])


class Geometry(unittest.TestCase):
    def test_c5_blockers(self):
        g = PL.geometry(c5_rec(), seam=614)
        kinds = {b["kind"] for b in g["blockers"]}; self.assertTrue(g["known"])
        self.assertEqual(kinds, {"face_cam", "focus", "header", "page"})
        face = next(b for b in g["blockers"] if b["kind"] == "face_cam")["box"]
        self.assertTrue(0 < face[1] < face[3] < 614)                       # the cam face sits inside the cam panel
        hdr = next(b for b in g["blockers"] if b["kind"] == "header")["box"]
        self.assertLessEqual(hdr[1], 614 + 40)                              # header is at the top of the window

    def test_c5_zoomed_never_over_face_or_focus(self):
        g = PL.geometry(c5_rec(), seam=614); m = PL.safe_margins(PLATFORM)
        r = PL.place(g, m, 614, 190)                 # legacy zoomed c5 (target = whole column): seam band, over the header only
        self.assertEqual(r["level"], "seam_band")
        self.assertFalse(set(r["over"]) & set(PL.HARD), r)
        self.assertLessEqual(r["band"][1], 1920 - m["bottom"]); self.assertGreaterEqual(r["band"][0], m["top"])

    def test_native_c5_title_strict(self):
        rec = c5_rec(); rec.update(window=[1080, 1080], scale=1.0, panel_h=1080, cam_crop=[450, 350], cam_pos=[[9.3, 26.09, 82, 730]])
        rec["shots"] = [{"path": [{"t": 9.3, "x": 617, "y": 0}]}]; rec["targets"][0]["header"] = None
        g = PL.geometry(rec, seam=840); r = PL.place(g, PL.safe_margins(PLATFORM), 840, 190)
        self.assertEqual(r["level"], "strict")
        for b in g["blockers"]: self.assertTrue(r["band"][1] <= b["box"][1] or r["band"][0] >= b["box"][3] or
                                                not PL._x_overlap(70, 1010, b["box"][0], b["box"][2]), (r, b))

    def test_no_faces_assumes_cam_middle(self):
        g = PL.geometry(c5_rec(faces=False), seam=614)
        self.assertIn("face_cam_assumed", {b["kind"] for b in g["blockers"]})

    def test_unknown_geometry(self):
        self.assertFalse(PL.geometry(None, 614)["known"]); self.assertIsNone(PL.place(PL.geometry(None, 614), {}, 614, 100))
        self.assertFalse(PL.geometry({"used": "engine_fallback"}, 614)["known"])


if __name__ == "__main__":
    unittest.main()
