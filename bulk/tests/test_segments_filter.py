"""Per-segment window filter (bulk.render_bridge.segments_filter): a synthetic 1920x1080 source (left half red, right
half blue) through cam crop + 3 window segments of different crop sizes -> 1080x1920, 300 frames, the lower panel colour
switches exactly at the segment starts. Needs ffmpeg (UCL_FFMPEG or PATH); skipped without it."""
import os, shutil, subprocess, tempfile, unittest
from bulk.render_bridge import segments_filter

FF = os.environ.get("UCL_FFMPEG") or shutil.which("ffmpeg")
FP = os.path.join(os.path.dirname(FF), "ffprobe") if FF and os.path.exists(os.path.join(os.path.dirname(FF), "ffprobe")) else shutil.which("ffprobe")
SEGS = [{"t0": 0, "t1": 3.2, "w": 604, "h": 730, "keys": [(0, 100, 100), (2.0, 100, 100), (3.0, 200, 120)]},
        {"t0": 3.2, "t1": 6.7, "w": 892, "h": 1078, "keys": [(3.2, 1000, 0)]},
        {"t0": 6.7, "t1": 99, "w": 700, "h": 846, "keys": [(6.7, 150, 50)]}]


@unittest.skipIf(not FF, "ffmpeg not installed")
class SegmentsFilter(unittest.TestCase):
    def test_switch_times_and_size(self):
        f = ["[0:v]fps=30,split[c1][c2]", "[c1]crop=616:350:0:730,scale=1080:612:flags=lanczos[cam]",
             *segments_filter("c2", "game", SEGS, 1080, 1308), "[cam][game]vstack[st]"]
        src = "color=c=red:s=960x1080:r=30:d=10[a];color=c=blue:s=960x1080:r=30:d=10[b];[a][b]hstack"
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "o.mp4")
            subprocess.run([FF, "-v", "error", "-y", "-f", "lavfi", "-i", src, "-filter_complex", ";".join(f), "-map", "[st]",
                            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", out], check=True)
            raw = subprocess.run([FF, "-v", "error", "-i", out, "-vf", "crop=1080:1308:0:612,scale=4:4", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                 capture_output=True, check=True).stdout
            size = subprocess.run([FF, "-v", "error", "-i", out, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True).stdout
        self.assertEqual(len(size), 1080 * 1920)                       # 1080x1920 frame
        n = len(raw) // 48; self.assertEqual(n, 300)
        col = ["R" if sum(raw[i * 48:(i + 1) * 48][0::3]) > sum(raw[i * 48:(i + 1) * 48][2::3]) else "B" for i in range(n)]
        sw = [i for i in range(1, n) if col[i] != col[i - 1]]
        self.assertEqual(sw, [96, 201])                                # 3.2 s and 6.7 s at 30 fps
        self.assertEqual((col[0], col[100], col[250]), ("R", "B", "R"))

    def test_one_segment_is_plain_crop(self):
        f = segments_filter("c2", "game", SEGS[:1], 1080, 1308)
        self.assertEqual(len(f), 1); self.assertIn("crop=604:730", f[0])


if __name__ == "__main__":
    unittest.main()


class SegmentsOut(unittest.TestCase):
    SRC = [{"t0": 0, "t1": 10, "w": 604, "h": 730, "scale": 1.788, "kind": "Video", "path": [[0, 620, 40], [8, 620, 40], [9, 640, 60]]},
           {"t0": 10, "t1": 30, "w": 700, "h": 846, "scale": 1.543, "kind": "Video", "path": [[10, 640, 200]]}]

    def test_map_to_output_clock(self):
        from bulk.render_bridge import segments_out
        beats = [{"s": 2, "e": 7, "at": 0}, {"s": 8, "e": 14, "at": 5}, {"s": 20, "e": 25, "at": 11}]
        so = segments_out(self.SRC, beats, 1920, 1080)
        self.assertEqual([(x["t0"], x["seg"]) for x in so], [(0.0, 0), (7.0, 1)])    # src 10 s = out 5 + 2 = 7 s
        self.assertEqual(so[0]["w"], 604); self.assertEqual(so[1]["w"], 700)
        self.assertEqual(so[1]["keys"][0][1:], (640, 200))

    def test_short_output_piece_joins_neighbour(self):
        from bulk.render_bridge import segments_out
        beats = [{"s": 2, "e": 9.5, "at": 0}, {"s": 9.5, "e": 11, "at": 7.5}]        # 1 s of segment 0 then 1 s of seg 1 ... short
        so = segments_out(self.SRC, beats, 1920, 1080)
        self.assertEqual(len(so), 1); self.assertEqual(so[0]["seg"], 0)
