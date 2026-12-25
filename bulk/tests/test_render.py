"""Repo renderer (bulk/render): filter text, layouts, loudness, effects, SFX, bridge fallback. Synthetic sources only.
Renders need ffmpeg (skipped without it); colour checks read raw RGB frames with plain python (no numpy)."""
import json, os, shutil, subprocess, sys, tempfile, types, unittest
from bulk import edl as E, render_bridge as RB
from bulk.render import graph as GR, layouts as LY, fx as FX, render as RR, Unsupported, threads_for
from bulk.tests.test_edl import plan

FF = shutil.which("ffmpeg")
TMP = tempfile.mkdtemp(prefix="ucl_render_")


def src(name="src", W=1920, H=1080, dur=3, layout="halves"):
    """Colour-coded source: left half red, right half blue, a green 200x200 'cam' at (100, 800), a 440 Hz tone."""
    p = os.path.join(TMP, f"{name}_{W}x{H}.mp4")
    if os.path.exists(p): return p
    fc = (f"color=c=red:s={W}x{H}:r=10:d={dur}[a];color=c=blue:s={W // 2}x{H}:r=10:d={dur}[b];color=c=lime:s=200x200:r=10:d={dur}[g];"
          f"[a][b]overlay={W // 2}:0[ab];[ab][g]overlay=100:{min(H - 200, 800)}[v]")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-filter_complex", fc, "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}:sample_rate=48000",
                    "-map", "[v]", "-map", "0:a", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", p], check=True)
    return p


def rgb_at(mp4, t, x, y, W=1080, H=1920):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", mp4, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True).stdout
    i = (y * W + x) * 3
    return tuple(raw[i:i + 3])


def colour(c):
    r, g, b = c
    if r > 150 and g < 90 and b < 90: return "red"
    if b > 150 and r < 90 and g < 90: return "blue"
    if g > 150 and r < 120 and b < 120: return "green"
    return f"other{c}"


def probe(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height:format=duration", "-of", "json", p], capture_output=True, text=True)
    return json.loads(r.stdout)


def seg_edl(segs, path, D=2.0):
    e = E.build(plan(captions=False, graphics=[]), "g.mp4", renderer="repo")
    e["layout"] = {"id": "segments", "segments": segs}
    e["video"]["spans"] = [{"in": 0.0, "out": D, "at": 0.0}]; e["audio"]["spans"] = [{"in": 0.0, "out": D, "at": 0.0}]
    e["duration"] = D; e["source"]["path"] = path; e["canvas"]["fps"] = 10
    return e


class TestFilters(unittest.TestCase):
    def test_facecam_uses_the_bridge_window_filter(self):
        e = E.build(plan(), "x.mp4", renderer="repo")
        lines = LY.build(e["layout"], 30)
        win = e["layout"]["window"]
        self.assertIn(RB.window_filter("stc2", "stgm", win, 1920 - 840, None)[0], lines)
        self.assertTrue(any("crop=448:348:'if(lt(t\\,4.000)\\,84\\,90)'" in l for l in lines), lines[1])
        self.assertTrue(lines[-1].endswith("vstack[st]"))
        e["layout"]["segments"] = [{"t0": 0.0, "t1": 3.0, "w": 1080, "h": 1080, "s": 1.0, "fit": None, "keys": [(0.0, 616, 0)]},
                                   {"t0": 3.0, "t1": 6.8, "w": 720, "h": 720, "s": 1.5, "fit": None, "keys": [(3.0, 700, 100), (6.8, 760, 120)]}]
        lines = LY.build(e["layout"], 30)
        for l in RB.segments_filter("stc2", "stgm", e["layout"]["segments"], 1080, 1080): self.assertIn(l, lines)

    def test_render_cmd_threads_master_and_labels(self):
        e = E.build(plan(), "x.mp4", renderer="repo")
        m = {"input_i": "-20.1", "input_tp": "-5.0", "input_lra": "3.0", "input_thresh": "-30.5", "target_offset": "0.2"}
        cmd, _ = GR.render_cmd(e, "/tmp/o.mp4", 4, None, (), m)
        fc = cmd[cmd.index("-filter_complex") + 1]
        self.assertEqual(cmd[cmd.index("-threads") + 1], "4"); self.assertEqual(cmd[cmd.index("-filter_complex_threads") + 1], "4")
        self.assertIn("loudnorm=I=-14:TP=-1.5:LRA=11:measured_I=-20.1:measured_TP=-5.0", fc); self.assertIn("linear=true", fc)
        self.assertIn("alimiter=limit=0.75:level=false[ao]", fc); self.assertIn("null[vo]", fc)
        self.assertIn("1080x12" if False else "s=1080x12", fc)                    # progress bar
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "libx264"); self.assertIn("+faststart", cmd)
        mc = GR.measure_cmd(e); self.assertIn("print_format=json", " ".join(mc)); self.assertIn("-vn", mc)

    def test_ending_fades_added(self):
        e = E.build(plan(), "x.mp4", renderer="repo", ending={"enabled": True, "audio_fade_s": 0.3, "video_fade_s": 0.5})
        cmd, rep = GR.render_cmd(e, "/tmp/o.mp4", 2)
        self.assertIn("afade", rep); self.assertIn("vfade", rep)

    def test_threads_default_all_cores(self):
        e = E.build(plan(), "x.mp4")
        self.assertEqual(threads_for(e), os.cpu_count() or 1); self.assertEqual(threads_for(e, 3), 3)
        e["render"]["threads"] = 2; self.assertEqual(threads_for(e), 2)

    def test_parse_loudnorm(self):
        err = 'junk\n[Parsed_loudnorm_0 @ 0x1]\n{\n "input_i" : "-23.0",\n "input_tp" : "-4.0",\n "input_lra" : "1.0",\n "input_thresh" : "-33.0",\n "target_offset" : "0.1"\n}\n'
        self.assertEqual(GR.parse_loudnorm(err)["input_i"], "-23.0"); self.assertIsNone(GR.parse_loudnorm("nothing"))

    def test_unsupported_refused(self):
        e = E.build(plan(graphics=[{"id": "meter", "t0": 0, "t1": 1, "params": {}}]), "x.mp4", renderer="repo")
        with self.assertRaises(Unsupported): RR(e, os.path.join(TMP, "never.mp4"))


