"""Text layer (2026-12-25, docs/TEXT.md): settings per campaign / type / format / clip, owner text, named and custom
positions, caption modes, extra text items, output formats in the EDL, auto-avoid placement and still-span detection.
Stdlib parts always run; numpy parts skip without numpy; renders skip without ffmpeg."""
import re, copy, json, os, shutil, tempfile, unittest
from bulk import spec as SP, spec_apply as SA, textspec as TS, edl as E, caption_styles as CS
from bulk.render import layouts as LY, fx as FX, text as TX
from bulk.tests.test_edl import plan

try:
    import numpy as np
except Exception: np = None
FF = shutil.which("ffmpeg")


def tjr(ov=""):
    return SP.resolve("tjr", "facecam_screen", ov)


def headline_plan(seam=806, D=20.0):
    P = plan(captions=True, graphics=[{"id": "headline", "t0": 0, "t1": 3.8, "params": {"lines": ["TJR bought 12 million shares at 4 dollars"]}}])
    P["duration"] = D
    return P


class TestTextSpec(unittest.TestCase):
    def test_defaults_neutral_and_tjr(self):
        D = SP.resolve("_default", None)
        self.assertEqual(D["text"]["items"], []); self.assertEqual(D["text"]["clips"], {})
        self.assertFalse(D["title"]["auto_avoid"]); self.assertFalse(D["captions"]["auto_avoid"])
        self.assertEqual(D["title"]["position"], "auto"); self.assertEqual(D["captions"]["mode"], "style")
        self.assertFalse(D["render"]["static_motion"]["enabled"]); self.assertEqual(D["framing"]["zoom"]["min_fit"], 1.0)
        self.assertFalse(D["cuts"]["ending"]["snap"]["enabled"])
        S = tjr()
        self.assertFalse(S["captions"]["enabled"]); self.assertTrue(S["title"]["enabled"])
        self.assertEqual(S["title"]["position"], "auto"); self.assertTrue(S["title"]["auto_avoid"])
        self.assertTrue(S["render"]["static_motion"]["enabled"]); self.assertTrue(S["cuts"]["ending"]["snap"]["enabled"])
        self.assertEqual(S["render"]["engine"], "engine")                   # default path: the engine renders

    def test_positions_per_format(self):
        S = tjr()
        self.assertIsNone(TS.resolve_xy(S, "9:16", S["title"], 1080, 1920))              # auto on 9:16: the placement rule
        xy = TS.resolve_xy(S, "16:9", S["title"], 1920, 1080, default="top")
        self.assertEqual((xy["name"], xy["y"]), ("top", round(1080 * 0.11)))
        S = tjr("title.position=custom,title.x_pct=25,title.y_pct=40")
        xy = TS.resolve_xy(S, "9:16", S["title"], 1080, 1920)
        self.assertEqual((xy["x"], xy["y"]), (270, 768))
        S = tjr("captions.position_by_format.16:9=top")
        self.assertEqual(TS.position(S["captions"], "16:9"), "top"); self.assertEqual(TS.position(S["captions"], "1:1"), "bottom")

    def test_clip_blocks_merge_and_unquote(self):
        S = tjr('text.clips.c3.title.text="Hi, there",text.clips.*.title.position=top')
        b3 = TS.clip_block(S, "tjr_c3.mp4", file_data={}); b4 = TS.clip_block(S, "tjr_c4.mp4", file_data={})
        self.assertEqual(b3["title"], {"position": "top", "text": "Hi, there"}); self.assertEqual(b4["title"], {"position": "top"})
        T = TS.element(S, "title", "tjr_c3.mp4", b3)
        self.assertEqual((T["text_source"], T["text"], T["position"]), ("fixed", "Hi, there", "top"))
        fd = {"clips": {"3": {"title": {"text": "file text"}}, "c3": {"title": {"style": "white_box"}}}, "items": [{"text": "@tjr"}]}
        b = TS.clip_block(tjr(), "tjr_c3.mp4", file_data=fd)
        self.assertEqual(b["title"], {"text": "file text", "style": "white_box"}); self.assertEqual(len(b["items"]), 1)

    def test_validation_errors(self):
        for ov, want in (("title.position=sideways", "title.position"), ("text.clips.x3.title.text=a", "clip key"),
                         ('{"text": {"items": [{"text": "a", "style": "nope"}]}}', "not a title style"),
                         ('{"text": {"items": [{"txt": "a"}]}}', "unknown key"), ("title.text_source=fixed", "needs title.text"),
                         ('{"text": {"clips": {"c1": {"title": {"colour_x": 1}}}}}', "unknown key")):
            with self.assertRaises(SP.SpecError, msg=ov) as cm: tjr(ov)
            self.assertIn(want, str(cm.exception), ov)

    def test_items_clamped(self):
        S = tjr('{"text": {"items": [{"text": "A", "t0": 2, "t1": 99}, {"text": "B"}]}}')
        it = TS.items(S, "x_c1.mp4", 10.0, TS.clip_block(S, "x_c1.mp4", file_data={}))
        self.assertEqual([(i["text"], i["t0"], i["t1"]) for i in it], [("A", 2.0, 10.0), ("B", 0.0, 10.0)])

    def test_caption_modes(self):
        self.assertEqual(TS.caption_mode({"mode": "phrase"}), {"highlight_mode": "none", "words_per_page": 7, "max_lines": 2})
        self.assertEqual(TS.caption_mode({"mode": "style", "max_words": 5}), {"words_per_page": 5})


