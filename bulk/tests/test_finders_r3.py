"""finders-v2 round-3 additions, offline: action_windows, chat 'clip it' calls, viewer_clips (stubbed HTTP),
audio_transient noise-likeness, beats backend switch. Synthetic signals only; skip without numpy (and ffmpeg for video)."""
import os, random, shutil, subprocess, tempfile, unittest, wave

try:
    import numpy as np
    HAVE_NP = True
except ImportError:
    HAVE_NP = False
HAVE_FF = shutil.which("ffmpeg") is not None


def ctx(dur=600.0, **kw):
    from bulk.finders import Context
    class C(Context):
        def __init__(s): pass
    c = C(); c.t0, c.t1, c.dur, c.total, c.card, c.words, c.cuts, c.prior, c.fetch = 0.0, dur, dur, dur, {}, None, [], [], {}
    c.meta = {"id": "t", "platform": "file", "duration": dur}
    for k, v in kw.items(): setattr(c, k, v)
    return c


def wav(x, sr=16000):
    p = tempfile.mktemp(suffix=".wav")
    with wave.open(p, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return p


@unittest.skipUnless(HAVE_NP, "numpy")
class TestActionWindows(unittest.TestCase):
    def test_window_scores_loud_moving_quiet(self):
        from bulk.finders import action_windows as AW
        rs = np.random.RandomState(0); n = 300
        loud = -30 + rs.randn(n) * 1.0; mot = 5 + rs.rand(n)
        loud[150:160] += 12; mot[150:160] += 8                       # action: loud + moving
        loud[60:70] += 12                                            # loud talking, static picture
        mot[220:230] += 8                                            # moving, quiet (menu scroll)
        sp = np.zeros(n); sp[150:160] = 0.2; sp[60:70] = 3.0
        st, A, _p = AW.window_scores(loud, mot, sp, dict(AW.DEFAULT))
        best = int(st[int(np.argmax(A))]); self.assertTrue(144 <= best <= 156, best)      # the window overlaps the action by >= 6 of 10 s
        self.assertEqual(float(A[(st >= 58) & (st <= 62)].max()), 0.0)     # loud alone is not action
        self.assertEqual(float(A[(st >= 218) & (st <= 222)].max()), 0.0)   # motion alone is not action
        # with a transcript, a wordy loud+moving window ranks under the quiet one
        sp2 = sp.copy(); loud[250:260] += 12; mot[250:260] += 8; sp2[250:260] = 4.0
        st, A, _p = AW.window_scores(loud, mot, sp2, dict(AW.DEFAULT))
        self.assertGreater(A[list(st).index(150)], A[list(st).index(250)])

    @unittest.skipUnless(HAVE_FF, "ffmpeg")
    def test_run_on_synthetic_video(self):
        from bulk.finders import action_windows as AW
        d = tempfile.mkdtemp(); n = 120; sr = 16000; rs = np.random.RandomState(1)
        x = (rs.randn(sr * n) * 0.01).astype(np.float32); x[sr * 60:sr * 68] += (rs.randn(sr * 8) * 0.4).astype(np.float32)
        a = wav(x, sr); v = os.path.join(d, "p.mp4")
        # static grey, then noise frames 60-68 s
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=gray:s=64x36:r=4:d=60", "-f", "lavfi", "-i", "nullsrc=s=64x36:r=4:d=8,geq=random(1)*255:128:128",
                        "-f", "lavfi", "-i", "color=gray:s=64x36:r=4:d=52", "-filter_complex", "[0][1][2]concat=n=3:v=1:a=0,format=yuv420p", v], check=True)
        c = ctx(float(n), proxy=lambda fps=4: v, audio=lambda: a)
        out = AW.run(c, {})
        pk = [k["peak_s"] for k in out["candidates"]]
        self.assertTrue(any(55 <= p <= 70 for p in pk), (pk, out["info"]))
        self.assertIn("action", out["series"])
        shutil.rmtree(d, ignore_errors=True); os.remove(a)

    def test_skip_without_proxy_and_weighting(self):
        from bulk.finders import action_windows as AW
        from bulk.finders.combine import combine
        from bulk.finders.common import cand
        def boom(fps=4): raise RuntimeError("no video")
        self.assertIn("skipped", AW.run(ctx(proxy=boom), {})["info"])
        L = {"length": {"min_s": 10, "max_s": 40, "lead_in_s": 10, "reaction_s": 4}}
        act = cand("action_windows", "action", 575, 0.9, 570, 580, action_solo=False)
        hit = cand("audio_transient", "impact", 575.5, 0.6, 575, 576, transient_solo=False)
        self.assertEqual(combine([act], "x", 700, L)[0], [])                       # alone: below the bar
        k, _ = combine([act, hit], "x", 700, L); self.assertEqual(len(k), 1)        # with a sound hit: passes
        self.assertTrue(k[0]["start_s"] <= 566 and k[0]["end_s"] >= 578, k[0])
        k, _ = combine([act | {"signals": {"action_solo": True}}], "x", 700, L); self.assertEqual(len(k), 1)   # opt-in solo

    def test_plan_order_and_opt_in(self):
        from bulk.finders import plan
        self.assertEqual([k for k, _ in plan(["action_windows", "speech", "chat_heat", "viewer_clips"])], ["chat_heat", "viewer_clips", "speech", "action_windows"])
        self.assertNotIn("action_windows", [k for k, _ in plan(["chat_heat", "laughs", "speech"])])