@unittest.skipUnless(FF, "ffmpeg missing")
class TestRender(unittest.TestCase):
    def test_facecam_screen_end_to_end_audio_and_loudness(self):
        P = plan(); P["output"]["fps"] = 10
        P["video"][0]["clips"] = [{"in": 0.0, "out": 1.2, "at": 0.0}, {"in": 1.5, "out": 2.5, "at": 1.2}]
        P["audio"]["layers"][0]["clips"] = [dict(c) for c in P["video"][0]["clips"]]; P["duration"] = 2.2
        P["sources"]["main"]["path"] = src()
        e = E.build(P, "fc.mp4", renderer="repo"); self.assertEqual(E.validate(e), [])
        out = os.path.join(TMP, "fc.mp4"); rep = RR(e, out, threads=2)
        pr = probe(out); v = [s for s in pr["streams"] if s["codec_type"] == "video"][0]
        self.assertEqual((v["width"], v["height"]), (1080, 1920)); self.assertTrue(any(s["codec_type"] == "audio" for s in pr["streams"]))
        self.assertAlmostEqual(float(pr["format"]["duration"]), 2.2, delta=0.12)
        self.assertTrue(rep["loudness"]["two_pass"]); self.assertEqual(rep["threads"], 2)
        self.assertEqual(colour(rgb_at(out, 1.0, 540, 1500)), "blue")     # window x=616..1696 of the source: the blue half
        self.assertEqual(colour(rgb_at(out, 1.0, 280, 410)), "green")     # cam crop 448x348 at (84, 730): source (200, 900) = green square
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", out, "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True)
        I = float(r.stderr.rsplit("I:", 1)[1].split("LUFS")[0])
        self.assertLess(abs(I - (-14.0)), 1.5, f"integrated loudness {I}")

    def test_audio_follows_timestamps_on_a_skewed_source(self):
        """Offline render-job sim 2026-12-25: a source whose audio packets hold more samples than their timestamps span made
        the repo render's audio outlast the clip (+0.47 s on 28.3 s), late against the video, with the ending fade on the
        wrong sound (output QA ending REVIEW). Each span is now laid on its timestamps (graph.A_SYNC)."""
        p = os.path.join(TMP, "skew.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=1920x1080:r=10:d=4", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=4.4:sample_rate=48000", "-filter_complex", "[1:a]asetpts=N/SR/TB*0.94[a]",
                        "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-t", "4", p], check=True)
        P = plan(); P["output"]["fps"] = 10
        P["video"][0]["clips"] = [{"in": 0.2, "out": 1.6, "at": 0.0}, {"in": 1.8, "out": 3.4, "at": 1.4}]
        P["audio"]["layers"][0]["clips"] = [dict(c) for c in P["video"][0]["clips"]]; P["duration"] = 3.0
        P["sources"]["main"]["path"] = p
        e = E.build(P, "skew.mp4", renderer="repo", ending={"enabled": True, "audio_fade_s": 0.12, "video_fade_s": 0.0})
        self.assertEqual(E.validate(e), [])
        out = os.path.join(TMP, "skew_out.mp4"); RR(e, out, threads=2)
        wav = os.path.join(TMP, "skew_out.wav")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", out, "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", wav], check=True)
        import array, math, wave
        w = wave.open(wav); n = w.getnframes(); a = array.array("h", w.readframes(n))
        self.assertAlmostEqual(n / 48000, 3.0, delta=0.06, msg=f"decoded audio {n / 48000:.3f} s for a 3.0 s clip")
        tail = a[-int(0.03 * 48000):]; body = a[int(1.0 * 48000):int(1.5 * 48000)]
        db = lambda x: 20 * math.log10(math.sqrt(sum(v * v for v in x) / len(x)) / 32768 + 1e-9)
        self.assertLess(db(tail), db(body) - 12, f"ending fade not on the last samples: tail {db(tail):.1f} dB, body {db(body):.1f} dB")
        self.assertIn(GR.A_SYNC, " ".join(GR.render_cmd(e, out, 2)[0]))

    def test_geometry_layouts_drawn(self):
        p = src(); W, H = 1920, 1080
        cases = {
            "full_frame": ({"layout": "full_frame", "w": 606, "h": 1080, "keys": [(0.0, 100, 0)]}, {(540, 960): "red"}),
            "sports_follow": ({"layout": "sports_follow", "w": 606, "h": 1080, "keys": [(0.0, 1200, 0)]}, {(540, 960): "blue"}),
            "podcast_split": ({"layout": "podcast_split", "mode": "split", "w": 0, "h": 0, "keys": [],
                               "panels": [{"box": [300, 100, 800, 544], "out": [0, 0, 1080, 960]}, {"box": [1200, 100, 1700, 544], "out": [0, 960, 1080, 1920]}]},
                              {(540, 480): "red", (540, 1440): "blue"}),
            "podcast_active": ({"layout": "podcast_split", "mode": "active_speaker", "w": 606, "h": 1080, "keys": [(0.0, 100, 0), (1.0, 1200, 0)]},
                               {(540, 960): ("red", 0.5), (541, 960): ("blue", 1.5)}),
            "gaming_facecam": ({"layout": "gaming_facecam", "cam": [100, 800, 300, 1000], "cam_h": 576, "cam_position": "top", "w": 1060, "h": 1080,
                                "keys": [(0.0, 1000, 0)]}, {(540, 280): "green", (540, 1300): "blue"}),
            "passthrough": ({"layout": "passthrough", "fit": "black_pad", "w": W, "h": H, "keys": [(0.0, 0, 0)]}, {(200, 960): "red", (900, 960): "blue", (540, 100): "black"}),
        }
        for name, (seg, want) in cases.items():
            seg = dict(seg, t0=0.0, t1=2.0, src_w=W, src_h=H)
            e = seg_edl([seg], p); self.assertEqual(E.unsupported(e), [], name)
            out = os.path.join(TMP, f"geo_{name}.mp4"); RR(e, out, threads=2)
            for (x, y), c in want.items():
                t = 1.0
                if isinstance(c, tuple): c, t = c
                got = rgb_at(out, t, x, y)
                self.assertEqual("black" if max(got) < 40 else colour(got), c, f"{name} at {(x, y)} t={t}: {got}")

    def test_two_segments_concat(self):
        p = src()
        segs = [{"layout": "full_frame", "t0": 0.0, "t1": 1.0, "w": 606, "h": 1080, "keys": [(0.0, 100, 0)], "src_w": 1920, "src_h": 1080},
                {"layout": "passthrough", "fit": "crop", "t0": 1.0, "t1": 2.0, "w": 1920, "h": 1080, "y": 0, "keys": [(1.0, 0, 0)], "src_w": 1920, "src_h": 1080}]
        out = os.path.join(TMP, "two.mp4"); RR(seg_edl(segs, p), out, threads=2)
        self.assertEqual(colour(rgb_at(out, 0.5, 540, 960)), "red")
        self.assertAlmostEqual(float(probe(out)["format"]["duration"]), 2.0, delta=0.12)

    def test_effects_and_sfx_plumbing(self):
        p = src(); wav = os.path.join(TMP, "click.wav")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=2000:duration=0.3", wav], check=True)
        e = seg_edl([{"layout": "full_frame", "t0": 0.0, "t1": 2.0, "w": 606, "h": 1080, "keys": [(0.0, 100, 0)], "src_w": 1920, "src_h": 1080}], p)
        e["effects"] = [{"op": "punch_in", "t0": 0.2, "t1": 0.8, "scale": 1.15}, {"op": "shake", "t0": 1.0, "t1": 1.4},
                        {"op": "flash_fx", "t0": 1.5, "dur_s": 0.12}, {"op": "grade", "t0": 0, "t1": 2.0}]
        e["audio"]["sfx"] = [{"file": wav, "t": 0.5, "len": 0.3, "gain_db": -6}]
        self.assertEqual(E.validate(e), [])
        out = os.path.join(TMP, "fx.mp4"); RR(e, out, threads=2)
        self.assertTrue(os.path.getsize(out) > 2000)

    def test_freeze_span_holds_one_frame(self):
        p = src()
        e = seg_edl([{"layout": "full_frame", "t0": 0.0, "t1": 2.0, "w": 606, "h": 1080, "keys": [(0.0, 100, 0)], "src_w": 1920, "src_h": 1080}], p)
        e["video"]["spans"] = [{"in": 0.0, "out": 1.0, "at": 0.0}, {"in": 1.0, "out": 2.0, "at": 1.0, "freeze": True}]
        out = os.path.join(TMP, "fz.mp4"); RR(e, out, threads=2)
        self.assertAlmostEqual(float(probe(out)["format"]["duration"]), 2.0, delta=0.12)


