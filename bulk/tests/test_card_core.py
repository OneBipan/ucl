"""core-v2 card path: card loader / validator, card layouts (each drawn to 1080x1920 by ffmpeg on a test source), audio
modes, logos, lyrics, post captions, qa_card hard-fail rules (incl. the two owner-approved clips), music_edit cuts,
edge snapping, queue plan. ffmpeg / numpy parts skip when missing."""
import json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)
from bulk import card as C, card_edl as CE, post_caption as PC, music_edit as ME, card_run as CR, edl as E
from bulk.render import layouts as LY, graph as GR, text as TX

FF = shutil.which("ffmpeg") is not None
OWNER = os.path.join(os.path.dirname(REPO), "CLIPPING-system", "05_clips_sent_to_owner")
try:
    import numpy  # noqa
    NP = True
except Exception: NP = False


def base(**kw):
    c = {"slug": "t_card", "type": "gaming"}; c.update(kw); return c


class Validate(unittest.TestCase):
    def test_minimal_card_ok(self):
        e, w = C.validate(base()); self.assertEqual(e, [], e)

    def test_example_cards_ok(self):
        for f in ("foltyn_gta6.json", "hewgoe_4evr.json"):
            raw = C.load(os.path.join(REPO, "campaigns", "cards", f)); e, _ = C.validate(raw)
            if e and all("song" in x for x in e): continue          # assets not placed on this machine
            self.assertEqual(e, [], (f, e))

    def test_missing_slug_and_bad_enum(self):
        e, _ = C.validate({"type": "gaming"}); self.assertTrue(any("missing slug" in x for x in e))
        e, _ = C.validate(base(frame={"layout": "diagonal"})); self.assertTrue(any("layout" in x for x in e), e)

    def test_filler_needs_asset(self):
        e, _ = C.validate(base(frame={"layout": "filler_split"})); self.assertTrue(any("filler_asset" in x for x in e), e)

    def test_song_mode_needs_file(self):
        e, _ = C.validate(base(audio={"mode": "song_replace"})); self.assertTrue(any("song" in x for x in e), e)

    def test_forbid_ad_conflict_and_cta_text(self):
        e, _ = C.validate(base(rules={"disclosure": "forbid_#ad"}, post_caption={"required_text": "Buy now #ad"})); self.assertTrue(e)
        e, _ = C.validate(base(text={"cta": {"required": True, "when": "end"}})); self.assertTrue(any("cta" in x for x in e), e)

    def test_unknown_key_is_warning(self):
        e, w = C.validate(base(frame={"layout": "center_crop", "wobble": 3})); self.assertEqual(e, []); self.assertTrue(any("wobble" in x for x in w))

    def test_md_card(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "c.md")
        with open(p, "w") as f: f.write("# brief\n```json\n{\"slug\": \"md_card\", \"type\": \"podcast\" // comment\n}\n```\n")
        with open(p, "w") as f: f.write("# brief\n```json\n{\"slug\": \"md_card\",\n// a comment line\n\"type\": \"podcast\"}\n```\n")
        c = C.load(p); self.assertEqual(c["slug"], "md_card")


class Resolve(unittest.TestCase):
    def test_by_type_layers(self):
        r = C.resolve(base(type="podcast")); self.assertEqual(r["frame"]["layout"], "two_speaker"); self.assertTrue(r["text"]["captions"]["on"])
        r = C.resolve(base(type="music_edit", audio={"song_file": "x.mp3"})); self.assertEqual(r["audio"]["mode"], "song_replace"); self.assertEqual(r["length"]["follow"], "song")
        r = C.resolve(base(frame={"layout": "bars"})); self.assertEqual(r["frame"]["layout"], "bars")

    def test_length_window_and_spec(self):
        self.assertEqual(C.length_window(C.resolve(base(length={"fixed_s": 13.5}))), (13.0, 14.0))
        s = C.to_spec(C.resolve(base(post_to=["tiktok", "youtube"]))); self.assertEqual(s["platform"]["targets"], ["tiktok", "shorts"]); self.assertEqual(s["render"]["engine"], "repo")


