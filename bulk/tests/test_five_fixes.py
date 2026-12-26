"""Fixes after run 51925749778 (2026-12-26): c1 face_crop top band in the crop columns (bulk/render/border.py), c2 whole-frame
freeze not lifted by the drift (avoid whole-frame spans, calibrated step, render rounds, stilltrim), c2 / c3 banner cut at the
window sides (edgetext.side_cuts, winframe), c3 / c4 content off-centre and c5 watchlist cut (bulk/winframe.py), chart
crosshair read as a divider (pagecols.crosshair_lines), c4 tweet avatars as title blockers (placement.tag_picture_faces).
numpy parts skip without numpy; renders skip without ffmpeg."""
import copy, os, shutil, subprocess, tempfile, unittest
from bulk import stilltrim as ST, placement as PL, edl as E
from bulk.render import fx as FX
from bulk.tests.test_edl import plan
from bulk.tests.test_text_system import tjr

try:
    import numpy as np
except Exception: np = None
try:
    import cv2
except Exception: cv2 = None
FF = shutil.which("ffmpeg")


def chart_panel(H=600, W=800, cross_x=(400,), divider=None):
    """White panel: candles across the whole width, horizontal price lines through it, thin vertical lines at cross_x."""
    p = np.full((H, W), 254.0, np.float32)
    for y in (100, 250, 400): p[y:y + 2, 20:W - 20] = 150
    for x in range(30, W - 30, 12): p[200 + (x * 7) % 200:260 + (x * 7) % 200, x:x + 4] = 30
    for x in cross_x: p[:, x:x + 2] = 170
    if divider is not None: p[:, divider:divider + 2] = 200
    return p


@unittest.skipIf(np is None, "numpy missing")
class TestCrosshair(unittest.TestCase):
    def test_crosshair_is_chart_content_not_a_divider(self):
        from bulk import pagecols as PC
        p = chart_panel()
        m = PC.centre_frame(p)
        self.assertEqual(m["lines"], []); self.assertEqual(m["foreign"], [])
        self.assertTrue(m.get("crosshair")); self.assertLessEqual(m["content"][0], 40); self.assertGreaterEqual(m["content"][1], 760)

    def test_page_divider_still_a_line(self):
        from bulk import pagecols as PC
        p = np.full((600, 900), 254.0, np.float32)
        for y in range(40, 560, 30): p[y:y + 10, 60:600:3] = 20            # text column
        p[:, 700:702] = 200                                                 # column divider: nothing crosses it
        for y in range(40, 560, 30): p[y:y + 10, 740:880:3] = 20           # sidebar
        m = PC.centre_frame(p)
        self.assertIn([700, 702], m["lines"]); self.assertTrue(m["foreign"]); self.assertNotIn("crosshair", m)

    def test_qa_uses_the_same_rule(self):
        from bulk import qa_output as Q, pagecols as PC
        self.assertIs(Q.centre_frame, PC.centre_frame); self.assertIs(Q.is_chart, PC.is_chart)


def banner_frame(H=900, W=1600, x0=300, x1=1300, y0=100, hh=50):
    g = np.full((H, W), 254.0, np.float32)
    for x in range(x0, x1, 9): g[y0:y0 + hh, x:x + 4] = 30                # big glyph strokes
    return g


