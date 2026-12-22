"""face_in_window: still pictures with people are ignored, live faces still flag REVIEW. Needs numpy + cv2 (engine venv);
skipped on the stdlib-only CI tests job."""
import unittest

try:
    import numpy as np, cv2  # noqa: F401
    HAVE = True
except Exception:
    HAVE = False

SEAM, W, H = 400, 540, 960


def texture(seed, h=120, w=100):
    r = np.random.default_rng(seed)
    return cv2.GaussianBlur((r.random((h, w, 3)) * 255).astype(np.uint8), (5, 5), 0)


def frame(seed, items):
    """items: [(patch, x, y)] pasted into the window panel (below SEAM). Background: page-like light grey + noise."""
    r = np.random.default_rng(1000 + seed)
    im = np.full((H, W, 3), 235, np.uint8); im[:SEAM] = 40
    im[SEAM:] = np.clip(im[SEAM:].astype(int) + r.integers(-2, 3, im[SEAM:].shape), 0, 255).astype(np.uint8)
    for p, x, y in items: im[SEAM + y:SEAM + y + p.shape[0], x:x + p.shape[1]] = p
    return im


def fake_detect(boxes):
    """Detector stub: frame index -> boxes in panel pixels (x, y, w, h, score); keyed by the panel array identity."""
    it = iter(boxes)
    return lambda img, min_size=60: next(it)


@unittest.skipUnless(HAVE, "numpy / cv2 not installed")
class FaceInWindow(unittest.TestCase):
    def run_check(self, frames, boxes):
        from bulk.qa_output import face_in_window
        F = [(float(i), im) for i, im in enumerate(frames)]
        return face_in_window(F, SEAM, detect=fake_detect(boxes))

    def test_photo_in_post_scrolling_is_pass(self):
        photo = texture(7)
        ys = [300, 260, 220, 180]                                       # page scrolls, picture unchanged
        frames = [frame(i, [(photo, 200, y)]) for i, y in enumerate(ys)]
        r = self.run_check(frames, [[(212, y + 15, 76, 90, 0.9)] for y in ys])
        self.assertEqual(r["status"], "PASS", r)
        self.assertEqual(len(r["evidence"]["still_picture_frames"]), 4)

    def test_live_guest_cam_is_review(self):
        frames = [frame(i, [(texture(50 + i), 200, 300)]) for i in range(4)]   # pixels change every sample
        r = self.run_check(frames, [[(212, 315, 76, 90, 0.9)]] * 4)
        self.assertEqual(r["status"], "REVIEW", r)

    def test_live_face_once_is_pass(self):
        frames = [frame(i, [(texture(50 + i), 200, 300)] if i == 2 else []) for i in range(4)]
        r = self.run_check(frames, [[], [], [(212, 315, 76, 90, 0.9)], []])
        self.assertEqual(r["status"], "PASS", r)

    def test_photo_plus_live_cam_is_review(self):
        photo = texture(7)
        frames = [frame(i, [(photo, 20, 100), (texture(80 + i), 380, 400)]) for i in range(3)]
        r = self.run_check(frames, [[(32, 115, 76, 90, 0.9), (392, 415, 76, 90, 0.9)]] * 3)
        self.assertEqual(r["status"], "REVIEW", r)

    def test_live_face_in_post_video_is_pass(self):
        frames = [frame(i, [(texture(50 + i), 200, 300)]) for i in range(4)]      # live pixels, but inside a page video box
        from bulk.qa_output import face_in_window
        F = [(float(i), im) for i, im in enumerate(frames)]
        r = face_in_window(F, SEAM, detect=fake_detect([[(212, 315, 76, 90, 0.9)]] * 4), in_media=lambda t, b: "Video")
        self.assertEqual(r["status"], "PASS", r); self.assertEqual(len(r["evidence"]["media_frames"]), 4)

    def test_live_cam_outside_media_still_review(self):
        frames = [frame(i, [(texture(50 + i), 200, 300), (texture(90 + i), 20, 20)]) for i in range(4)]
        from bulk.qa_output import face_in_window
        F = [(float(i), im) for i, im in enumerate(frames)]
        r = face_in_window(F, SEAM, detect=fake_detect([[(212, 315, 76, 90, 0.9), (30, 30, 70, 80, 0.9)]] * 4),
                           in_media=lambda t, b: "Video" if b[0] > 100 else None)
        self.assertEqual(r["status"], "REVIEW", r)

    def test_no_split_layout_is_pass(self):
        from bulk.qa_output import face_in_window
        self.assertEqual(face_in_window([], 0, detect=lambda *a, **k: [])["status"], "PASS")


def plan(keys=None):
    return {"video": [{"clips": [{"in": 10.0, "out": 20.0, "at": 0.0}],
                       "layout": {"panel": {"win": {"x": 600, "y": 0, "w": 1080, "h": 1080}, "keys": keys}}}]}


REC = {"media": [{"t": 12.0, "label": "Video", "box": [700, 100, 1100, 500]}],
       "cam_pos": [[10.0, 20.0, 1300, 600]], "cam_crop": [400, 300]}


class MediaLocator(unittest.TestCase):
    """Pure mapping, no numpy: output lower-panel pixels -> source pixels -> page picture box."""
    def loc(self, rec=REC, keys=None):
        from bulk.qa_output import media_locator
        return media_locator(plan(keys), rec, 840, 1920)

    def test_face_inside_post_video_is_media(self):
        self.assertEqual(self.loc()(2.0, (200, 200, 60, 80)), "Video")      # source centre (830, 240)

    def test_face_outside_media_is_not(self):
        self.assertIsNone(self.loc()(2.0, (700, 700, 60, 80)))              # source (1330, 740)

    def test_face_in_router_cam_crop_never_media(self):
        rec = dict(REC, media=REC["media"] + [{"t": 12.0, "label": "Image", "box": [1250, 550, 1750, 950]}])
        self.assertIsNone(self.loc(rec)(2.0, (700, 700, 60, 80)))

    def test_no_page_sample_near_in_time(self):
        self.assertIsNone(self.loc()(7.5, (200, 200, 60, 80)))              # source t 17.5, sample at 12.0

    def test_window_pan_keys_followed(self):
        self.assertIsNone(self.loc(keys=[[0.0, 1000, 0], [10.0, 1000, 0]])(2.0, (200, 200, 60, 80)))

    def test_box_must_be_bigger_than_face(self):
        rec = dict(REC, media=[{"t": 12.0, "label": "Image", "box": [800, 200, 870, 290]}])
        self.assertIsNone(self.loc(rec)(2.0, (200, 200, 60, 80)))

    def test_full_height_post_column_is_media(self):
        rec = dict(REC, media=[{"t": 12.0, "label": "Image", "box": [617, 3, 1191, 1080]}])   # X post column, run 51090889963
        self.assertEqual(self.loc(rec)(2.0, (200, 200, 60, 80)), "Image")

    def test_face_in_window_box_always_counts(self):
        rec = dict(REC, media=REC["media"] + [{"t": 12.0, "label": "Window", "box": [760, 180, 900, 320]}])
        self.assertIsNone(self.loc(rec)(2.0, (200, 200, 60, 80)))

    def test_missing_data_gives_no_locator(self):
        from bulk.qa_output import media_locator
        self.assertIsNone(media_locator(plan(), {}, 840))


if __name__ == "__main__":
    unittest.main()