def _render_layout(L, n=1.0, sw=1920, sh=1080, extra_inputs=()):
    d = tempfile.mkdtemp(); out = os.path.join(d, "o.mp4"); inputs = list(extra_inputs)
    I = GR.Inputs()
    lines = LY.build(L, 30, "vc", "st", 1080, 1920, add_file=lambda p, stream_loop=False: I.file(p, stream_loop=stream_loop) + 1)
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={sw}x{sh}:rate=30:duration={n}"] + I.args
    cmd += ["-filter_complex", "[0:v]null[vc];" + ";".join(lines), "-map", "[st]", "-t", str(n), "-c:v", "libx264", "-preset", "ultrafast", out]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode: raise AssertionError(r.stderr[-600:] + "\n" + ";".join(lines))
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", out], capture_output=True, text=True).stdout.strip()
    return p


@unittest.skipUnless(FF, "ffmpeg missing")
class Layouts(unittest.TestCase):
    def test_every_card_layout_draws_1080x1920(self):
        b = {"src_w": 1920, "src_h": 1080}
        cases = [dict(b, id="center_crop"), dict(b, id="center_crop", crop_x=0.2), dict(b, id="blur_fill"), dict(b, id="bars"), dict(b, id="square_box", box=1080, box_y=460),
                 dict(b, id="as_is"), dict(b, id="subject_track", keys=[(0.0, 100, 0), (0.5, 400, 0), (1.0, 600, 0)]),
                 dict(b, id="two_speaker", panels=[[100, 100, 800, 710], [1000, 100, 800, 710]]),
                 dict(b, id="card_facecam", seam=690, cam_rect=[1400, 600, 500, 318], window_rect=[100, 0, 1080, 1078])]
        for L in cases:
            self.assertEqual(_render_layout(L), "1080,1920", L["id"])

    def test_small_and_tall_sources(self):
        self.assertEqual(_render_layout({"id": "blur_fill", "src_w": 640, "src_h": 360}, sw=640, sh=360), "1080,1920")
        self.assertEqual(_render_layout({"id": "as_is", "src_w": 1080, "src_h": 1920}, sw=1080, sh=1920), "1080,1920")
        self.assertEqual(_render_layout({"id": "center_crop", "src_w": 720, "src_h": 1280}, sw=720, sh=1280), "1080,1920")

    def test_filler_split_needs_and_uses_asset(self):
        d = tempfile.mkdtemp(); fl = os.path.join(d, "f.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x480:rate=30:duration=0.5", fl], check=True)
        self.assertEqual(_render_layout({"id": "filler_split", "src_w": 1920, "src_h": 1080, "filler": fl, "share": 0.4}), "1080,1920")
        with self.assertRaises(ValueError): LY.build({"id": "filler_split", "src_w": 1920, "src_h": 1080}, 30)


