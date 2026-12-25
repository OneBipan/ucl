"""EDL (bulk/edl.py, bulk/edl_schema.json) and its QA hooks (bulk/qa_output.py). Synthetic plans only; stdlib (the OCR hook
test needs numpy + cv2 + ffmpeg and is skipped without them)."""
import copy, json, os, shutil, subprocess, tempfile, unittest
from bulk import edl as E, qa_output as QO, qa_registry as QR


def words(txt, t0=0.2, step=0.3):
    return [{"w": w, "s": round(t0 + i * step, 3), "e": round(t0 + i * step + 0.25, 3)} for i, w in enumerate(txt.split())]


def plan(captions=True, graphics=None, freeze=False, layout="router"):
    W = words("so this is the thing. nobody saw it coming at all")
    clips = [{"in": 10.0, "out": 14.0, "at": 0.0}, {"in": 15.0, "out": 17.0, "at": 4.0}]
    if freeze: clips.append({"in": 17.0, "out": 17.8, "at": 6.0, "freeze": True})
    D = round(sum(c["out"] - c["in"] for c in clips), 3)
    cam = {"x": 84, "y": 730, "w": 448, "h": 348, "router": True, "seam": 840, "cam_keys": [[0.0, 84, 730], [4.0, 90, 730]]}
    lay = ({"id": "split", "cam": cam, "panel": {"win": {"x": 616, "y": 0, "w": 1080, "h": 1080, "s": 1.0, "dw": 1080, "dh": 1080, "pad": False},
                                                 "keys": None, "src": [1920, 1080]}} if layout == "router" else {"id": "face_crop", "faces_cx": 900})
    P = {"v": 1, "output": {"w": 1080, "h": 1920, "fps": 30}, "duration": D, "sources": {"main": {"path": "/x/src.mp4"}},
         "video": [{"id": "main", "mode": "layout", "source": "main", "clips": clips, "layout": lay}],
         "audio": {"layers": [{"source": "main", "clips": [dict(c) for c in clips if not c.get("freeze")]}], "bleeps": [], "sfx": [],
                   "master": {"lufs": -14, "tp": -1.5}},
         "graphics": graphics if graphics is not None else [{"id": "title_box", "text": "He paid 40 dollars for a jacket", "t0": 0, "t1": D, "y": 1050},
                                                            {"id": "progress_bar", "t0": 0, "t1": D, "params": {"y": 834}}],
         "director": {"beats": [{"s": c["in"], "e": c["out"], "at": c["at"]} for c in clips]}}
    if captions: P["captions"] = {"style": "seam_highlight", "words": W, "y": 840, "plate": True}
    return P


