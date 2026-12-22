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

    def test_no_split_layout_is_pass(self):
        from bulk.qa_output import face_in_window
        self.assertEqual(face_in_window([], 0, detect=lambda *a, **k: [])["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
