"""Run 51326272201 fixes: edge_band QA (flat rows at the top of the cam panel in c3/c4/c5, cam strip at the left of c4's
lower panel), window_edges on the rendered segments / output clock (c6 't=56.33' was a source-clock time), cam crop
inside the pixel-exact cam rect, fit-inside window segments. numpy / cv2 parts skip on the stdlib CI job; the ffmpeg
render test skips without ffmpeg."""
import os, shutil, subprocess, tempfile, unittest

try:
    import numpy as np
    HAVE = True
except Exception:
    HAVE = False

SEAM = 614


def frame(seed=0, top_band=0, left_strip=0, pad_bottom=0, bar=False):
    """1080x1920 output-like frame: textured cam panel (rows 0..SEAM), white page lower panel with a texture block."""
    r = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:SEAM, 0:1080].astype(np.float32)
    im = np.full((1920, 1080, 3), 252, np.uint8)
    cam = (110 + 60 * np.sin(xx / 41.0 + seed) * np.cos(yy / 29.0) + r.normal(0, 4, (SEAM, 1080))).clip(0, 255).astype(np.uint8)
    im[:SEAM] = cam[..., None]
    im[900:1500, 40:1040] = (r.random((600, 1000, 1)) * 120 + 40).astype(np.uint8)       # a video block in the post
    im[700:720, 40:700] = 30                                                               # a text line
    if top_band: im[:top_band] = 253
    if left_strip:
        ys = np.arange(1360, 1920)[:, None]; xs = np.arange(left_strip)[None, :]
        im[1360:1920, :left_strip] = (60 + 30 * np.sin(ys / 17.0) + 0 * xs)[..., None].astype(np.uint8)
    if pad_bottom: im[-pad_bottom:] = 0
    if bar: im[SEAM - 6:SEAM] = (0, 215, 255)
    return im


@unittest.skipUnless(HAVE, "numpy not installed")
class EdgeBand(unittest.TestCase):
    def run_(self, frames, P=None):
        from bulk.qa_output import edge_band
        return edge_band([(float(i), f) for i, f in enumerate(frames)], SEAM, P)

    def test_clean_frame_pass(self):
        r = self.run_([frame(0), frame(1)], {"graphics": []})
        self.assertEqual(r["status"], "PASS", r)

    def test_white_rows_on_top_of_cam_review(self):
        for n in (10, 7, 6):                                      # run 51326272201: c3 10 rows, c4 / c5 7 rows
            r = self.run_([frame(0, top_band=n)], {"graphics": []})
            self.assertEqual(r["status"], "REVIEW", (n, r)); b = r["evidence"]["bands"][0]
            self.assertEqual((b["panel"], b["edge"], b["px"]), ("cam", "top", n))

    def test_two_rows_tolerated(self):
        self.assertEqual(self.run_([frame(0, top_band=2)], {"graphics": []})["status"], "PASS")

    def test_thin_rows_not_flagged(self):                         # owner-approved c11_D024: 4 white rows on top of the cam
        for n in (3, 4, 5):
            r = self.run_([frame(0, top_band=n)], {"graphics": []})
            self.assertEqual(r["status"], "PASS", (n, r)); self.assertTrue(r["evidence"]["not_flagged"], r)

    def test_thick_black_letterbox_not_flagged(self):             # owner-approved Karma Lake: >= 40 px black above the cam
        im = frame(0); im[:60] = 2
        self.assertEqual(self.run_([im], {"graphics": []})["status"], "PASS")

    def test_progress_bar_rows_skipped(self):
        r = self.run_([frame(0, bar=True)], {"graphics": [{"id": "progress_bar"}]})
        self.assertEqual(r["status"], "PASS", r)
        r = self.run_([frame(0, bar=True)], {"graphics": []})       # no bar planned: a flat 6-row band at the seam
        self.assertEqual(r["status"], "REVIEW", r)

    def test_cam_strip_in_lower_panel_review(self):
        r = self.run_([frame(0, left_strip=6)], {"graphics": []})     # c4: cam pixels x 0-5, y 1360-1920
        self.assertEqual(r["status"], "REVIEW", r)
        self.assertTrue(any(b.get("kind") == "foreign_strip" and b["edge"] == "left" for b in r["evidence"]["bands"]), r)

    def test_page_background_to_the_edge_is_content(self):
        im = frame(0); im[SEAM:SEAM + 80] = 252                      # white page margin at the top of the lower panel
        self.assertEqual(self.run_([im], {"graphics": []})["status"], "PASS")

    def test_black_pad_at_bottom_review(self):
        r = self.run_([frame(0, pad_bottom=8)], {"graphics": []})
        self.assertEqual(r["status"], "REVIEW", r)
        self.assertTrue(any(b["panel"] == "window" and b["edge"] == "bottom" for b in r["evidence"]["bands"]))