@unittest.skipIf(np is None, "numpy missing")
class TestSideCuts(unittest.TestCase):
    def test_banner_cut_at_both_sides(self):
        from bulk import edgetext as ET
        r = ET.side_cuts(banner_frame(), (500, 40, 600, 600), scale=1.8)
        self.assertEqual(sorted(c["edge"] for c in r), ["left", "right"])
        self.assertLessEqual(abs(r[0]["extent"][0] - 300), 2); self.assertLessEqual(abs(r[0]["extent"][1] - 1300), 4)

    def test_inside_small_or_off_frame(self):
        from bulk import edgetext as ET
        self.assertEqual(ET.side_cuts(banner_frame(x0=600, x1=1000), (500, 40, 600, 600), 1.8), [])        # wholly inside
        self.assertEqual(ET.side_cuts(banner_frame(hh=10), (500, 40, 600, 600), 1.8), [])                    # 18 px on screen: UI text
        r = ET.side_cuts(banner_frame(x0=0), (500, 40, 600, 600), 1.8)
        self.assertIsNone(next(c for c in r if c["edge"] == "left")["extent"][0])                           # runs off the frame

    def test_top_move_never_brings_in_a_line_the_sides_cut(self):
        """Sim 2026-12-26 (repo path, after window_frame): a wide overlay line cut by the window TOP was moved wholly into
        view ('include') and then sat cut at the window's right side (QA edge_text REVIEW). The move must take it out."""
        from bulk import edgetext as ET
        L = {"id": "facecam_screen", "seam": 806, "window": {"x": 500, "y": 120, "w": 600, "h": 600, "dw": 1080}, "keys": None}
        F = [(round((k + 0.5) / 4, 3), banner_frame()) for k in range(8)]
        found = ET.scan({"layout": L}, frames=F, sides=False)
        self.assertTrue(found and all(f["edge"] == "top" for f in found))
        reps = ET.window_shift(L, found, F, 4.0, 2.0, 900)
        mv = next(r for r in reps if r["applied"])
        self.assertEqual(mv["how"], "exclude"); self.assertGreater(mv["dy"], 0)
        self.assertTrue(any("include" in x for x in mv.get("rejected") or []), mv)
        self.assertEqual(ET.scan({"layout": L}, frames=F), [])                       # neither top nor sides cut now

    def test_qa_scan_reports_side_cuts_on_fit_windows_too(self):
        from bulk import edgetext as ET
        L = {"id": "facecam_screen", "seam": 840, "cam": {}, "segments": [{"t0": 0.0, "t1": 2.0, "w": 600, "h": 600, "keys": [[0.0, 500, 40]],
                                                                          "fit": {"s": 1.8, "ox": 0, "oy": 0, "fill": "page"}}]}
        f = ET.scan({"layout": L}, frames=[(0.5, banner_frame())])
        self.assertEqual(sorted(x["edge"] for x in f), ["left", "right"])


def page_frames(n=6, H=1080, W=1920, content=(760, 1360), sidebar=None, banner=None):
    out = []
    for k in range(n):
        g = np.full((H, W), 254.0, np.float32)
        for y in range(60, 1000, 40): g[y:y + 14, content[0]:content[1]:4] = 25
        if sidebar:
            g[:, sidebar[0]:sidebar[0] + 2] = 200
            for y in range(30, 1050, 30): g[y:y + 12, sidebar[0] + 12:sidebar[1]:3] = 30
        if banner:
            for x in range(banner[0], banner[1], 9): g[100:150, x:x + 4] = 40
        out.append((round((k + 0.5) / 4, 3), g))
    return out


def fc_edl(window=None, segments=None):
    return {"canvas": {"w": 1080, "h": 1920, "fps": 30}, "duration": 2.0, "source": {"path": "/nonexistent.mp4", "w": 1920, "h": 1080},
            "video": {"spans": [{"in": 0.0, "out": 2.0, "at": 0.0}]},
            "layout": {"id": "facecam_screen", "seam": 840, "cam": {"w": 448, "h": 348, "keys": [[0.0, 84, 730]]}, "window": window or {},
                       "keys": None, "segments": segments}}