class Geometry(unittest.TestCase):
    def test_facecam_window_never_holds_the_cam(self):
        for cam in ([1450, 620, 420, 440], [40, 600, 420, 440], [60, 40, 380, 300], [1500, 40, 380, 300]):
            seam, c2, win, ov = CE.facecam_geometry(cam, 1920, 1080)
            self.assertFalse(ov, cam)
            self.assertTrue(win[0] + win[2] <= cam[0] or win[0] >= cam[0] + cam[2] or win[1] + win[3] <= cam[1] or win[1] >= cam[1] + cam[3], (cam, win))
            self.assertAlmostEqual(c2[2] / float(c2[3]), 1080 / float(seam), delta=0.02)
            self.assertTrue(cam[0] <= c2[0] and c2[0] + c2[2] <= cam[0] + cam[2] + 2, (cam, c2))   # cam crop inside the cam box
            self.assertAlmostEqual(win[2] / float(win[3]), 1080 / float(1920 - seam), delta=0.01)       # lower panel never stretched
        _, _, win, _ = CE.facecam_geometry([1340, 432, 578, 648], 1920, 1080, text_cx=960)
        self.assertEqual(win[0] + win[2], 1340)                       # as near the subtitles' centre as the cam allows (minimap out)

    def test_speaker_panels_aspect(self):
        for p in CE.speaker_panels([(400, 400, 160), (1500, 420, 150)], 1920, 1080):
            self.assertAlmostEqual(p[2] / float(p[3]), 1080 / 960.0, delta=0.02); self.assertLessEqual(p[0] + p[2], 1920)

    def test_freeze_insert(self):
        sp, D = CE._insert_freeze([{"src": "a", "in": 10.0, "out": 20.0, "at": 0.0}], 4.0, 1.5)
        self.assertEqual(D, 11.5); self.assertTrue(sp[1]["freeze"]); self.assertEqual([s["at"] for s in sp], [0.0, 4.0, 5.5])

    def test_pick_y_avoids_faces_and_ui(self):
        y, rep = CE.pick_y([400, 1300], 120, [(0.0, [300, 300, 400, 300])], 0, 5)
        self.assertEqual(y, 1300); y, _ = CE.pick_y([60, 900], 120, [], 0, 5); self.assertEqual(y, 900)

    def test_pick_y_blocked_prefers_face_over_text(self):
        # L07 2026-12-28: captions fell back onto the hook box; text on text is worse than text over a face
        y, rep = CE.pick_y([960, 1440], 120, [(0.0, [300, 1380, 400, 200])], 0, 5, taken=[[60, 900, 960, 120]])
        self.assertEqual(y, 1440); self.assertIn("face", rep["fallback"])

    def test_as_is_hook_dropped_over_burned_text(self):
        from unittest import mock
        card = C.resolve(base(frame={"layout": "as_is"}, text={"hook": {"on": True}}))
        L = {"id": "as_is", "src_w": 1080, "src_h": 1920}
        job = {"spans": [{"src": "x.mp4", "in": 0, "out": 5}], "hook": "a hook", "index": 0}
        with mock.patch.object(CE.MD, "burned_text", return_value=[{"t": 1, "box": [200, 800, 600, 90], "text": "BIG TITLE"}, {"t": 1, "box": [10, 10, 80, 14], "text": "small chat"}]):
            bx = CE.burned_boxes(L, job)
        self.assertEqual(bx, [[200, 800, 600, 90]])                   # small text ignored

    def test_freeze_span_loops_before_fps(self):
        e = edl_for("original"); e["duration"] = 5.5
        e["video"]["spans"] = [{"src": "a.mp4", "in": 0, "out": 4, "at": 0}, {"src": "a.mp4", "in": 4, "out": 5.5, "at": 4, "freeze": True}]
        I = GR.Inputs(); f, _ = GR.video_graph(e, I); fz = next(x for x in f if "loop=loop=" in x)
        self.assertNotIn("fps=", fz); self.assertLess(fz.index("loop="), fz.index("scale="))


def edl_for(mode, song=None, logos=(), lyrics=None):
    e = {"version": "ucl-edl-1", "clip": "x.mp4", "renderer": "repo", "canvas": {"w": 1080, "h": 1920, "fps": 30}, "duration": 4.0,
         "source": {"path": "src.mp4", "w": 1920, "h": 1080}, "video": {"spans": [{"in": 0, "out": 4, "at": 0}]},
         "layout": {"id": "center_crop", "src_w": 1920, "src_h": 1080}, "captions": {"enabled": False, "cues": []}, "graphics": [], "effects": [],
         "audio": {"mode": mode, "song": song, "spans": [{"in": 0, "out": 4, "at": 0}] if mode in ("original", "music_bed") else [], "target": {"lufs": -14, "tp": -1.5}},
         "freezes": [], "intent": [], "unsupported": [], "provenance": {"plan_sha256": "x"}, "logos": list(logos)}
    if lyrics: e["graphics"].append(lyrics)
    return e


class AudioModes(unittest.TestCase):
    def test_graphs(self):
        I = GR.Inputs(); f, _ = GR.audio_graph(edl_for("mute"), I); self.assertIn("anullsrc", f[0])
        I = GR.Inputs(); f, _ = GR.audio_graph(edl_for("song_replace", {"file": "s.mp3", "offset": 2}), I)
        self.assertIn("s.mp3", I.args); self.assertNotIn("src.mp4", I.args)
        I = GR.Inputs(); f, _ = GR.audio_graph(edl_for("music_bed", {"file": "s.mp3", "duck": True}), I); self.assertTrue(any("sidechaincompress" in x for x in f))
        cmd, _ = GR.render_cmd(edl_for("mute"), "o.mp4", 1); fc = cmd[cmd.index("-filter_complex") + 1]; self.assertNotIn("loudnorm", fc)

    def test_validate_modes(self):
        self.assertTrue(any("song" in x for x in E.validate(edl_for("song_replace"))))
        self.assertEqual(E.validate(edl_for("song_replace", {"file": "s.mp3"})), [])
        self.assertEqual(E.unsupported(edl_for("original")), [])

    def test_logo_overlay_in_graph(self):
        I = GR.Inputs(); f, _ = GR.video_graph(edl_for("original", logos=[{"file": "l.gif", "x": 10, "y": 20, "w": 200}]), I)
        self.assertIn("-ignore_loop", I.args); self.assertTrue(any("overlay=x=10:y=20" in x for x in f))