class TestSpecApply(unittest.TestCase):
    def test_owner_title_fixed_not_gated_and_marked(self):
        S = tjr('title.text_source=fixed,title.text="you WON\'T believe this"')
        P, rep = SA.apply(headline_plan(), S, None, set(), clip="x_c1.mp4")
        tg = next(g for g in P["graphics"] if g["id"] == "title_box")
        self.assertEqual(tg["text"], "you WON'T believe this"); self.assertTrue(tg["owner_text"])
        self.assertIn("fixed", rep["title"]["action"])

    def test_per_clip_text_only_on_that_clip(self):
        S = tjr("text.clips.c2.title.text=Clip two words")
        P1, _ = SA.apply(headline_plan(), S, None, set(), clip="x_c1.mp4"); P2, _ = SA.apply(headline_plan(), S, None, set(), clip="x_c2.mp4")
        t1 = next(g for g in P1["graphics"] if g["id"] == "title_box"); t2 = next(g for g in P2["graphics"] if g["id"] == "title_box")
        self.assertNotEqual(t1["text"], "Clip two words"); self.assertEqual(t2["text"], "Clip two words")

    def test_fixed_title_without_planner_headline(self):
        S = tjr("title.text_source=fixed,title.text=Always here")
        P0 = plan(captions=False, graphics=[]); P0["duration"] = 8.0
        P, _ = SA.apply(P0, S, None, set(), clip="x_c1.mp4")
        self.assertEqual([g["text"] for g in P["graphics"] if g["id"] == "title_box"], ["Always here"])

    def test_named_position_and_report(self):
        S = tjr("title.position=top")
        P, rep = SA.apply(headline_plan(), S, None, set(), clip="x_c1.mp4")
        tg = next(g for g in P["graphics"] if g["id"] == "title_box")
        self.assertGreaterEqual(tg["yc"], 130); self.assertLess(tg["yc"], 400)
        self.assertEqual(rep["placement"]["title"]["mode"], "preset:top")

    def test_engine_path_plans_have_no_place_record(self):
        P, _ = SA.apply(headline_plan(), tjr(), None, set(), clip="x_c1.mp4")
        self.assertFalse(any("place" in g for g in P["graphics"]))                   # engine path: same plan as before
        P, _ = SA.apply(headline_plan(), tjr("render.engine=repo"), None, set(), clip="x_c1.mp4")
        tg = next(g for g in P["graphics"] if g["id"] == "title_box")
        self.assertTrue(tg["place"]["auto_avoid"]); self.assertEqual(tg["place"]["position"], "auto")

    def test_items_and_caption_mode(self):
        S = tjr('{"captions": {"enabled": true, "style": "boxed", "mode": "phrase"}, "text": {"items": [{"text": "Part 2", "position": "top", "t0": 0, "t1": 2}]}}')
        P, rep = SA.apply(headline_plan(), S, None, set(), clip="x_c1.mp4")
        it = [g for g in P["graphics"] if g["id"] == "text_item"]
        self.assertEqual(len(it), 1); self.assertEqual((it[0]["text"], it[0]["t1"]), ("Part 2", 2.0)); self.assertTrue(it[0]["owner_text"])
        self.assertEqual(P["captions"]["ucl"]["highlight_mode"], "none"); self.assertEqual(P["captions"]["ucl"]["max_lines"], 2)
        S = tjr("overlays.enabled=false," + "text.clips.*.title.text=x")
        P, _ = SA.apply(headline_plan(), S, None, set(), clip="x_c1.mp4")
        self.assertFalse([g for g in P["graphics"] if g["id"] in ("title_box", "text_item")])