@unittest.skipIf(np is None, "numpy missing")
class TestWindowFrame(unittest.TestCase):
    def wf(self, e, F):
        from bulk import winframe as WF
        return WF.apply(e, {}, F, 1920, 1080)

    def test_off_centre_content_centred(self):
        e = fc_edl(window={"x": 640, "y": 0, "w": 728, "h": 728, "s": 1.4835, "pad": False})
        F = page_frames()
        rep = self.wf(e, F); seg = rep["segments"][0]
        self.assertTrue(seg["applied"], seg); self.assertEqual(seg["issues_after"], 0)
        sg = e["layout"]["segments"][0]; x = sg["keys"][0][1]
        self.assertAlmostEqual((760 - x), (x + 728 - 1360), delta=6)                                  # equal margins
        self.assertTrue(e["layout"]["window_frame_from_window"])

    def test_centred_content_left_alone(self):
        e = fc_edl(window={"x": 696, "y": 0, "w": 728, "h": 728, "s": 1.4835, "pad": False})
        rep = self.wf(e, page_frames())
        self.assertFalse(rep["changed"]); self.assertIsNone(e["layout"]["segments"])

    def test_sidebar_cut_at_the_edge_excluded_from_a_fit(self):
        sg = {"t0": 0.0, "t1": 2.0, "w": 1174, "h": 1066, "s": 0.92, "kind": "Column", "keys": [[0.0, 626, 5]],
              "fit": {"s": 0.92, "ox": 0, "oy": 49, "fill": "page", "color": [254, 254, 254]}, "side_fill": None}
        e = fc_edl(segments=[sg])
        rep = self.wf(e, page_frames(content=(640, 1590), sidebar=(1610, 1920)))
        r = rep["segments"][0]; self.assertTrue(r["applied"], r)
        new = e["layout"]["segments"][0]; x = new["keys"][0][1]
        self.assertLessEqual(x + new["w"], 1610); self.assertGreaterEqual(new["fit"]["s"], 0.92)

    def test_banner_wider_than_the_crop_taken_whole(self):
        e = fc_edl(window={"x": 640, "y": 0, "w": 728, "h": 728, "s": 1.4835, "pad": False})
        rep = self.wf(e, page_frames(banner=(620, 1500)))
        r = rep["segments"][0]; self.assertTrue(r["applied"], r)
        sg = e["layout"]["segments"][0]; x = sg["keys"][0][1]
        self.assertLessEqual(x, 620); self.assertGreaterEqual(x + sg["w"], 1500)
        self.assertGreaterEqual(1080.0 / sg["w"] if not sg.get("fit") else sg["fit"]["s"], 0.8)

    def test_too_wide_left_as_is(self):
        e = fc_edl(window={"x": 640, "y": 0, "w": 728, "h": 728, "s": 1.4835, "pad": False})
        rep = self.wf(e, page_frames(content=(100, 1880)))
        self.assertFalse(rep["changed"])


@unittest.skipIf(np is None, "numpy missing")
class TestCropBorder(unittest.TestCase):
    def test_band_only_in_the_crop_columns(self):
        from bulk.render import border as BO
        from bulk import render_bridge as RB
        rng = np.random.RandomState(3)
        gs = []
        for _ in range(5):
            g = rng.randint(0, 255, (1080, 1920)).astype(np.float32); g[0:4, 600:1400] = 252; gs.append(g)
        self.assertNotIn("top", RB.frame_border(gs))                       # whole rows are not flat: the old measure misses it
        L = {"id": "face_crop", "src_w": 1920, "src_h": 1080, "faces_cx": 960, "border": None}
        self.assertEqual(BO.measure(gs, L, 1080, 1920), {"top": 4})
        e = {"layout": L, "canvas": {"w": 1080, "h": 1920}, "duration": 2.0}
        rep = BO.apply(e, lambda ts: [(t, gs[i % 5]) for i, t in enumerate(ts)])
        self.assertTrue(rep["applied"]); self.assertEqual(L["border"], {"top": 4}); self.assertEqual(rep["left"], {})

    def test_flat_scene_is_no_band(self):
        from bulk.render import border as BO
        g = np.full((1080, 1920), 20.0, np.float32)
        L = {"id": "face_crop", "src_w": 1920, "src_h": 1080, "faces_cx": 960, "border": None}
        self.assertEqual(BO.measure([g], L, 1080, 1920), {})