class WindowEdgesClock(unittest.TestCase):
    """targets are recorded on the source clock; the check maps them to the output clock and the rendered segment."""
    REC = {"used": "router", "window": [614, 742], "shots": [{"path": [{"t": 0, "x": 618, "y": 0}]}],
           "targets": [{"t": 56.33, "box": [625, 241, 1170, 551], "label": "Video", "crop": [618, 0, 614, 742]},
                       {"t": 47.0, "box": [625, 241, 1170, 551], "label": "Video", "crop": [618, 0, 614, 742]}]}

    def plan(self, w, x=618):
        segs = [{"t0": 0.0, "t1": 43.45, "w": w, "h": int(w / 0.827), "s": 1080 / w, "keys": [(0.0, x, 0)]}]
        clips = [{"in": 9.4, "out": 46.39, "at": 0.0}, {"in": 48.94, "out": 58.8, "at": 36.99}]   # src 46.39-48.94 cut
        return {"video": [{"clips": clips, "layout": {"panel": {"win": {"w": w, "segs_out": segs}}}}]}

    def run_(self, P):
        from bulk.qa_output import window_edges
        return window_edges([], SEAM, self.REC, P)

    def test_whole_player_in_rendered_window_pass(self):
        r = self.run_(self.plan(614))
        self.assertEqual(r["status"], "PASS", r); self.assertEqual(r["evidence"]["not_shown"], [47.0])
        self.assertIn("output clock", r["evidence"]["checked_on"])

    def test_rendered_window_narrower_review_with_output_time(self):
        r = self.run_(self.plan(432, 682))                          # run 51326272201 c6 geometry
        self.assertEqual(r["status"], "REVIEW", r)
        self.assertIn("t_src=56.33 (out 44.38 s)", r["evidence"]["issues"][0])

    def test_without_plan_router_crop(self):
        from bulk.qa_output import window_edges
        rec = dict(self.REC, targets=[dict(self.REC["targets"][0], crop=[682, 38, 432, 522])])
        r = window_edges([], SEAM, rec, None)
        self.assertEqual(r["status"], "REVIEW")


class CamCrop(unittest.TestCase):
    def test_inside_clean_rect_even_inward(self):
        from framing.interface import Box
        from bulk.render_bridge import cam_crop
        cam = Box(1, 733, 619, 1080)                                 # odd edges (pixel-exact rect)
        cw, ch, pos = cam_crop([(0, 10, cam)], 614, 1920, 1080)
        a, e, x, y = pos[0]
        self.assertTrue(x >= 1 and y >= 733 and x + cw <= 619 and y + ch <= 1080, (cw, ch, x, y))
        self.assertEqual((x % 2, y % 2, cw % 2, ch % 2), (0, 0, 0, 0))
        self.assertAlmostEqual(cw / ch, 1080 / 614, delta=0.02)

    def test_two_shots_one_size(self):
        from framing.interface import Box
        from bulk.render_bridge import cam_crop
        cw, ch, pos = cam_crop([(0, 5, Box(0, 730, 620, 1080)), (5, 9, Box(1300, 0, 1910, 344))], 614, 1920, 1080)
        for (a, e, x, y), b in zip(pos, (Box(0, 730, 620, 1080), Box(1300, 0, 1910, 344))):
            self.assertTrue(x >= b.x1 and y >= b.y1 and x + cw <= b.x2 and y + ch <= b.y2)


FF = os.environ.get("UCL_FFMPEG") or shutil.which("ffmpeg")


class FitSegments(unittest.TestCase):
    def test_segments_out_carries_fit(self):
        from bulk.render_bridge import segments_out
        fit = {"s": 1.163, "ox": 184, "oy": 0, "fill": "blur"}
        so = segments_out([{"t0": 0, "t1": 20, "w": 612, "h": 1080, "scale": 1.163, "fit": fit, "kind": "Video", "path": [[0, 618, 0]]}],
                          [{"s": 1, "e": 9, "at": 0}], 1920, 1080)
        self.assertEqual(so[0]["fit"], fit); self.assertAlmostEqual(so[0]["s"], 1.163)

    def test_filter_has_blur_fill_and_whole_crop(self):
        from bulk.render_bridge import segments_filter
        f = segments_filter("c2", "game", [{"t0": 0, "t1": 9, "w": 612, "h": 1080, "fit": {"s": 1.163}, "keys": [(0, 618, 0)]}], 1080, 1256)
        j = ";".join(f)
        self.assertIn("crop=612:1080:618:0", j); self.assertIn("boxblur", j); self.assertIn("overlay=(1080-712)/2:(1256-1256)/2", j)

    @unittest.skipIf(not FF or not HAVE, "ffmpeg / numpy not installed")
    def test_render_fit_and_plain_segments(self):
        """Synthetic 1920x1080 source: a tall red 'video' 568x1076 at x 618 on a blue page. Segment 0 fit inside, segment 1
        plain zoom: 1080x1920 output; in segment 0 the whole red video is visible (top and bottom rows red at the centre)
        and the sides are filled (no black pad columns)."""
        from bulk.render_bridge import segments_filter
        segs = [{"t0": 0, "t1": 2, "w": 612, "h": 1080, "fit": {"s": 1.163}, "keys": [(0, 596, 0)]},
                {"t0": 2, "t1": 9, "w": 604, "h": 702, "keys": [(2, 618, 100)]}]
        f = ["[0:v]fps=10,split[c1][c2]", "[c1]crop=600:340:0:740,scale=1080:664:flags=lanczos[cam]",
             *segments_filter("c2", "game", segs, 1080, 1256), "[cam][game]vstack[st]"]
        src = "color=c=blue:s=1920x1080:r=10:d=4[bg];color=c=red:s=568x1076:r=10:d=4[v];[bg][v]overlay=618:2"
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "o.mp4")
            subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", src, "-filter_complex", ";".join(f), "-map", "[st]",
                            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", out], check=True)
            raw = subprocess.run([FF, "-v", "error", "-ss", "0.5", "-i", out, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                 capture_output=True, check=True).stdout
        im = np.frombuffer(raw, np.uint8).reshape(1920, 1080, 3).astype(int)
        low = im[664:]
        self.assertGreater(low[6, 540, 0], 180); self.assertGreater(low[-6, 540, 0], 180)       # video top + bottom in view
        self.assertGreater(low[:, :20].mean(), 20)                                             # side fill, not black pad


if __name__ == "__main__":
    unittest.main()