class TestEdlBuild(unittest.TestCase):
    def test_facecam_plan_builds_valid(self):
        e = E.build(plan(), "x_c1.mp4", renderer="repo")
        self.assertEqual(E.validate(e), [])
        self.assertEqual(E.unsupported(e), [])
        self.assertEqual(e["version"], "ucl-edl-1")
        L = e["layout"]; self.assertEqual(L["id"], "facecam_screen"); self.assertEqual(L["seam"], 840)
        self.assertEqual(L["cam"]["keys"][1], [4.0, 90, 730])
        self.assertEqual(e["title"]["text"], "He paid 40 dollars for a jacket")
        self.assertEqual(e["audio"]["target"]["lufs"], -14.0); self.assertTrue(e["audio"]["target"]["two_pass"])
        self.assertIn({"op": "captions", "switch": "captions.enabled", "on": True, "why": "seam_highlight"}, e["intent"])

    def test_caption_cues_are_the_planned_words_in_order(self):
        e = E.build(plan(), "x_c1.mp4", renderer="repo")
        drawn = " ".join(q["text"] for q in e["captions"]["cues"]).replace(".", "")
        self.assertEqual(drawn.split(), "so this is the thing nobody saw it coming at all".split())
        for q in e["captions"]["cues"]: self.assertLessEqual(len(q["text"].split()), 3)

    def test_captions_off(self):
        e = E.build(plan(captions=False), "x_c1.mp4")
        self.assertFalse(e["captions"]["enabled"]); self.assertEqual(e["captions"]["cues"], [])
        self.assertEqual(E.validate(e), [])

    def test_freeze_spans_listed(self):
        e = E.build(plan(freeze=True), "x_c1.mp4")
        self.assertEqual(e["freezes"], [{"t0": 6.0, "t1": 6.8, "why": "plan freeze clip"}])
        self.assertTrue(e["video"]["spans"][-1]["freeze"])

    def test_engine_only_graphic_and_layout_are_unsupported(self):
        e = E.build(plan(graphics=[{"id": "meter", "t0": 0, "t1": 2, "params": {}}]), "x_c1.mp4", renderer="repo")
        self.assertIn("graphic meter: engine only", E.unsupported(e))
        # 2026-12-25: the engine's face_crop is drawn by the repo renderer (bulk/render/layouts.face_crop) when the plan has
        # the face x; without it the layout stays engine-only
        e = E.build(plan(layout="engine"), "x_c1.mp4", renderer="repo")
        self.assertEqual(e["layout"]["id"], "face_crop"); self.assertFalse(any("face_crop" in u for u in E.unsupported(e)))
        P = plan(layout="engine"); P["video"][0]["layout"]["faces_cx"] = None
        e = E.build(P, "x_c1.mp4", renderer="repo")
        self.assertTrue(any("face_crop" in u for u in E.unsupported(e)))
        e = E.build(plan(layout="engine"), "x_c1.mp4", renderer="engine")        # engine EDL: reference, unchanged
        self.assertTrue(e["layout"]["id"].startswith("engine:"))

    def test_schema_rejects_bad_edl(self):
        e = E.build(plan(), "x_c1.mp4")
        bad = copy.deepcopy(e); bad["version"] = "ucl-edl-0"
        self.assertTrue(any("version" in x for x in E.validate(bad)))
        bad = copy.deepcopy(e); bad["video"]["spans"][1]["at"] = 9.0
        self.assertTrue(any("back to back" in x for x in E.validate(bad)))
        bad = copy.deepcopy(e); del bad["audio"]["target"]
        self.assertTrue(any("target" in x for x in E.validate(bad)))
        bad = copy.deepcopy(e); bad["canvas"]["w"] = 720
        self.assertTrue(E.validate(bad))

    def test_fx_switches_default_off_and_honest(self):
        e = E.build(plan(), "x_c1.mp4", spec={"render": {"fx": {"enabled": True, "punch_in": {"enabled": True}, "grade": {"enabled": True}},
                                                         "sfx": {"enabled": True}}})
        self.assertEqual([x["op"] for x in e["effects"]], ["grade"])
        self.assertTrue(any("punch_in" in u for u in e["unhonoured"])); self.assertTrue(any("render.sfx" in u for u in e["unhonoured"]))
        e = E.build(plan(), "x_c1.mp4")
        self.assertEqual(e["effects"], []); self.assertEqual(e["unhonoured"], [])

    def test_geometry_segments_map_shots_to_output_clock(self):
        shots = [{"method": "full_frame", "shot": "s1", "start": 10.0, "end": 15.5, "window": {"w": 606, "h": 1080},
                  "path": [{"t": 10.0, "x": 100, "y": 0}, {"t": 14.0, "x": 500, "y": 0}], "confidence": 0.8},
                 {"method": "passthrough", "shot": "s2", "start": 15.5, "end": 20.0, "window": {"w": 1920, "h": 1080, "fit": "blur_pad"},
                  "path": [{"t": 15.5, "x": 0, "y": 0}], "confidence": 0.6}]
        spans = [{"in": 10.0, "out": 14.0, "at": 0.0}, {"in": 15.0, "out": 18.0, "at": 4.0}]
        segs = E.geometry_segments(shots, spans, 1920, 1080)
        self.assertEqual([s["layout"] for s in segs], ["full_frame", "passthrough"])
        self.assertEqual(segs[0]["t0"], 0.0); self.assertAlmostEqual(segs[1]["t0"], 4.5, places=2); self.assertAlmostEqual(segs[-1]["t1"], 7.0, places=2)
        k = segs[0]["keys"]; self.assertEqual(k[0][1], 100); self.assertEqual([x for x in k if x[0] == 4.0][0][1], 500)
        self.assertTrue(all(x % 2 == 0 for _, x, _ in k))
        rec = {"shots": shots, "src_w": 1920, "src_h": 1080}
        P = plan(layout="engine"); P["video"][0]["clips"] = spans; P["audio"]["layers"][0]["clips"] = spans; P["duration"] = 7.0
        e = E.build(P, "x_c1.mp4", rec=rec, renderer="repo")
        self.assertEqual(e["layout"]["id"], "segments"); self.assertEqual(E.unsupported(e), []); self.assertEqual(E.validate(e), [])

    def test_engine_mode_edl_is_reference_only(self):
        e = E.build(plan(), "x_c1.mp4")
        self.assertEqual(e["renderer"], "engine")