@unittest.skipIf(np is None, "numpy missing")
class TestWholeFrameStill(unittest.TestCase):
    def test_whole_frame_span_drifts_every_panel(self):
        from bulk.render import avoid as AV
        n = 150; rs = np.random.RandomState(2)
        G = np.full((n, 240, 135), 250.0, np.float32); G[:, 120:200:10, 20:110] = 60          # sparse still page (window)
        cam = rs.rand(240, 135).astype(np.float32) * 120
        G[:, :105] = cam[:105]
        for i in range(0, n, 25): G[i:, :105] += 0.5                                        # the cam twitches every 25 frames
        edl = {"canvas": {"w": 1080, "h": 1920, "fps": 30}, "duration": 5.0, "layout": {"id": "facecam_screen", "seam": 840}, "freezes": []}
        cfg = {"diff_max": 0.25, "min_static_s": 1.0}
        sp = AV.static_spans(edl, {"grid": G, "fps": 30.0}, dict(cfg, whole_frame=False))
        self.assertEqual({s["panel"] for s in sp}, {"window"})                               # per panel: the cam span is broken up
        sp = AV.static_spans(edl, {"grid": G, "fps": 30.0}, cfg)
        self.assertEqual({s["panel"] for s in sp}, {"cam", "window"})
        self.assertTrue(any("whole frame" in s["why"] for s in sp))

    def test_calibrated_step_on_a_sparse_page(self):
        from bulk.render import avoid as AV
        G = np.full((60, 240, 135), 252.0, np.float32); G[:, 150:230:20, 10:125] = 200          # faint thin lines
        step, exp = AV.calibrate_step(G, 30.0, 0.0, 2.0, [[0, 840, 1080, 1080]], 1920, 0.25)
        self.assertTrue(step is None or step > 1, (step, exp))
        G2 = np.random.RandomState(1).rand(60, 240, 135).astype(np.float32) * 200                 # a textured picture: 1 px is enough
        self.assertEqual(AV.calibrate_step(G2, 30.0, 0.0, 2.0, [[0, 0, 1080, 840]], 1920, 0.25)[0], 1)

    def test_step_filter(self):
        op = {"t0": 1.0, "t1": 4.0, "region": [0, 840, 1080, 1080], "zoom": 1.03, "speed_px_s": 16}
        a, _ = FX.static_motion("st", dict(op), 1080, 1920, 60, 0); b, _ = FX.static_motion("st", dict(op, step_px=1), 1080, 1920, 60, 0)
        self.assertEqual(a, b); self.assertNotIn("floor", ";".join(a))                     # step 1 = the drift as before
        c, _ = FX.static_motion("st", dict(op, step_px=8), 1080, 1920, 60, 0)
        self.assertIn("8*floor(", ";".join(c)); self.assertIn("20.000*t", ";".join(c))       # speed raised to a step per 0.4 s


class TestStillTrim(unittest.TestCase):
    def test_pick_cut_at_pauses(self):
        wo = [(0.2, 0.6), (0.7, 1.9), (2.6, 3.4), (3.5, 4.0), (5.2, 6.0), (6.1, 7.0)]
        c = ST.pick_cut(wo, {"t0": 2.0, "t1": 5.5}, 8.0, 4.0)
        self.assertIsNotNone(c)
        self.assertTrue(1.9 + ST.PAD_S - 1e-6 <= c["a"] <= 2.6 - ST.PAD_S + 1e-6); self.assertTrue(4.0 <= c["b"] <= 5.2)
        self.assertLess(c["left_before_s"], 1.0); self.assertLess(c["left_after_s"], 1.0)
        self.assertIsNone(ST.pick_cut(wo, {"t0": 2.0, "t1": 5.5}, 8.0, 1.0))                  # longer than max_trim_s
        self.assertIsNone(ST.pick_cut([(0.0, 8.0)], {"t0": 2.0, "t1": 5.5}, 8.0, 4.0))        # speech throughout: no clean pause

    def test_cut_plan(self):
        P = plan(captions=True)
        D0 = P["duration"]; n_in = sum(1 for w in P["captions"]["words"] if w["s"] >= 2.0 and w["e"] <= 3.0); n0 = len(P["captions"]["words"])
        d = ST.cut_plan(P, 2.0, 3.0)
        self.assertEqual(d, 1.0); self.assertEqual(P["duration"], round(D0 - 1.0, 3))
        cl = P["video"][0]["clips"]
        self.assertEqual(cl[0], {"in": 10.0, "out": 12.0, "at": 0.0}); self.assertEqual(cl[1], {"in": 13.0, "out": 14.0, "at": 2.0})
        self.assertEqual(cl[2]["at"], 3.0)
        self.assertEqual(sum(c["out"] - c["in"] for c in cl), P["duration"])
        self.assertEqual([b["at"] for b in P["director"]["beats"]], [0.0, 2.0, 3.0])
        self.assertTrue(all(g["t1"] <= P["duration"] for g in P["graphics"]))
        self.assertEqual(len(P["captions"]["words"]), n0 - n_in); self.assertGreater(n_in, 0)
        e = E.build(P, "x_c1.mp4", renderer="repo"); self.assertEqual(E.validate(e), [])


