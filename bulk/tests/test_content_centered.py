"""content_centered output check + centred-column render (owner 2026-12-23, run 51380791886 c6: post flush left, divider
and sidebar sliver on the right). Synthetic 1080x1920 output frames; the real run 5 c6 frames when present locally.
Render: side_fill crop + page-colour pad through ffmpeg (skipped without ffmpeg)."""
import os, shutil, subprocess, tempfile, unittest

try:
    import numpy as np
except Exception:          # pragma: no cover
    np = None
from bulk import qa_output as Q
from bulk.render_bridge import _src_crop, segments_filter, segments_out

SEAM = 606
FF = os.environ.get("UCL_FFMPEG") or shutil.which("ffmpeg")
REAL = "/workspace/work/ucl/r51380791886/public-6"


def frame(x1, x2, divider=None, sliver=None, page=True, title=None):
    """Output frame: cam rows noise, lower panel white page with a post (text lines + a picture) from x1 to x2."""
    r = np.random.default_rng(int(x1) + 7)
    im = np.full((1920, 1080, 3), 254, np.uint8)
    im[:SEAM] = r.integers(30, 220, (SEAM, 1080, 3), dtype=np.uint8)
    if not page:
        im[SEAM:] = r.integers(0, 255, (1920 - SEAM, 1080, 3), dtype=np.uint8); return im
    for y in range(700, 1000, 42): im[y:y + 22, x1:x2 - int(r.integers(0, 120))] = 40
    im[1040:1600, x1:x2] = r.integers(0, 200, (560, x2 - x1, 3), dtype=np.uint8)
    im[1700:1722, x1:x1 + 40] = 60; im[1700:1722, x2 - 30:x2] = 60
    if divider: im[SEAM:, divider:divider + 3] = 246
    if sliver: im[SEAM:, sliver:sliver + 3] = 244; im[900:930, sliver + 5:1080] = 40
    if title: im[title[0]:title[1], 150:930] = 45
    return im


@unittest.skipIf(np is None, "numpy missing")
class ContentCentered(unittest.TestCase):
    def test_run5_c6_like_review(self):
        F = [(t, frame(0, 988, divider=1014, sliver=1068)) for t in (1, 2, 3)]
        r = Q.content_centered(F, SEAM)
        self.assertEqual(r["status"], "REVIEW")
        iss = " ".join(i for f in r["evidence"]["frames"] for i in f["issues"])
        for k in ("off-centre", "touches the left edge", "divider / border line at the right", "right side"):
            self.assertIn(k, iss)

    def test_centred_pass(self):
        F = [(t, frame(33, 1047)) for t in (1, 2, 3)]
        r = Q.content_centered(F, SEAM)
        self.assertEqual(r["status"], "PASS", r)
        f0 = r["evidence"]["frames"][0]; self.assertLessEqual(abs(f0["left"] - f0["right"]), 2)

    def test_small_asymmetry_within_tolerance(self):
        self.assertEqual(Q.content_centered([(t, frame(30, 1040)) for t in (1, 2)], SEAM)["status"], "PASS")   # 30 / 40
        self.assertEqual(Q.content_centered([(t, frame(20, 1030)) for t in (1, 2)], SEAM)["status"], "REVIEW")  # 20 / 50

    def test_divider_inside_margin_review_even_when_symmetric(self):
        F = [(t, frame(40, 1040, divider=1062)) for t in (1, 2)]
        r = Q.content_centered(F, SEAM); self.assertEqual(r["status"], "REVIEW")
        self.assertTrue(any("divider" in i for f in r["evidence"]["frames"] for i in f["issues"]))

    def test_no_page_frames_skipped(self):
        r = Q.content_centered([(t, frame(0, 0, page=False)) for t in (1, 2)], SEAM)
        self.assertEqual(r["status"], "SKIPPED")

    def test_title_band_masked(self):
        F = [(t, frame(33, 1047, title=(640, 700))) for t in (1, 2)]
        self.assertEqual(Q.content_centered(F, SEAM, mask_rows=[(630, 710)])["status"], "PASS")

    def test_one_bad_frame_of_many_is_not_review(self):
        F = [(1, frame(33, 1047)), (2, frame(0, 988, divider=1014)), (3, frame(33, 1047)), (4, frame(33, 1047))]
        r = Q.content_centered(F, SEAM)
        self.assertEqual(r["status"], "PASS"); self.assertEqual(r["evidence"]["frames_with_issues"], 1)

    @unittest.skipIf(not os.path.exists(os.path.join(REAL, "f_21.png")), "run 5 c6 frames not present")
    def test_real_run5_c6_frames_review(self):
        import cv2
        F = [(n, cv2.imread(os.path.join(REAL, n))) for n in ("f_3.png", "f_21.png", "f_40.png")]
        r = Q.content_centered(F, SEAM, mask_rows=[(568, 753)])
        self.assertEqual(r["status"], "REVIEW")
        f = r["evidence"]["frames"][1]; self.assertLessEqual(f["left"], 3); self.assertGreater(f["right"], 80)


class SideFillRender(unittest.TestCase):
    def test_crop_text(self):
        self.assertEqual(_src_crop(592, 716, "602", "0", None), "crop=592:716:602:0")
        t = _src_crop(592, 716, "602", "0", {"l": 4, "r": 6, "color": [255, 255, 255]})
        self.assertEqual(t, "crop=582:716:606:0,pad=592:716:4:0:color=0xFFFFFF")
        e = _src_crop(592, 716, "'if(lt(t\\,1.000)\\,600\\,602)'", "0", {"l": 16, "r": 0, "color": [10, 20, 30]})
        self.assertIn("'if(lt(t\\,1.000)\\,600\\,602)+16'", e); self.assertIn("color=0x1E140A", e)

    def test_segments_out_keeps_fill_and_negative_x(self):
        src = [{"t0": 0, "t1": 10, "w": 600, "h": 726, "scale": 1.8, "kind": "Video", "path": [[0, -10, 0]],
                "side_fill": {"l": 16, "r": 0, "color": [255, 255, 255]}}]
        so = segments_out(src, [{"s": 0, "e": 10, "at": 0}], 1920, 1080)
        self.assertEqual(so[0]["side_fill"]["l"], 16); self.assertEqual(so[0]["keys"][0][1], -10)

    @unittest.skipIf(not FF, "ffmpeg not installed")
    def test_ffmpeg_pad_page_colour(self):
        segs = [{"t0": 0, "t1": 99, "w": 600, "h": 726, "keys": [(0, -20, 0)], "side_fill": {"l": 20, "r": 20, "color": [200, 200, 200]}}]
        f = segments_filter("c2", "game", segs, 1080, 1306)
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "o.png")
            subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=1920x1080:d=1", "-filter_complex",
                            ";".join(f), "-map", "[game]", "-frames:v", "1", out], check=True)
            raw = subprocess.run([FF, "-v", "error", "-i", out, "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
        self.assertEqual(len(raw), 1080 * 1306)
        row = raw[600 * 1080:601 * 1080]
        self.assertGreater(row[5], 180); self.assertGreater(row[1074], 180); self.assertLess(row[540], 30)   # fill both sides, source black


if __name__ == "__main__":
    unittest.main()