class Lyrics(unittest.TestCase):
    def test_karaoke_tags(self):
        from bulk.render import cardtext as CT
        M = TX.TextMetrics(os.path.join(REPO, "fonts"))
        g = {"id": "lyrics", "yc": 1200, "lines": [{"s": 0.5, "e": 2.5, "text": "four ever more", "words": [{"w": "four", "s": 0.5, "e": 0.9}, {"w": "ever", "s": 1.0, "e": 1.4}, {"w": "more", "s": 1.5, "e": 2.2}]},
                                                  {"s": 3.0, "e": 4.0, "text": "no word timings here"}]}
        ev = CT.lyrics(g, M)
        self.assertEqual(len(ev), 2); self.assertIn("\\kf40", ev[0]); self.assertIn("\\k10", ev[0]); self.assertIn("\\kf", ev[1])
        ev2 = CT.lyrics({"lines": [{"s": 0, "e": 2.0, "text": "a b"}, {"s": 1.5, "e": 3, "text": "c d"}]}, M)
        self.assertIn("0:00:01.46", ev2[0].split(",")[2])               # one line on screen at a time


class PostCaption(unittest.TestCase):
    def test_foltyn_like(self):
        c = C.resolve(base(post_to=["tiktok", "youtube", "instagram"], post_caption={"tags": {"tiktok": "@tt", "instagram": "@ig", "youtube": "@YT in title"}, "hashtags": ["gta6"]}))
        pc = PC.build(c, hook="the heist went wrong")
        self.assertTrue(pc["platforms"]["tiktok"]["caption"].startswith("@tt")); self.assertIn("@YT", pc["platforms"]["youtube"]["title"])
        self.assertNotIn("@YT", pc["platforms"]["youtube"]["caption"].splitlines()[0]); self.assertIn("#gta6", pc["platforms"]["instagram"]["caption"]); self.assertEqual(pc["problems"], [])

    def test_required_text_and_ad(self):
        c = C.resolve(base(rules={"disclosure": "require_#ad"}, post_caption={"required_text": "4EVR BY X. OUT NOW. #gta6", "tags": {"all": "@brand"}}))
        pc = PC.build(c, hook="hook line")
        for p, e in pc["platforms"].items():
            self.assertIn("4EVR BY X. OUT NOW. #gta6", e["caption"]); self.assertIn("#ad", e["caption"].splitlines()); self.assertTrue(e["caption"].startswith("@brand"))
        c = C.resolve(base(rules={"disclosure": "forbid_#ad"}, post_caption={"hashtags": ["#ad", "#fun"]}))
        self.assertNotIn("#ad", PC.build(c, hook="x")["platforms"]["tiktok"]["caption"])


class MusicEdit(unittest.TestCase):
    def test_shot_bounds(self):
        bt = {"beats": [round(0.5 * k, 3) for k in range(1, 27)], "drop": 6.0, "tempo": 120}
        b = ME.shot_bounds(bt, 13.5, 4, 0.9, 3.2)
        self.assertEqual(b[0], 0.0); self.assertEqual(b[-1], 13.5)
        L = [y - x for x, y in zip(b, b[1:])]; self.assertTrue(all(0.5 <= x <= 3.21 for x in L), (b, L)); self.assertIn(6.0, b)

    def test_edits_of_one_run_never_reuse_a_shot(self):
        from unittest import mock
        pool = [{"src": f"s{i}.mp4", "start": 0.0, "end": 20.0, "score": 0.5} for i in range(3)]
        prof = [{"t": t / 2, "motion": 0.05, "bright": 0.4, "detail": 0.06} for t in range(40)]
        with mock.patch.object(ME, "_windows", lambda p: [(x, prof) for x in p]):
            avoid = {}; a = ME.fill(pool, [2.0] * 5, 0, avoid); b = ME.fill(pool, [2.0] * 5, 1, avoid)
        for x in a:
            for y in b:
                if x["src"] == y["src"]: self.assertTrue(x["out"] <= y["in"] or y["out"] <= x["in"], (x, y))

    def test_snap_edges(self):
        ws = [{"w": "a", "s": 0.0, "e": 0.4}, {"w": "b.", "s": 0.5, "e": 1.0}, {"w": "c", "s": 2.0, "e": 2.3}, {"w": "d", "s": 2.4, "e": 2.9}, {"w": "e", "s": 12.0, "e": 12.5}]
        a, b = CR.snap(1.7, 12.9, ws, 5, 20); self.assertAlmostEqual(a, 1.88, places=2); self.assertAlmostEqual(b, 12.75, places=2)