@unittest.skipIf(np is None or cv2 is None, "numpy / cv2 missing")
class TestPictureFaces(unittest.TestCase):
    def test_avatar_tagged_and_ignored_live_face_kept(self):
        rs = np.random.RandomState(5)
        av = (rs.rand(60, 60) * 255).astype(np.uint8)
        g1 = np.full((1080, 1920), 250, np.uint8); g2 = g1.copy()
        g1[100:160, 700:760] = av; g2[300:360, 700:760] = av                             # the same picture, scrolled
        live1 = (rs.rand(80, 80) * 255).astype(np.uint8); live2 = (rs.rand(80, 80) * 255).astype(np.uint8)
        g1[500:580, 900:980] = live1; g2[500:580, 900:980] = live2
        faces = [{"t": 1.0, "box": [700, 100, 760, 160]}, {"t": 1.0, "box": [900, 500, 980, 580]}, {"t": 2.0, "box": [700, 300, 760, 360]}]
        n = PL.tag_picture_faces(faces, {1.0: g1, 2.0: g2}, [])
        self.assertEqual(n, 2); self.assertEqual([f.get("picture") for f in faces], ["still", None, "still"])
        rec = {"used": "router", "window": [1080, 1080], "shots": [{"path": [{"t": 0.0, "x": 616, "y": 0}]}], "cam_crop": [448, 348],
               "cam_pos": [[0.0, 9.0, 84, 730]], "faces": faces + [{"t": 1.0, "box": [200, 800, 300, 900]}]}
        kinds = [b["kind"] for b in PL.geometry(rec, 840)["blockers"]]
        self.assertEqual(kinds.count("face_window"), 1); self.assertEqual(kinds.count("face_cam"), 1)

    def test_title_takes_the_clear_band_once_the_avatar_is_a_picture(self):
        """c4 end to end: tweet text everywhere in the window except one band, and the avatar sits in that band. Untagged,
        the avatar (face_window) blocks the only clear band -> the title lands over page text (QA text_placement REVIEW).
        Tagged as a picture -> the title takes the clear band, covering neither text nor a face."""
        from bulk.render import avoid as AV
        rs = np.random.RandomState(3); av = (rs.rand(70, 70) * 255).astype(np.uint8)
        g1 = np.full((1080, 1920), 250, np.uint8); g1[300:370, 700:770] = av; g2 = g1.copy()
        faces = [{"t": 1.0, "box": [700, 300, 770, 370]}, {"t": 2.0, "box": [700, 300, 770, 370]}, {"t": 1.0, "box": [250, 800, 350, 900]}]
        rec = {"used": "router", "window": [1080, 1080], "shots": [{"path": [{"t": 0.0, "x": 616, "y": 0}]}], "cam_crop": [448, 348],
               "cam_pos": [[0.0, 9.0, 84, 730]]}
        # (top margin at the seam: the title is placed in the window, as when the cam panel has no room for it)
        # output canvas busy picture (1/4 scale): page text rows in the window except output rows ~1100-1250 (the avatar's band)
        o = np.full((480, 270), 250, np.float32)
        for y in range(212, 470, 10):
            if not 272 <= y <= 315: o[y:y + 4, 10:260] = 20
        cfg = {"busy_max": 0.02, "step_px": 8, "avoid_faces": True, "avoid_focus": True, "avoid_page_text": True}
        req = {"kind": "title", "cx": 540, "cy": 1500, "w": 900, "h": 120, "t0": 0, "t1": 5, "auto_avoid": True, "shrink": False}
        def run(tag):
            fs = copy.deepcopy(faces)
            if tag: PL.tag_picture_faces(fs, {1.0: g1, 2.0: g2}, [])
            bl = [b for b in PL.geometry(dict(rec, faces=fs), 840)["blockers"] if b["kind"] in ("face_cam", "face_cam_assumed", "face_window", "focus")]
            return AV.place_all([req], {"busy_frames": [(0.0, o)]}, bl, cfg, 1080, 1920, {"top": 850, "bottom": 300}, [[0, 840, 1080, 1920]])[0], bl
        r0, b0 = run(False); r1, b1 = run(True)
        self.assertIn("face_window", [b["kind"] for b in b0]); self.assertNotIn("face_window", [b["kind"] for b in b1])
        self.assertEqual(r0["mode"], "least_covered"); self.assertTrue(r0["over"])                       # the old placement: over something
        self.assertIn(r1["mode"], ("moved", "kept")); self.assertEqual(r1["over"], [])
        self.assertTrue(1060 <= r1["band"][0] and r1["band"][1] <= 1288, r1)          # the clear rows (output 1064-1287)

    def test_media_box_face(self):
        faces = [{"t": 1.0, "box": [700, 100, 760, 160]}]
        PL.tag_picture_faces(faces, {}, [{"t": 1.0, "label": "Image", "box": [650, 50, 900, 300]}])
        self.assertEqual(faces[0]["picture"], "media_image")


