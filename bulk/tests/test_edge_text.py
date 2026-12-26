"""Text lines cut by a panel's crop edge (2026-12-26, bulk/edgetext.py, spec render.edge_text, QA edge_text). Local render-job
simulation of the TJR clip: the cam crop ended 4 rows into the creator's burned-in caption (a yellow word sliced at the
bottom of the cam panel, above the seam) and the window top cut a bold overlay line; no QA check saw either.
numpy parts skip without numpy; renders skip without ffmpeg."""
import json, os, shutil, subprocess, tempfile, unittest
from bulk import edgetext as ET, qa_registry as QR, edl as E
from bulk.tests.test_edl import plan
from bulk.tests.test_text_system import tjr

try:
    import numpy as np
except Exception: np = None
FF = shutil.which("ffmpeg")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def page(H=400, W=300, lines=(), texture=None):
    """White grey frame; each line (y0, y1) = rows of 2-px black strokes every 6 px (glyph-like steps)."""
    g = np.full((H, W), 255.0, np.float32)
    for y0, y1 in lines:
        for x in range(10, W - 10, 6): g[y0:y1 + 1, x:x + 2] = 0
    if texture:
        for x in range(0, W, 6): g[texture[0]:texture[1], x:x + 2] = 0
    return g


@unittest.skipIf(np is None, "numpy missing")
class TestCutLines(unittest.TestCase):
    def test_bottom_edge_through_a_line(self):
        r = ET.cut_lines(page(lines=[(190, 210)]), (0, 50, 300, 150))
        self.assertEqual(len(r), 1); self.assertEqual(r[0]["edge"], "bottom")
        self.assertEqual(r[0]["inside_px"], 10); self.assertEqual(r[0]["outside_px"], 11); self.assertEqual(r[0]["line"], [190, 199])

    def test_top_edge_through_a_line(self):
        r = ET.cut_lines(page(lines=[(190, 210)]), (0, 200, 300, 100))
        self.assertEqual([(c["edge"], c["inside_px"], c["outside_px"]) for c in r], [("top", 11, 10)])

    def test_line_wholly_inside_or_outside_is_not_cut(self):
        g = page(lines=[(190, 210)])
        self.assertEqual(ET.cut_lines(g, (0, 50, 300, 170)), [])        # bottom 220: line inside with a gap
        self.assertEqual(ET.cut_lines(g, (0, 50, 300, 130)), [])        # bottom 180: line below, quiet rows at the edge

    def test_frame_border_and_texture_are_not_cut(self):
        self.assertEqual(ET.cut_lines(page(lines=[(390, 399)]), (0, 250, 300, 150)), [])     # crop ends on the frame border
        self.assertEqual(ET.cut_lines(page(texture=(60, 400)), (0, 50, 300, 150)), [])       # striped picture, no line end

    def test_camera_like_rows_are_not_text(self):
        g = np.tile(np.linspace(20, 230, 300, dtype=np.float32), (400, 1))                 # smooth gradient: no sharp steps
        g[190:211, 40:60] = 255                                                            # one bright object, 2 steps per row
        self.assertEqual(ET.cut_lines(g, (0, 50, 300, 150)), [])

    def test_bold_glyph_middles_keep_the_line_whole(self):
        g = page(lines=[(190, 200), (206, 210)])
        g2 = g.copy()
        for x in range(10, 290, 24): g2[201:206, x:x + 2] = 0                           # thin rows between: few steps
        r = ET.cut_lines(g2, (0, 50, 300, 150))
        self.assertEqual(r[0]["outside_px"], 11)                                           # 200..210 followed as one line