class TestDrawing(unittest.TestCase):
    def test_two_line_caption_pages_and_x(self):
        CS.configure()
        M = TX.TextMetrics(None); CS._G_OVERRIDE.append(M)
        try:
            ws = [{"w": w, "s": i * 0.3, "e": i * 0.3 + 0.25} for i, w in enumerate("one two three four five six seven".split())]
            cap = {"words": ws, "ucl_style": "podcast_sub", "y": 1200, "ucl": {"max_lines": 2, "words_per_page": 7, "highlight_mode": "none"}, "xc": 300}
            lines, _ = CS.draw(cap, 3.0)
            self.assertTrue(any("\\N" in l for l in lines)); self.assertTrue(any(re.search(r"\\pos\(300,1[12]\d\d\)", l) for l in lines))   # x = xc; y = 1200 + font ink shift (depends on installed fonts)
            g = {"id": "text_item", "text": "Part 2", "t0": 0, "t1": 2, "yc": 300, "xc": 900, "style": "clean_card"}
            geo = CS.title_geometry(g, M, 1080)
            self.assertLessEqual(geo["box"][0] + geo["box"][2], 1080 - 10); self.assertTrue(CS.GRAPHICS["text_item"](g, M, 1080))
        finally: CS._G_OVERRIDE.pop()


class TestFormats(unittest.TestCase):
    def test_edl_canvas_and_layouts_per_format(self):
        for f, (W, H) in TS.FORMATS.items():
            S = tjr(f"render.engine=repo,output.aspect={f}")
            e = E.build(plan(), "x_c1.mp4", None, S, renderer="repo")
            self.assertEqual(E.validate(e), [], f); self.assertEqual(E.unsupported(e), [], f)
            self.assertEqual((e["canvas"]["w"], e["canvas"]["h"], e["canvas"]["format"]), (W, H, f))
            lid = e["layout"]["id"]
            self.assertEqual(lid, "full_source" if f == "16:9" else "facecam_screen", f)
            lines = LY.build(e["layout"], 30, "vc", "st", W, H)
            self.assertTrue(lines[-1].endswith("[st]"))
            if lid == "facecam_screen" and f != "9:16":
                L = e["layout"]; self.assertLessEqual(L["seam"], int(0.42 * H) + 2)
                self.assertAlmostEqual(L["cam"]["w"] / L["cam"]["h"], W / L["seam"], delta=0.05)
        e9 = E.build(plan(), "x_c1.mp4", None, tjr("render.engine=repo"), renderer="repo")
        e0 = E.build(plan(), "x_c1.mp4", None, None, renderer="repo")
        self.assertEqual(e9["layout"], e0["layout"])                                          # 9:16: geometry unchanged

    def test_9x16_filters_unchanged_by_canvas_parameter(self):
        e = E.build(plan(), "x.mp4", renderer="repo")
        self.assertEqual(LY.build(e["layout"], 30), LY.build(e["layout"], 30, "vc", "st", 1080, 1920))

    def test_adapt_crop_modes(self):
        w, h, k = LY.adapt_crop(446, 332, [(0.0, 84, 738)], 1920, 1080, 1080, 452, keep="inside")
        self.assertLessEqual(w, 446); self.assertLessEqual(h, 332); self.assertAlmostEqual(w / h, 1080 / 452, delta=0.03)
        w, h, k = LY.adapt_crop(672, 692, [(0.0, 534, 336)], 1920, 1080, 1080, 628, keep="w")
        self.assertEqual(w, 672); self.assertAlmostEqual(w / h, 1080 / 628, delta=0.02)
        w, h, k = LY.adapt_crop(606, 1080, [(0.0, 600, 0)], 1920, 1080, 1920, 1080)
        self.assertEqual((w, h), (1920, 1080)); self.assertEqual(k[0][1:], (0, 0))

    def test_face_crop_and_border(self):
        L = {"id": "face_crop", "src_w": 1920, "src_h": 1080, "faces_cx": 960, "border": {"top": 3}}
        f = LY.face_crop("vc", "st", L, 60)[0]
        self.assertIn("crop=604:1076:658:4", f)                       # 3 border rows -> 4 (even), height 1076, 9:16 width
        f0 = LY.face_crop("vc", "st", dict(L, border=None), 60)[0]
        self.assertIn("crop=608:1080:656:0", f0)                      # no border: the engine's geometry
        f = LY.face_crop("vc", "st", dict(L, faces_cx=[[0.0, 500], [4.0, 1500]]), 60)[0]
        self.assertIn("if(lt(t\\,4.000)", f)
        fs = ";".join(LY.full_source("vc", "st", {"src_w": 1920, "src_h": 1080, "border": {"top": 3}}, 30, 1080, 1080))
        self.assertIn("crop=1920:1076:0:4", fs); self.assertIn("scale=1080:604", fs); self.assertIn("boxblur", fs)          # whole frame over its blur
        self.assertEqual(LY.full_source("vc", "st", {"src_w": 1920, "src_h": 1080}, 30, 1920, 1080)[-1], "[sts]scale=1920:1080:flags=lanczos,setsar=1[st]")