class TestBridge(unittest.TestCase):
    def test_repo_mode_falls_back_to_engine_on_unsupported_and_says_so(self):
        calls = []
        fake = types.ModuleType("editplan"); fake.compile_plan = lambda plan, out, *k, **kw: calls.append(out) or {"renderer": "ffmpeg"}
        old = sys.modules.get("editplan"); sys.modules["editplan"] = fake
        RB.STATE.update(framing=[], repo_renders=[], repo_calls=0, ending_cur=None)
        try:
            from bulk import caption_styles as CS
            RB.install_repo_renderer(tempfile.mkdtemp(), {}, CS)
            out = os.path.join(TMP, "fb_c1.mp4")
            r = fake.compile_plan(plan(graphics=[{"id": "meter", "t0": 0, "t1": 1, "params": {}}]), out)
            self.assertEqual(r, {"renderer": "ffmpeg"}); self.assertEqual(calls, [out])
            row = RB.STATE["repo_renders"][-1]
            self.assertEqual(row["renderer"], "engine"); self.assertIn("meter", row["why"])
            with open(out[:-4] + ".edl.json") as f: ed = json.load(f)
            self.assertEqual(ed["renderer"], "engine"); self.assertIn("meter", ed["repo_fallback"])
        finally:
            if old is None: sys.modules.pop("editplan", None)
            else: sys.modules["editplan"] = old

    @unittest.skipUnless(FF, "ffmpeg missing")
    def test_repo_mode_renders_through_compile_plan(self):
        fake = types.ModuleType("editplan"); fake.compile_plan = lambda *a, **k: self.fail("engine compile must not run")
        old = sys.modules.get("editplan"); sys.modules["editplan"] = fake
        RB.STATE.update(framing=[], repo_renders=[], repo_calls=0, ending_cur=None)
        try:
            from bulk import caption_styles as CS
            RB.install_repo_renderer(tempfile.mkdtemp(), {}, CS)
            P = plan(captions=False); P["output"]["fps"] = 10; P["sources"]["main"]["path"] = src()
            P["video"][0]["clips"] = [{"in": 0.0, "out": 1.5, "at": 0.0}]; P["audio"]["layers"][0]["clips"] = [{"in": 0.0, "out": 1.5, "at": 0.0}]; P["duration"] = 1.5
            out = os.path.join(TMP, "br_c1.mp4"); r = fake.compile_plan(P, out)
            self.assertTrue(r["renderer"].startswith("repo")); self.assertTrue(os.path.exists(out))
            self.assertEqual(RB.STATE["repo_renders"][-1]["renderer"], "repo")
        finally:
            if old is None: sys.modules.pop("editplan", None)
            else: sys.modules["editplan"] = old


if __name__ == "__main__":
    unittest.main()