@unittest.skipUnless(HAVE_NP, "numpy")
class TestClipCalls(unittest.TestCase):
    def chat(self, calls_at=None, burst_at=None, n=600, seed=3):
        rnd = random.Random(seed); m = []
        for t in range(n):
            if rnd.random() < 0.9: m.append((t + rnd.random(), f"u{rnd.randint(0, 80)}", rnd.choice(["hi", "ok", "nice", "what game"])))
        if burst_at:
            for k in range(45): m.append((burst_at + rnd.random() * 6, f"fan{k}", rnd.choice(["OMG", "WTF", "no way"])))
        if calls_at:
            for k in range(5): m.append((calls_at + k * 1.5, f"clipper{k}", rnd.choice(["CLIP IT", "clip that", "clipped", "CLIP"])))
        m.append((100, "a", "watching a video clip of him")); m.append((101, "b", "eclipse soon"))
        return sorted(m)

    def test_clip_calls_alone_and_with_burst(self):
        from bulk.finders import chat_heat as CH
        out = CH.run(ctx(chat=lambda: self.chat(calls_at=400)), {})
        cc = [k for k in out["candidates"] if k["kind"] == "chat_clipcall"]
        self.assertEqual(len(cc), 1, out["candidates"]); self.assertTrue(385 <= cc[0]["peak_s"] <= 395, cc[0]); self.assertLessEqual(cc[0]["score"], 0.8)
        base = CH.run(ctx(chat=lambda: self.chat(burst_at=300)), {})["candidates"]
        both = CH.run(ctx(chat=lambda: self.chat(burst_at=300, calls_at=305)), {})["candidates"]
        b0 = max(base, key=lambda k: k["score"]); b1 = max(both, key=lambda k: k["score"])
        self.assertGreaterEqual(b1["score"], b0["score"]); self.assertEqual(b1["signals"]["chat_clip_calls"], 5.0)
        self.assertFalse(any(k["kind"] == "chat_clipcall" for k in both))
        off = CH.run(ctx(chat=lambda: self.chat(calls_at=400)), {"clip_calls": False})["candidates"]
        self.assertFalse(any(k["kind"] == "chat_clipcall" for k in off))

    def test_two_callers_is_not_a_run(self):
        from bulk.finders import chat_heat as CH
        m = self.chat() + [(400, "x1", "clip it"), (401, "x2", "clip that")]
        self.assertFalse(any(k["kind"] == "chat_clipcall" for k in CH.run(ctx(chat=lambda: sorted(m)), {})["candidates"]))


@unittest.skipUnless(HAVE_NP, "numpy")
class TestViewerClips(unittest.TestCase):
    def test_twitch_pages_and_range(self):
        from bulk.finders import viewer_clips as VC
        pages = [{"data": {"video": {"clips": {"edges": [{"cursor": "c1", "node": {"id": "a", "title": "crash", "videoOffsetSeconds": 5960, "durationSeconds": 30, "viewCount": 1000}}],
                                               "pageInfo": {"hasNextPage": True}}}}},
                 {"data": {"video": {"clips": {"edges": [{"cursor": "c2", "node": {"id": "b", "title": "far", "videoOffsetSeconds": 100, "durationSeconds": 20, "viewCount": 5}}],
                                               "pageInfo": {"hasNextPage": False}}}}}]
        seen = []
        def post(url, body, headers, timeout):
            seen.append(body["variables"]["after"]); self.assertIn("Client-ID", headers); return pages[len(seen) - 1]
        clips = VC.twitch_clips("123", dict(VC.DEFAULT), post=post)
        self.assertEqual(seen, [None, "c1"]); self.assertEqual(len(clips), 2)
        c = ctx(700.0); c.t0, c.t1, c.meta = 5400.0, 6100.0, {"platform": "twitch", "id": "123"}
        out = VC.run(c, {}, fetch=lambda m, cfg: clips)
        self.assertEqual(len(out["candidates"]), 1); k = out["candidates"][0]
        self.assertEqual((k["start_s"], k["end_s"], k["peak_s"]), (5960.0, 5990.0, 5975.0)); self.assertAlmostEqual(k["score"], 0.84, places=2)

    def test_kick_offsets_and_skips(self):
        from bulk.finders import viewer_clips as VC
        S = 1797431935.0
        import datetime as dt
        iso = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat().replace("+00:00", "Z")
        resp = {"clips": [{"id": "k1", "title": "w", "views": 10, "duration": 30, "created_at": iso(S + 2430), "livestream_id": 9},
                          {"id": "k2", "title": "old", "views": 99, "duration": 30, "created_at": iso(S - 86400), "livestream_id": 8}], "nextCursor": None}
        clips = VC.kick_clips("tjr", S, 4493, dict(VC.DEFAULT), get=lambda u, t: resp)
        self.assertEqual([(c["id"], c["start"]) for c in clips], [("k1", 2400.0)])
        self.assertIn("no viewer clips on platform", VC.run(ctx(), {})["info"]["skipped"])
        c = ctx(); c.meta = {"platform": "twitch", "id": "1"}
        def bad(m, cfg): raise OSError("network down")
        self.assertIn("unavailable", VC.run(c, {}, fetch=bad)["info"]["skipped"])
        self.assertIn("no viewer clips in range", VC.run(c, {}, fetch=lambda m, cfg: [])["info"]["skipped"])