@unittest.skipUnless(FF and NP, "ffmpeg / numpy missing")
class QaCard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        def mk(name, size, a, dur=6):
            p = os.path.join(cls.d, name); ai = ["-f", "lavfi", "-i", "sine=frequency=440:duration=%d" % dur] if a == "tone" else (["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"] if a == "silent" else [])
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30:duration={dur}"] + ai + ["-t", str(dur), "-pix_fmt", "yuv420p", p], check=True)
            return p
        cls.good = mk("good.mp4", "1080x1920", "tone"); cls.small = mk("small.mp4", "720x1280", "tone"); cls.silent = mk("silent.mp4", "1080x1920", "silent")
        cls.noaud = mk("noaud.mp4", "1080x1920", None)

    def ids(self, v): return {h["id"] for h in v["hard_fail"]}

    def test_rules(self):
        from bulk import qa_card as QA
        c = C.resolve(base(length={"min_s": 3, "max_s": 20}))
        self.assertEqual(self.ids(QA.check(self.good, c)), set())
        self.assertIn("wrong_size", self.ids(QA.check(self.small, c)))
        self.assertIn("silent", self.ids(QA.check(self.silent, c)))
        self.assertNotIn("silent", self.ids(QA.check(self.silent, C.resolve(base(length={"min_s": 3}, audio={"mode": "mute_for_in_app_sound"})))))
        self.assertIn("silent", self.ids(QA.check(self.noaud, c)))
        self.assertIn("length", self.ids(QA.check(self.good, C.resolve(base(length={"min_s": 10, "max_s": 20})))))
        self.assertIn("broken_file", self.ids(QA.check(os.path.join(self.d, "nope.mp4"), c)))

    def test_required_text_from_edl(self):
        from bulk import qa_card as QA
        c = C.resolve(base(length={"min_s": 3}, text={"hook": {"on": True, "required": True}, "fixed_lines": [{"text": "Follow for more", "required": True}]}))
        e = {"graphics": [{"id": "title_box", "text": "a hook", "yc": 400, "t0": 0, "t1": 6}], "audio": {"mode": "original"}}
        v = QA.check(self.good, c, e); self.assertIn("required_text", self.ids(v))
        e["graphics"].append({"id": "text_item", "item": "line0", "text": "Follow for more", "yc": 1300, "t0": 0, "t1": 6})
        self.assertNotIn("required_text", self.ids(QA.check(self.good, c, e)))

    def test_owner_approved_clips_never_hard_fail(self):
        from bulk import qa_card as QA
        for f in ("2026-12-19_tjr_c11_D024_APPROVED_by_owner.mp4", "2026-11-22_kai_karma_lake_v4_APPROVED_reference.mp4"):
            p = os.path.join(OWNER, f)
            if not os.path.exists(p): self.skipTest("owner clips not on this machine")
            v = QA.check(p, C.resolve(base()))
            self.assertEqual(v["hard_fail"], [], (f, v["hard_fail"]))
            self.assertFalse(any(n.startswith("edge_band") for n in v["notes"]), (f, v["notes"]))


class QueuePlan(unittest.TestCase):
    def test_plan(self):
        d = tempfile.mkdtemp(); md = os.path.join(d, "moments"); os.makedirs(md)
        cp = os.path.join(d, "c.json")
        with open(cp, "w") as f: json.dump(base(slug="q_card"), f)
        with open(os.path.join(md, "q_card.json"), "w") as f: json.dump([{"source_id": "s", "start_s": 1, "end_s": 20, "score": 0.5}] * 3, f)
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf): CR.queue_plan_main([cp, "--moments-dir", md, "--max-clips", "2"])
        j = json.loads(buf.getvalue()); self.assertEqual(j["count"], 2); self.assertEqual([i["only"] for i in j["include"]], [0, 1])


if __name__ == "__main__":
    unittest.main()