class TestQaHooks(unittest.TestCase):
    def test_caption_layer_fails_when_edl_cues_differ(self):
        P = plan(); W = P["captions"]["words"]
        local = [dict(w, s=w["s"] + 10.0, e=w["e"] + 10.0) for w in W]
        e = E.build(P, "x_c1.mp4", renderer="repo")
        self.assertEqual(QO.caption_layer(P, local, {}, None, e)["status"], "PASS")
        bad = copy.deepcopy(e)
        for q in bad["captions"]["cues"]: q["text"] = "lorem ipsum"
        r = QO.caption_layer(P, local, {}, None, bad)
        self.assertEqual(r["status"], "FAIL"); self.assertLess(r["evidence"]["edl_match"], 0.9)
        eng = copy.deepcopy(bad); eng["renderer"] = "engine"            # engine EDL is reference only: no effect
        self.assertEqual(QO.caption_layer(P, local, {}, None, eng)["status"], "PASS")

    def test_intentional_freezes_settle_only_inside(self):
        e = E.build(plan(freeze=True), "x_c1.mp4", renderer="repo")
        mk = lambda: [{"id": "freeze", "status": "REVIEW", "evidence": {"frozen_review": [{"start": 6.05, "end": 6.75}]}}]
        self.assertEqual(QO.intentional_freezes(mk(), e)[0]["status"], "PASS")
        out = [{"id": "freeze", "status": "REVIEW", "evidence": {"frozen_review": [{"start": 6.05, "end": 6.75}, {"start": 2.0, "end": 3.0}]}}]
        self.assertEqual(QO.intentional_freezes(out, e)[0]["status"], "REVIEW")
        fail = [{"id": "freeze", "status": "REVIEW", "evidence": {"frozen_review": [{"start": 6.1, "end": 6.7}], "frozen_fail": [{"start": 6.1, "end": 6.7}]}}]
        self.assertEqual(QO.intentional_freezes(fail, e)[0]["status"], "REVIEW")
        eng = dict(e, renderer="engine")
        self.assertEqual(QO.intentional_freezes(mk(), eng)[0]["status"], "REVIEW")
        nofz = E.build(plan(), "x_c1.mp4", renderer="repo")
        self.assertEqual(QO.intentional_freezes(mk(), nofz)[0]["status"], "REVIEW")

    def test_caption_ocr_registered_conditional(self):
        self.assertIn("caption_ocr", QR.ids()); self.assertNotIn("caption_ocr", QR.ORDER)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg missing")
    def test_caption_ocr_with_fake_ocr(self):
        try: import cv2, numpy  # noqa: F401
        except ImportError: self.skipTest("numpy / cv2 missing")
        d = tempfile.mkdtemp(); mp4 = os.path.join(d, "c.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=1080x1920:d=4:r=10", "-pix_fmt", "yuv420p", mp4], check=True)
        e = E.build(plan(), "c.mp4", renderer="repo")
        texts = iter([q["text"] for q in e["captions"]["cues"] if q["e"] - q["s"] >= 0.25] * 2)
        good = QO.caption_ocr(mp4, e, ocr=lambda im: next(texts))
        self.assertEqual(good["status"], "PASS")
        bad = QO.caption_ocr(mp4, e, ocr=lambda im: "")
        self.assertEqual(bad["status"], "REVIEW")


if __name__ == "__main__":
    unittest.main()