@unittest.skipIf(np is None, "numpy missing")
class TestFixes(unittest.TestCase):
    def test_trim_cam_same_aspect(self):
        L = {"cam": {"w": 446, "h": 332, "keys": [[0.0, 84, 738], [9.75, 84, 738]]}}
        rep = ET.trim_cam(L, [{"panel": "cam", "edge": "bottom", "inside_px": 4, "t": 1.0}, {"panel": "cam", "edge": "bottom", "inside_px": 6, "t": 2.0}])
        self.assertTrue(rep["applied"]); self.assertEqual(rep["bottom"], 8); self.assertEqual(L["cam"]["h"], 324)
        self.assertAlmostEqual(L["cam"]["w"] / L["cam"]["h"], 446 / 332, delta=0.01)
        self.assertEqual(L["cam"]["keys"][0][2], 738); self.assertEqual(L["cam"]["keys"][0][1], 84 + (446 - L["cam"]["w"]) // 2 // 2 * 2)
        self.assertEqual(L["cam"]["edge_trim"]["to"], [L["cam"]["w"], 324])

    def test_trim_cam_too_large_left_for_qa(self):
        L = {"cam": {"w": 400, "h": 300, "keys": [[0.0, 0, 0]]}}
        rep = ET.trim_cam(L, [{"panel": "cam", "edge": "bottom", "inside_px": 70, "t": 1.0}], max_frac=0.2)
        self.assertFalse(rep["applied"]); self.assertEqual(L["cam"]["h"], 300)

    def test_window_moved_while_the_line_is_there(self):
        lines = [(k * 40, k * 40 + 13) for k in range(27)]
        F = [(round((k + 0.5) / 4, 3), page(1080, 900, lines)) for k in range(8)]
        L = {"id": "facecam_screen", "seam": 806, "window": {"x": 100, "y": 105, "w": 600, "h": 500}, "keys": None}
        found = ET.scan({"layout": L}, frames=F, sides=False)      # top / bottom only (the fixture's lines also run past both sides)
        self.assertTrue(found and all(f["panel"] == "window" for f in found))
        reps = ET.window_shift(L, found, F, 4.0, 2.0, 1080)
        self.assertTrue(any(r["applied"] for r in reps), reps)
        self.assertEqual(ET.scan({"layout": L}, frames=F, sides=False), [])
        self.assertTrue(all(f["edge"] in ("left", "right") for f in ET.scan({"layout": L}, frames=F)))   # side cuts: bulk/winframe.py
        moved = next(r for r in reps if r["applied"]); self.assertLessEqual(abs(moved["dy"]), 0.08 * 500)

    def test_one_sample_cut_is_not_moved(self):
        F = [(0.125, page(1080, 900, [(100, 113)])), (0.375, page(1080, 900, []))]
        L = {"id": "facecam_screen", "seam": 806, "window": {"x": 100, "y": 105, "w": 600, "h": 500}, "keys": None}
        reps = ET.window_shift(L, ET.scan({"layout": L}, frames=F), F, 4.0, 0.5, 1080)
        self.assertFalse(reps[0]["applied"]); self.assertIn("not moved", reps[0]["why"])

    def test_moving_window_edges_are_not_held_cuts(self):
        L = {"id": "facecam_screen", "seam": 806, "window": {"x": 100, "y": 105, "w": 600, "h": 500}, "keys": [[0.0, 100, 105], [1.0, 100, 205]]}
        self.assertTrue(ET.moving(L, "window", 0.5)); self.assertFalse(ET.moving(L, "window", 1.5))
        self.assertEqual(ET.scan({"layout": L}, frames=[(0.5, page(1080, 900, [(150, 163)]))]), [])


class TestWiring(unittest.TestCase):
    def test_qa_check_registered_and_spec_policy(self):
        self.assertIn("edge_text", QR.ids())
        S = tjr("render.engine=repo"); self.assertEqual(S["qa"]["checks"]["edge_text"], "required")
        self.assertTrue(S["render"]["edge_text"]["enabled"])
        from bulk import qa_output as Q
        with open(Q.__file__, encoding="utf-8") as f: src = f.read()
        self.assertIn('c("edge_text", "REVIEW" if cut else "PASS"', src)

    def test_edl_carries_the_switch_only_on_the_repo_path(self):
        e = E.build(plan(captions=False, graphics=[]), "x_c1.mp4", None, tjr("render.engine=repo"), renderer="repo")
        self.assertTrue(e["render"]["edge_text"]["enabled"])
        e2 = E.build(plan(captions=False, graphics=[]), "x_c1.mp4", None, tjr(), renderer="engine")
        self.assertNotIn("edge_text", e2["render"])
        self.assertFalse(next(i for i in e2["intent"] if i["op"] == "edge_text")["on"])


@unittest.skipIf(np is None or not FF, "numpy / ffmpeg missing")
class TestRender(unittest.TestCase):
    """A cam crop ending 8 rows into a striped 'caption' (quiet dark band above it): the repo render trims the cam past it
    and QA edge_text passes; with render.edge_text off the same clip is REVIEW."""

    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp(prefix="ucl_edge_"); cls.src = os.path.join(cls.d, "s.mp4")
        fc = ("color=c=white:s=1920x1080:r=30:d=3[pg];testsrc2=s=450x350:r=30:d=3[cam];[pg][cam]overlay=0:730[a];"
              "color=c=black:s=450x30:r=30:d=3[bk];[a][bk]overlay=0:1046[b];"
              "color=c=white:s=400x21:r=30:d=3,drawgrid=w=6:h=100:t=2:c=black[cap];[b][cap]overlay=20:1052[v]")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-filter_complex", fc, "-f", "lavfi", "-i", "sine=frequency=300:duration=3:sample_rate=48000",
                        "-map", "[v]", "-map", "0:a", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", cls.src], check=True)

    @classmethod
    def tearDownClass(cls): shutil.rmtree(cls.d, ignore_errors=True)

    def _edl(self, ov):
        e = E.build(plan(captions=False, graphics=[]), "x_c1.mp4", None, tjr("render.engine=repo" + ov), renderer="repo")
        e["source"]["path"] = self.src; e["source"]["w"], e["source"]["h"] = 1920, 1080; e["duration"] = 2.5; e["canvas"]["fps"] = 30
        e["video"]["spans"] = [{"in": 0.2, "out": 2.7, "at": 0.0}]; e["audio"]["spans"] = [{"in": 0.2, "out": 2.7, "at": 0.0}]
        e["layout"]["segments"] = None; e["layout"]["keys"] = None
        e["layout"]["window"] = dict(e["layout"]["window"], x=700, y=0, w=1080, h=1080, s=1.0, pad=False)
        e["layout"]["cam"] = {"w": 450, "h": 330, "keys": [[0.0, 0, 730]]}
        e["render"].pop("static_motion", None)
        return e

    def test_cam_trimmed_and_qa_passes(self):
        from bulk.render import render as RR
        from bulk import qa_output as Q
        e = self._edl(""); out = os.path.join(self.d, "on.mp4"); rep = RR(e, out)
        tr = e["layout"]["cam"].get("edge_trim") or {}
        self.assertTrue(tr.get("applied"), rep.get("edge_text")); self.assertGreaterEqual(tr["bottom"], 8)   # the rows in view (8 before the encode) + 2
        self.assertEqual(rep["edge_text"]["cam"]["left_after"], 0)
        self.assertAlmostEqual(e["layout"]["cam"]["w"] / e["layout"]["cam"]["h"], 450 / 330, delta=0.01)
        q = Q.edge_text(out, e); self.assertEqual(q["status"], "PASS", q)

    def test_switched_off_the_cut_is_review(self):
        from bulk.render import render as RR
        from bulk import qa_output as Q
        e = self._edl(",render.edge_text.enabled=false"); out = os.path.join(self.d, "off.mp4"); rep = RR(e, out)
        self.assertNotIn("edge_text", rep); self.assertNotIn("edge_trim", e["layout"]["cam"])
        q = Q.edge_text(out, e); self.assertEqual(q["status"], "REVIEW", q)
        self.assertTrue(all(c["panel"] == "cam" and c["edge"] == "bottom" for c in q["evidence"]["cut"]))


if __name__ == "__main__":
    unittest.main()