class TestAvoid(unittest.TestCase):
    def setUp(self):
        if np is None: self.skipTest("numpy missing")

    def test_place_moves_off_text_rows_and_faces(self):
        from bulk.render import avoid as AV
        g = np.full((480, 270), 250, np.float32)
        for y in range(300, 420, 12): g[y:y + 4, 20:250] = 20              # text lines in the window (rows 1200-1680 output)
        maps = [(0.0, AV.busy_map(g))]
        cfg = {"busy_max": 0.02, "step_px": 8, "avoid_faces": True, "avoid_focus": True, "avoid_page_text": True}
        req = {"kind": "title", "cx": 540, "cy": 1400, "w": 800, "h": 150, "t0": 0, "t1": 5, "auto_avoid": True}
        face = [{"box": [300, 200, 780, 700], "kind": "face_cam"}]
        r = AV.place_all([req], {"busy_frames": [(0.0, g)]}, face, cfg, 1080, 1920, {"top": 130, "bottom": 420}, [[0, 806, 1080, 1920]])[0]
        self.assertEqual(r["mode"], "moved"); self.assertFalse(r["over"])
        self.assertTrue(r["band"][1] <= 1200 or r["band"][0] >= 1680); self.assertTrue(r["band"][0] >= 700 - 24 or r["band"][1] <= 200 + 24)
        busy, kinds, _ = AV.band_cost([140, 1325, 940, 1475], maps, face, cfg, screens=[[0, 806, 1080, 1920]])
        self.assertIn("page_text", kinds)
        busy, kinds, _ = AV.band_cost([140, 1325, 940, 1475], maps, face, cfg, screens=[])          # camera picture: no page text
        self.assertNotIn("page_text", kinds)

    def test_kept_when_clear(self):
        from bulk.render import avoid as AV
        g = np.full((480, 270), 250, np.float32)
        r = AV.place({"cx": 540, "cy": 900, "w": 800, "h": 150}, [(0.0, AV.busy_map(g))], [], {}, 1080, 1920, {"top": 130, "bottom": 420})
        self.assertEqual((r["mode"], r["cy"]), ("kept", 900))

    def test_static_spans_on_a_grid(self):
        from bulk.render import avoid as AV
        n = 120; G = np.random.RandomState(1).rand(n, 240, 135).astype(np.float32) * 40
        G[30:100, 105:] = G[30, 105:]                                      # window rows (seam 840 -> grid row 105) still 70 frames
        edl = {"canvas": {"w": 1080, "h": 1920, "fps": 30}, "duration": 4.0, "layout": {"id": "facecam_screen", "seam": 840}, "freezes": []}
        sp = AV.static_spans(edl, {"grid": G, "fps": 30.0}, {"diff_max": 0.25, "min_static_s": 1.0})
        self.assertEqual(len(sp), 1); self.assertEqual(sp[0]["panel"], "window"); self.assertEqual(sp[0]["region"], [0, 840, 1080, 1080])
        self.assertAlmostEqual(sp[0]["t0"], 1.0, delta=0.1); self.assertAlmostEqual(sp[0]["t1"], 3.33, delta=0.1)
        edl["freezes"] = [{"t0": 0.9, "t1": 3.5}]                           # a declared freeze stays a freeze
        self.assertEqual(AV.static_spans(edl, {"grid": G, "fps": 30.0}, {"diff_max": 0.25, "min_static_s": 1.0}), [])