@unittest.skipIf(not FF or np is None, "ffmpeg / numpy missing")
class TestRenderPasses(unittest.TestCase):
    def test_still_sparse_page_and_still_cam_cleared_on_the_whole_frame(self):
        """c2 shape: a sparse page AND an almost still cam: the drawn clip has no whole-frame still run >= 1 s (the engine
        freeze rule's grid, every frame), with the drift numbers in the report."""
        from bulk.render import render as RR
        d = tempfile.mkdtemp(prefix="ucl_c2_"); src = os.path.join(d, "s.mp4")
        fc = ("color=c=0xFEFEFE:s=1920x1080:r=30:d=4,drawbox=x=700:y=300:w=900:h=2:color=0xB4B4B4:t=fill,"
              "drawbox=x=700:y=700:w=900:h=2:color=0xB4B4B4:t=fill[pg];"
              "testsrc2=s=450x350:r=1:d=4,fps=30[cam];[pg][cam]overlay=84:730[v]")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-filter_complex", fc, "-f", "lavfi", "-i", "sine=frequency=300:duration=4:sample_rate=48000",
                        "-map", "[v]", "-map", "0:a", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", src], check=True)
        S = tjr("render.engine=repo"); e = E.build(plan(captions=False, graphics=[]), "x_c1.mp4", None, S, renderer="repo")
        e["source"]["path"] = src; e["duration"] = 3.0; e["canvas"]["fps"] = 30
        e["video"]["spans"] = [{"in": 0.5, "out": 3.5, "at": 0.0}]; e["audio"]["spans"] = [{"in": 0.5, "out": 3.5, "at": 0.0}]
        e["layout"]["segments"] = None; e["layout"]["keys"] = None; e["layout"]["window"] = dict(e["layout"]["window"], x=616, y=0, w=1080, h=1080, s=1.0, pad=False)
        e["layout"]["cam"] = {"w": 448, "h": 348, "keys": [[0.0, 84, 730]]}
        out = os.path.join(d, "o.mp4"); rep = RR(e, out)
        self.assertTrue(rep.get("static_motion_whole") is not None, rep.get("picture"))
        self.assertEqual([r for r in rep["static_motion_whole"]["runs"] if r["s"] >= 1.0], [], rep["static_motion_whole"])
        sm = [o for o in e["effects"] if o["op"] == "static_motion"]
        self.assertEqual({o["panel"] for o in sm}, {"cam", "window"})
        from bulk import qa_output as Q
        nums = Q.renderer_numbers(e)["static_motion"]
        self.assertTrue(nums["spans"] and all("step_px" in s for s in nums["spans"])); self.assertEqual(nums["uncleared"], [])
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