@unittest.skipUnless(HAVE_NP, "numpy")
class TestTransientNoise(unittest.TestCase):
    def test_ding_scores_under_crash(self):
        from bulk.finders import audio_transient as AT
        sr = 16000; rs = np.random.RandomState(0); n = 300
        x = (rs.randn(sr * n) * 0.02).astype(np.float32); k = int(sr * 1.5); env = np.exp(-np.arange(k) / (0.5 * sr))
        x[sr * 100:sr * 100 + k] += (rs.randn(k) * 0.6 * env).astype(np.float32)                           # crash (broadband)
        t = np.arange(k) / sr
        x[sr * 200:sr * 200 + k] += (0.6 * 1.41 * env * (np.sin(2 * np.pi * 1320 * t) + 0.5 * np.sin(2 * np.pi * 2640 * t))).astype(np.float32)   # UI ding (tonal)
        p = wav(x)
        c = ctx(float(n)); c.audio_segments = lambda scope="all", around_s=30: [(0.0, p)]
        on = {round(k["peak_s"] / 100): k for k in AT.run(c, {"flatness": True})["candidates"]}
        off = {round(k["peak_s"] / 100): k for k in AT.run(c, {})["candidates"]}      # default: off
        self.assertIn(1, on); self.assertIn(2, on)
        self.assertGreater(on[1]["signals"]["noise_u"], 0.8); self.assertLess(on[2]["signals"]["noise_u"], 0.2)
        self.assertGreater(on[1]["score"] - on[2]["score"], off[1]["score"] - off[2]["score"] + 0.15)
        self.assertFalse(on[2]["signals"]["transient_strong"]); self.assertNotIn("noise_u", off[1]["signals"])
        os.remove(p)

    def test_flatness_values(self):
        from bulk.finders.audio_transient import flatness
        sr = 16000; rs = np.random.RandomState(2); t = np.arange(sr) / sr
        self.assertGreater(flatness(rs.randn(sr).astype(np.float32), sr, 0.0), 0.4)
        self.assertLess(flatness(np.sin(2 * np.pi * 1000 * t).astype(np.float32), sr, 0.0), 0.05)
        self.assertIsNone(flatness(np.zeros(100, np.float32), sr, 0.0))


@unittest.skipUnless(HAVE_NP, "numpy")
class TestBeatsBackend(unittest.TestCase):
    def test_fallback_to_numpy_without_torch(self):
        from bulk.finders import beats
        sr = 22050; n = sr * 20; x = np.zeros(n, np.float32)
        for b in np.arange(0.5, 20, 0.5): x[int(b * sr):int(b * sr) + 400] = 0.8                # 120 BPM clicks
        p = wav(x, sr)
        old = os.environ.get("UCL_BEATS"); os.environ["UCL_BEATS"] = "numpy"
        try: r = beats.analyse(p)
        finally:
            if old is None: os.environ.pop("UCL_BEATS", None)
            else: os.environ["UCL_BEATS"] = old
        self.assertEqual(r["backend"], "numpy"); self.assertAlmostEqual(r["tempo_bpm"], 120, delta=3)
        saved = beats._beat_this
        beats._beat_this = lambda x, sr: (_ for _ in ()).throw(ImportError("No module named 'torch'"))
        try: r2 = beats.analyse(p)
        finally: beats._beat_this = saved
        self.assertEqual(r2["backend"], "numpy"); self.assertIn("torch", r2.get("backend_note", ""))
        os.remove(p)

    def test_beat_this_grid_to_result(self):
        from bulk.finders import beats
        bts = np.arange(0.5, 20, 0.5); dbs = bts[::4]
        r = beats.from_grid(bts, dbs, None)
        self.assertAlmostEqual(r["tempo_bpm"], 120, delta=0.5); self.assertAlmostEqual(r["bar_s"], 2.0, delta=0.05)
        self.assertEqual(len(r["downbeats"]), len(dbs))


if __name__ == "__main__":
    unittest.main()