class TestStaticMotionRender(unittest.TestCase):
    def setUp(self):
        if not FF or np is None: self.skipTest("ffmpeg / numpy missing")

    def test_still_window_moves_after_render(self):
        """A still page (window) + a moving cam: the repo renderer finds the still span and the drawn clip has no still run
        >= 1 s there (the engine freeze rule's grid and threshold)."""
        import subprocess
        from bulk.render import render as RR, avoid as AV
        d = tempfile.mkdtemp(prefix="ucl_smo_"); src = os.path.join(d, "s.mp4")
        fc = ("color=c=white:s=1920x1080:r=30:d=4,drawgrid=w=40:h=24:t=2:c=black@0.9[pg];"
              "testsrc2=s=450x350:r=30:d=4[cam];[pg][cam]overlay=0:730[v]")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-filter_complex", fc, "-f", "lavfi", "-i", "sine=frequency=300:duration=4:sample_rate=48000",
                        "-map", "[v]", "-map", "0:a", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", src], check=True)
        S = tjr("render.engine=repo"); e = E.build(plan(captions=False, graphics=[]), "x_c1.mp4", None, S, renderer="repo")
        e["source"]["path"] = src; e["duration"] = 3.5; e["canvas"]["fps"] = 30
        e["video"]["spans"] = [{"in": 0.2, "out": 3.7, "at": 0.0}]; e["audio"]["spans"] = [{"in": 0.2, "out": 3.7, "at": 0.0}]
        e["layout"]["segments"] = None; e["layout"]["keys"] = None; e["layout"]["window"] = dict(e["layout"]["window"], x=700, y=0, w=1080, h=1080, s=1.0, pad=False)
        e["layout"]["cam"] = {"w": 450, "h": 350, "keys": [[0.0, 0, 730]]}
        out = os.path.join(d, "o.mp4"); rep = RR(e, out)
        sm = [o for o in e["effects"] if o["op"] == "static_motion"]
        self.assertTrue(sm, rep.get("picture")); self.assertEqual(sm[0]["panel"], "window")
        self.assertTrue(rep.get("static_motion_after"))
        self.assertTrue(all(a["longest_still_s"] < 1.0 for a in rep["static_motion_after"]), rep["static_motion_after"])
        shutil.rmtree(d, ignore_errors=True)


class TestFxText(unittest.TestCase):
    def test_static_motion_filter(self):
        ch, last = FX.static_motion("st", {"t0": 1.0, "t1": 4.0, "region": [0, 840, 1080, 1080], "zoom": 1.03, "speed_px_s": 16}, 1080, 1920, 60, 0)
        txt = ";".join(ch)
        self.assertIn("trim=start=1.000:end=4.000", txt); self.assertIn("crop=1080:1080:0:840", txt); self.assertIn("overlay=x=0:y=840", txt)
        self.assertIn("fade=t=in", txt); self.assertEqual(last, "smo0o")
        self.assertIn("static_motion", FX.EFFECT_OPS)


if __name__ == "__main__":
    unittest.main()
