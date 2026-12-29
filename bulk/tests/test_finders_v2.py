"""finders-v2: source adapters (parsers, routing, filters) and moment finders + combiner, offline (fixtures and synthetic
signals; no network). Finder tests need numpy (and cv2 / ffmpeg for the visual test); they skip without them."""
import json, math, os, random, shutil, subprocess, tempfile, unittest, wave
from datetime import datetime, timezone

from bulk.sources import base as B, youtube as YT, kick as KK, twitch as TW, adapter_for, Unsupported
from bulk.sources import KickVOD, TwitchVOD, YouTube, SocialPost, DriveSource, DirectFile

FX = os.path.join(os.path.dirname(__file__), "fixtures", "finders_v2")
try:
    import numpy as np
    HAVE_NP = True
except ImportError:
    HAVE_NP = False
try:
    import cv2  # noqa
    HAVE_CV = True
except ImportError:
    HAVE_CV = False
HAVE_FF = shutil.which("ffmpeg") is not None


def B_read(p):
    with open(p, encoding="utf-8") as f: return f.read()


class TestSourcesOffline(unittest.TestCase):
    def test_title_filter_gta6_not_gta5(self):
        f = {"must": ["GTA 6"], "not": ["GTA 5"]}
        self.assertTrue(B.title_ok("I Broke 100 Rules in GTA 6!", f))
        self.assertFalse(B.title_ok("GTA 5 Funny Moments", f))
        self.assertFalse(B.title_ok("GTA 60 fps test", f))            # word boundary: 60 is not 6
        self.assertFalse(B.title_ok("GTA 6 vs GTA 5 graphics", f))     # 'not' wins
        self.assertTrue(B.title_ok("gta   6 heist", f))                # case + spaces
        self.assertTrue(B.title_ok("GTA VI is here", dict(f, aliases={"GTA 6": ["GTA VI"]})))
        self.assertTrue(B.newer_ok("2026-12-15T17:00:00", {"newer_than": "2026-11-01"}))
        self.assertFalse(B.newer_ok("20261001", {"newer_than": "2026-11-01"}))

    def test_routing(self):
        cases = {"https://kick.com/tjr/videos/01a27f4a-c018-7da3-a0b4-58c509b40051": KickVOD, "https://www.twitch.tv/videos/2965996914": TwitchVOD,
                 "https://www.youtube.com/watch?v=7wL24osEYJ4": YouTube, "https://www.youtube.com/@FoltynGaming3": YouTube, "https://youtu.be/7wL24osEYJ4": YouTube,
                 "https://www.tiktok.com/@klfoltyn/video/1": SocialPost, "https://www.instagram.com/reel/x/": SocialPost, "https://x.com/a/status/1": SocialPost,
                 "https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUvWxYz": DriveSource, "https://example.com/a/clip.mp4?sig=1": DirectFile}
        for u, A in cases.items(): self.assertIs(adapter_for(u), A, u)
        with self.assertRaises(Unsupported): adapter_for("https://example.com/page.html")

    def test_youtube_watch_page_and_rss(self):
        wp = YT.parse_watch_page(B_read(os.path.join(FX, "watch_snippet.html")))
        self.assertEqual(wp["title"], "I Broke 100 Rules in GTA 6!")
        self.assertEqual(wp["playability"], "LOGIN_REQUIRED")
        self.assertEqual(len(wp["heatmap"]), 12); self.assertAlmostEqual(wp["duration"], 12 * 9.26, 2)
        items = YT.parse_rss(B_read(os.path.join(FX, "rss.xml")))
        keep = [i for i in items if B.title_ok(i.title, {"must": ["GTA 6"], "not": ["GTA 5"]})]
        self.assertEqual([i.id for i in keep], ["7wL24osEYJ4"])
        w = YT.json3_words(json.loads(B_read(os.path.join(FX, "captions.json3"))))
        self.assertEqual([x["w"] for x in w], ["oh", "my", "god", "no", "way"]); self.assertAlmostEqual(w[1]["s"], 1.4)
        self.assertTrue(all(a["e"] <= b["s"] + 1e-6 for a, b in zip(w, w[1:])))

    def test_kick_and_twitch_chat_parsers(self):
        t0 = datetime(2026, 12, 16, 14, 39, 0, tzinfo=timezone.utc)
        rows = KK.chat_page(json.loads(B_read(os.path.join(FX, "kick_chat_page.json"))), t0)
        self.assertEqual([(round(t, 1), u) for t, u, _x in rows], [(5.0, "alice"), (6.5, "bob"), (7.0, "Botrix")])
        tw = TW.chat_json(json.loads(B_read(os.path.join(FX, "twitch_chat.json"))))
        self.assertEqual(tw, [[10.5, "dave", "KEKW lol"], [12.0, "carol", "no way"]])

    def test_m3u8_parse_and_section_pick(self):
        txt = "#EXTM3U\n#EXT-X-MAP:URI=\"init-0.mp4\"\n" + "".join(f"#EXTINF:10.000,\n{i}.mp4\n" for i in range(10))
        init, segs = B.parse_m3u8(txt)
        self.assertEqual(init, "init-0.mp4"); self.assertEqual(len(segs), 10); self.assertEqual(segs[3], (30.0, 10.0, "3.mp4"))
        pick = [x for x in segs if x[0] + x[1] > 35 and x[0] < 52]
        self.assertEqual([u for _t, _d, u in pick], ["3.mp4", "4.mp4", "5.mp4"])
        self.assertEqual(B.hls_or_direct("/tmp/x.mp4", 1, 2, "/tmp"), ("/tmp/x.mp4", 1, 2))

    def test_ytdl_pick(self):
        from bulk.sources import ytdl
        fs = [{"format_id": "a1", "url": "u", "vcodec": "none", "acodec": "opus", "abr": 160}, {"format_id": "a2", "url": "u", "vcodec": "none", "acodec": "mp4a", "abr": 48},
              {"format_id": "v144", "url": "u", "vcodec": "avc1", "acodec": "none", "height": 144, "tbr": 80}, {"format_id": "v720", "url": "u", "vcodec": "avc1", "acodec": "mp4a", "height": 720, "tbr": 2000}]
        self.assertEqual(ytdl.pick(fs, "audio")["format_id"], "a2")
        self.assertEqual(ytdl.pick(fs, "proxy", height=144)["format_id"], "v144")
        self.assertEqual(ytdl.pick(fs, "span", height=720)["format_id"], "v720")


@unittest.skipUnless(HAVE_NP, "numpy missing")
class TestFinders(unittest.TestCase):
    def ctx(self, dur=600.0, **kw):
        from bulk.finders import Context
        class C(Context):
            def __init__(s): pass
        c = C(); c.t0, c.t1, c.dur, c.total, c.card, c.words, c.cuts, c.prior, c.fetch = 0.0, dur, dur, dur, {}, None, [], [], {}
        c.meta = {"id": "t", "platform": "file", "duration": dur}
        for k, v in kw.items(): setattr(c, k, v)
        return c

    def synth_chat(self, burst_at=300, spam_at=450, n=600, seed=1):
        rnd = random.Random(seed); msgs = []
        for t in range(n):                                   # background: ~1 msg/s from a pool of 80 users
            if rnd.random() < 0.9: msgs.append((t + rnd.random(), f"u{rnd.randint(0, 80)}", rnd.choice(["hi", "ok", "chart?", "nice"])))
        for k in range(45): msgs.append((burst_at + rnd.random() * 6, f"fan{k}", rnd.choice(["KEKW", "LMAOOO", "[emote:1:collectiblesGoldenKEKLEO]", "lol"])))
        for k in range(300): msgs.append((spam_at + k * 0.03, "spammer", "BUY BUY BUY"))           # one user flooding
        msgs.append((200, "Nightbot", "follow!")); msgs.append((201, "x", "!discord"))
        return sorted(msgs)

    def test_chat_heat_unique_not_spam(self):
        from bulk.finders import chat_heat
        msgs = self.synth_chat(); c = self.ctx(chat=lambda: msgs)
        out = chat_heat.run(c, {"lag_s": 6})
        peaks = [x["peak_s"] for x in out["candidates"]]
        self.assertTrue(any(285 <= p <= 300 for p in peaks), peaks)
        self.assertFalse(any(440 <= p <= 470 for p in peaks), peaks)      # the flood is one person
        top = max(out["candidates"], key=lambda x: x["score"]); self.assertEqual(top["kind"], "chat_laugh"); self.assertGreater(top["score"], 0.6)
        self.assertEqual(len(chat_heat.clean([(1, "Nightbot", "x"), (2, "a", "!cmd"), (3, "b", "ok")])), 1)

    def test_chat_heat_too_little(self):
        from bulk.finders import chat_heat
        out = chat_heat.run(self.ctx(chat=lambda: [(1, "a", "hi")]))
        self.assertEqual(out["candidates"], []); self.assertIn("too little chat", out["info"]["skipped"])

    def wav(self, x, sr=16000):
        p = tempfile.mktemp(suffix=".wav")
        with wave.open(p, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
        return p

    def test_audio_tags_with_stub_tagger(self):
        from bulk.finders import audio_tags as AT
        sr = 16000; x = np.zeros(sr * 60, np.float32); x[sr * 30:sr * 33] = 0.5        # 'laugh' 30-33 s
        class Ev:
            def __init__(s, n, p): s.name, s.prob = n, p
        class St:
            def accept_waveform(s, sr_, seg): s.e = float(np.abs(seg).mean())
        class T:
            def create_stream(s): return St()
            def compute(s, st): return [Ev("Laughter", min(0.9, st.e * 3)), Ev("Speech", 0.5)]
        cur = AT.tag_curves(x, sr, T())
        self.assertGreater(cur["laugh"][31], 0.5); self.assertLess(cur["laugh"][10], 0.05)
        p = self.wav(x)
        orig = AT.tagger; AT.tagger = lambda md, th=2: T()
        try:
            d = tempfile.mkdtemp(); open(os.path.join(d, "model.int8.onnx"), "w").close()
            out = AT.run(self.ctx(60.0, audio=lambda: p), {"model_dir": d, "kinds": ["laugh"]})
        finally: AT.tagger = orig
        c = out["candidates"]; self.assertEqual(len(c), 1); self.assertTrue(28 <= c[0]["peak_s"] <= 34); self.assertEqual(c[0]["kind"], "laugh")
        self.assertLessEqual(c[0]["start_s"], 30.5); self.assertGreaterEqual(c[0]["end_s"], 32.5)

    def test_speech_with_stub_transcriber(self):
        from bulk.finders import speech as SP
        sr = 16000; x = (np.random.RandomState(0).randn(sr * 40) * 0.01).astype(np.float32); x[sr * 20:sr * 22] *= 40     # shouted line at 20-22 s
        words = [{"w": "so", "s": 5.0, "e": 5.3}, {"w": "we", "s": 5.3, "e": 5.5}, {"w": "drive.", "s": 5.5, "e": 6.0},
                 {"w": "oh", "s": 20.0, "e": 20.3}, {"w": "my", "s": 20.3, "e": 20.6}, {"w": "god", "s": 20.6, "e": 21.0}, {"w": "no", "s": 21.0, "e": 21.3}, {"w": "way!", "s": 21.3, "e": 21.9}]
        p = self.wav(x); orig = SP.transcribe; SP.transcribe = lambda x_, sr_, c_, offset=0.0: [dict(w, s=w["s"] + offset, e=w["e"] + offset) for w in words]
        try:
            c = self.ctx(40.0, audio=lambda: p); out = SP.run(c, {})
        finally: SP.transcribe = orig
        self.assertEqual(len(out["candidates"]), 1); k = out["candidates"][0]
        self.assertAlmostEqual(k["peak_s"], 21.9, 1); self.assertIn("omg", k["why"]); self.assertGreater(k["score"], 0.6)
        self.assertEqual(len(c.words), len(words))
        self.assertEqual(len(SP.sentences(words)), 2)

    def test_replay_heat(self):
        from bulk.finders import replay_heat as RH
        hm = [{"start_time": i * 10, "end_time": i * 10 + 10, "value": v} for i, v in enumerate([0.9] + [0.2] * 40 + [0.95, 1.0] + [0.22] * 57)]
        out = RH.run(self.ctx(1000.0, heatmap=lambda: hm))
        c = out["candidates"]; self.assertEqual(len(c), 1, c)                # the first segment (start of video) is not a moment
        self.assertEqual((c[0]["start_s"], c[0]["end_s"]), (410.0, 430.0)); self.assertGreater(c[0]["score"], 0.7)
        flat = [{"start_time": i * 10, "end_time": i * 10 + 10, "value": 1.0 - 0.001 * (i % 3)} for i in range(100)]
        self.assertEqual(RH.run(self.ctx(1000.0, heatmap=lambda: flat))["candidates"], [])

    def test_beats_click_track(self):
        from bulk.finders import beats as BT
        sr = 22050; x = np.zeros(sr * 20, np.float32)
        for k in range(40):
            i = int(k * 0.5 * sr); x[i:i + 300] += np.hanning(300) * (1.0 if k % 4 == 0 else 0.6)
        p = self.wav(x, sr); r = BT.analyse(p)
        self.assertTrue(abs(r["tempo_bpm"] - 120) < 3 or abs(r["tempo_bpm"] - 60) < 2, r["tempo_bpm"])
        d = np.diff(r["beats"]); self.assertLess(abs(np.median(d) - 60 / r["tempo_bpm"]), 0.03)
        self.assertAlmostEqual(BT.snap_len(17.4, 2.0, 10, 20), 18.0)

    def test_whole_file(self):
        from bulk.finders import whole_file
        c = whole_file.run(self.ctx(25.0))["candidates"][0]; self.assertEqual((c["start_s"], c["end_s"]), (0.0, 25.0))

    @unittest.skipUnless(HAVE_CV and HAVE_FF, "cv2 / ffmpeg missing")
    def test_visual_scenic_synthetic(self):
        from bulk.finders import visual_scenic as VS
        d = tempfile.mkdtemp(); p = os.path.join(d, "v.mp4")
        # 0-12 s: a static frame (menu); 12-30 s: a smoothly moving colourful scene; a fixed white box (HUD) all along
        fc = ("[0:v]split=2[a][b];[a]trim=end_frame=1,loop=loop=47:size=1,setpts=N/4/TB,crop=256:144:0:0[st];"
              "[b]trim=start=12:end=30,setpts=PTS-STARTPTS,crop=256:144:'mod(t*40,256)':0[mv];"
              "[st][mv]concat=n=2:v=1,drawbox=x=200:y=8:w=40:h=24:color=white:t=2,format=yuv420p[o]")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=512x144:rate=4:duration=30", "-filter_complex", fc, "-map", "[o]",
                        "-c:v", "libx264", "-preset", "ultrafast", p], check=True)
        out = VS.run(self.ctx(30.0, proxy=lambda fps=4: p), {"min_run_s": 4, "thr": 0.45})
        c = out["candidates"]; self.assertTrue(c, out["info"])
        self.assertTrue(all(x["start_s"] >= 10 for x in c), [(x["start_s"], x["end_s"]) for x in c])
        self.assertTrue(any(b[0] > 0.6 and b[1] < 0.4 for b in out["info"]["overlay"]["boxes"]), out["info"]["overlay"])

    def test_combiner_edges_fusion_bar_dedupe(self):
        from bulk.finders.combine import combine
        from bulk.finders.common import cand
        cs = [cand("chat_heat", "chat_laugh", 300, 0.7, 298, 315), cand("audio_tags", "laugh", 303, 0.6, 302, 306),
              cand("speech", "punchline", 302, 0.5, 300, 302.5), cand("chat_heat", "chat_shock", 800, 0.55, 800, 810),
              cand("audio_tags", "scream", 1200, 0.8, 1199, 1201), cand("chat_heat", "chat_hype", 1205, 0.5, 1205, 1215)]
        words = [{"w": "ok", "s": 280.0, "e": 280.4}, {"w": "so.", "s": 280.5, "e": 281.0}, {"w": "watch", "s": 287.6, "e": 288.0}, {"w": "this", "s": 288.0, "e": 288.4},
                 {"w": "haha.", "s": 309.0, "e": 312.5}]
        keep, drop = combine(cs, "kick:x", 3600, {"length": {"min_s": 10, "max_s": 70, "lead_in_s": 14, "reaction_s": 7}}, words)
        self.assertEqual(len(keep), 2)
        m = keep[0]; self.assertEqual(m["finders"], ["audio_tags", "chat_heat", "speech"])
        self.assertGreater(m["score"], 0.7); self.assertEqual(m["peak_s"], 303)                 # anchored on the audio (time-precise)
        self.assertGreaterEqual(m["peak_s"] - m["start_s"], 14); self.assertGreaterEqual(m["end_s"] - m["peak_s"], 7)
        self.assertEqual(m["start_s"], 287.3)                                      # moved earlier to a sentence start, 0.3 s pre-roll
        self.assertTrue(10 <= m["end_s"] - m["start_s"] <= 70)
        self.assertTrue(any(d["peak_s"] == 800 and d["dropped"] == "below quality bar" for d in drop))
        for k in ("source_id", "start_s", "end_s", "peak_s", "score", "signals", "why"): self.assertIn(k, m)
        keep2, _ = combine(cs, "kick:x", 3600, {"length": {"fixed_s": 15, "lead_in_s": 14, "reaction_s": 7}}, None)
        self.assertTrue(all(abs((k["end_s"] - k["start_s"]) - 15) < 0.01 for k in keep2))
        keep3, _ = combine([cand("chat_heat", "burst", 50, 0.3)], "x", 100); self.assertEqual(keep3, [])          # zero is a valid answer

    def test_combiner_scenic_and_bars(self):
        from bulk.finders.combine import combine
        from bulk.finders.common import cand
        cs = [cand("visual_scenic", "scenic", 110, 0.8, 100, 140), cand("visual_scenic", "scenic", 205, 0.7, 200, 206)]
        keep, drop = combine(cs, "x", 600, {"length": {"min_s": 8, "max_s": 20}}, bar_s=2.0)
        self.assertEqual(len(keep), 1); self.assertLessEqual(keep[0]["end_s"] - keep[0]["start_s"], 20)
        self.assertAlmostEqual((keep[0]["end_s"] - keep[0]["start_s"]) % 2.0, 0.0, 6)
        self.assertEqual(drop[0]["dropped"], "shorter than the card's min length")

    def test_audio_windows_around(self):
        from bulk.finders import Context
        from bulk.finders.common import cand
        ctx = Context(None, tempfile.mkdtemp(), 0, 3600, files={"duration": 3600})
        ctx.prior = [cand("chat_heat", "x", 100, .5), cand("chat_heat", "x", 140, .5), cand("chat_heat", "x", 3590, .5)]
        self.assertEqual(ctx._windows(30, 5), [(70, 185), (3560, 3600)])                       # 1.5 x around after
        ctx.prior = [cand("chat_heat", "x", 300, .5, 300, 330)]                                   # a burst that runs on: window follows its end
        self.assertEqual(ctx._windows(30, 5), [(270, 375)])

    def test_chat_laugh_density(self):
        """A chat that keeps its volume but switches to laughing (many different people) is a chat_laugh candidate."""
        from bulk.finders import chat_heat
        rnd = random.Random(3); msgs = []
        for t in range(900):
            for _ in range(3): msgs.append((t + rnd.random(), f"u{rnd.randint(0, 300)}", rnd.choice(["hi", "ok", "chart?", "nice", "what", "true"])))
        for k in range(14): msgs.append((600 + rnd.random() * 8, f"u{rnd.randint(0, 300)}", rnd.choice(["KEKW", "LMAOOO", "[emote:9:collectiblesGoldenKEKLEO]"])))
        out = chat_heat.run(self.ctx(900.0, chat=lambda: sorted(msgs)), {"lag_s": 6})
        lc = [x for x in out["candidates"] if x["signals"].get("chat_mode") == "laugh_density"]
        self.assertTrue(any(585 <= x["peak_s"] <= 602 for x in lc), [(x["peak_s"], x["why"]) for x in out["candidates"]])
        self.assertIn("chat_laugh", out["series"])

    def test_speech_agreement_and_strong_phrase(self):
        from bulk.finders.combine import combine
        from bulk.finders.common import cand
        L = {"length": {"min_s": 10, "max_s": 70, "lead_in_s": 14, "reaction_s": 7}}
        agree = cand("speech", "punchline", 500, 0.7, 498, 500, speech_cue=0.4, speech_loud_db=3, speech_agree=0.4, speech_agree_src="chat_laugh")
        alone = cand("speech", "punchline", 900, 0.7, 898, 900, speech_cue=0.4, speech_loud_db=3, speech_agree=0.0)
        strong = cand("speech", "punchline", 1300, 0.85, 1298, 1300, speech_cue=1.4, speech_loud_db=9, speech_agree=0.0)
        strong_quiet = cand("speech", "punchline", 1700, 0.85, 1698, 1700, speech_cue=1.4, speech_loud_db=2, speech_agree=0.0)
        keep, drop = combine([agree, alone, strong, strong_quiet], "x", 3600, L)
        self.assertEqual(sorted(k["peak_s"] for k in keep), [500, 1300])
        self.assertEqual({k["peak_s"]: k["speech_pass"] for k in keep}[500], "speech + chat_laugh agree")
        self.assertTrue(all(d["dropped"] == "below quality bar" for d in drop if d["peak_s"] in (900, 1700)))

    def test_speech_finder_reads_agreement(self):
        from bulk.finders import speech as SP
        sr = 16000; x = (np.random.RandomState(1).randn(sr * 40) * 0.01).astype(np.float32)
        words = [{"w": "show", "s": 20.0, "e": 20.3}, {"w": "some", "s": 20.3, "e": 20.6}, {"w": "cheeks?", "s": 20.6, "e": 21.0}]
        ser = [0.0] * 41
        for i in range(23, 30): ser[i] = 0.5                       # chat laughs 2-9 s after the line
        p = self.wav(x); orig = SP.transcribe; SP.transcribe = lambda x_, sr_, c_, offset=0.0: [dict(w, s=w["s"] + offset, e=w["e"] + offset) for w in words]
        try:
            out = SP.run(self.ctx(40.0, audio=lambda: p, series={"chat_laugh": ser}), {"thr": 0.1})
            out0 = SP.run(self.ctx(40.0, audio=lambda: p, series={}), {"thr": 0.1})
        finally: SP.transcribe = orig
        self.assertEqual(len(out["candidates"]), 1); self.assertGreaterEqual(out["candidates"][0]["signals"]["speech_agree"], 0.5)
        self.assertEqual(out0["candidates"], [])                    # no cue, no reaction: not a candidate

    def test_banned_topic_flag(self):
        from bulk.finders.combine import combine
        from bulk.finders.common import cand
        cs = [cand("chat_heat", "chat_hype", 300, 0.8, 300, 310), cand("chat_heat", "chat_laugh", 900, 0.8, 900, 910)]
        words = [{"w": "hit", "s": 295.0, "e": 295.3}, {"w": "roulette", "s": 295.3, "e": 296.0}, {"w": "again!", "s": 296.0, "e": 296.5}]
        chat = [(905.0 + i, f"v{i}", "STAKE code pls") for i in range(4)]
        keep, drop = combine(cs, "x", 3600, {}, words, chat=chat)
        self.assertEqual(len(keep), 2); self.assertIn("gambling", keep[0]["flags"])            # flagged, kept: card bans nothing
        keep, drop = combine(cs, "x", 3600, {"rules": {"banned_topics": ["Gambling"]}}, words, chat=chat)
        self.assertEqual(keep, []); self.assertTrue(all(d["dropped"].startswith("card bans gambling") for d in drop))
        keep, drop = combine(cs[:1], "x", 3600, {"brand": {"ban_logos": ["roulette"]}}, words)
        self.assertEqual(keep, []); self.assertIn("brand:roulette", drop[0]["dropped"])

    def test_run_all_offline_with_files(self):
        from bulk.finders import Context, run_all, plan
        self.assertEqual(plan(["laughs", "screams", "chat_heat", "speech"]),
                         [("chat_heat", {}), ("audio_tags", {"kinds": ["laugh", "scream"]}), ("speech", {})])
        d = tempfile.mkdtemp(); p = os.path.join(d, "chat.json")
        json.dump({"messages": [[t + 1000, u, x] for t, u, x in self.synth_chat()]}, open(p, "w"))
        ctx = Context(None, d, 1000, 1600, card={}, files={"chat": p, "duration": 3600})
        moments, dropped, cands, series, rep = run_all(ctx, ["chat_heat"])
        self.assertTrue(any(1280 <= m["peak_s"] <= 1300 for m in moments), [m["peak_s"] for m in moments])
        self.assertIn("cpu_s_per_source_hour", rep["finders"]["chat_heat"])


@unittest.skipUnless(HAVE_NP, "numpy")
class TestMergeTransientCam(unittest.TestCase):
    L = {"length": {"min_s": 10, "max_s": 70, "lead_in_s": 14, "reaction_s": 7}}

    def rows(self):
        from bulk.finders.common import cand
        # the Kai shape: a chat burst (setup + first laugh), then two lines the chat laughs at, edges touching
        return [cand("chat_heat", "chat_laugh", 545, 0.95, 540, 566, chat_unique=104),
                cand("speech", "punchline", 573, 0.75, 571, 573, speech_cue=0.4, speech_loud_db=10, speech_agree=1.0, speech_agree_src="chat_heat"),
                cand("speech", "punchline", 597, 0.7, 592, 597, speech_cue=1.4, speech_loud_db=9, speech_agree=0.5, speech_agree_src="chat_laugh")]

    def test_merge_adjacent_one_clip_with_setup(self):
        from bulk.finders.combine import combine
        keep, drop = combine(self.rows(), "x", 3600, self.L)
        self.assertEqual(len(keep), 1, [(k["start_s"], k["end_s"]) for k in keep])
        m = keep[0]
        self.assertLessEqual(m["start_s"], 531.0)                         # the setup of the first stays
        self.assertGreaterEqual(m["end_s"], 597 + 3)                      # reaction after the last line stays
        self.assertLessEqual(m["end_s"] - m["start_s"], 70.0 + 1e-6)     # card max
        self.assertEqual(len(m["merged_from"]), 3); self.assertEqual(m["edges"]["merged"], 3)
        self.assertEqual(m["score"], max(r["score"] for r in m["merged_from"]))          # merging never inflates
        self.assertEqual(sum(1 for d in drop if d["dropped"].startswith("merged into")), 3)
        keep0, _ = combine(self.rows(), "x", 3600, self.L, cfg={"merge": False})
        self.assertGreaterEqual(len(keep0), 2)                           # without the merge the moment is split

    def test_merge_needs_shared_support_and_small_gap(self):
        from bulk.finders.combine import combine, merge_adjacent, support_channels, DEFAULT, card_length
        from bulk.finders.common import cand
        a = cand("chat_heat", "chat_laugh", 300, 0.9, 296, 306)
        b = cand("audio_tags", "scream", 330, 0.9, 329, 331)             # audio only: no shared support with a chat-only moment
        keep, _ = combine([a, b], "x", 3600, self.L)
        self.assertEqual(len(keep), 2)
        r1 = {"finders": ["chat_heat"], "signals": {}, "start_s": 100.0, "end_s": 130.0, "peak_s": 115.0, "score": 0.9, "kind": "k", "why": "a", "edges": {}}
        r2 = dict(r1, start_s=134.0, end_s=160.0, peak_s=150.0, why="b")    # gap 4 s > 3 s
        self.assertEqual(len(merge_adjacent([r1, r2], card_length(self.L), dict(DEFAULT))), 2)
        r3 = dict(r2, start_s=132.5)                                       # gap 2.5 s
        self.assertEqual(len(merge_adjacent([r1, r3], card_length(self.L), dict(DEFAULT))), 1)
        r4 = dict(r1, start_s=131.0, end_s=200.0, peak_s=195.0)            # union 100-200: peaks 115 / 195 cannot fit 70 s
        self.assertEqual(len(merge_adjacent([r1, r4], card_length(self.L), dict(DEFAULT))), 2)
        self.assertEqual(support_channels({"finders": ["speech"], "signals": {"speech_loud_db": 20}}, DEFAULT), set())   # loud alone is no support
        self.assertEqual(support_channels({"finders": ["speech"], "signals": {"speech_agree": 0.5, "speech_agree_src": "tag_laugh"}}, DEFAULT), {"audio"})

    def test_merge_does_not_pull_in_a_banned_topic(self):
        from bulk.finders.combine import combine
        from bulk.finders.common import cand
        cs = [cand("chat_heat", "chat_laugh", 300, 0.9, 296, 306), cand("chat_heat", "chat_laugh", 330, 0.9, 322, 334)]
        words = [{"w": "casino", "s": 324.0, "e": 324.5}]
        keep, _ = combine(cs, "x", 3600, dict(self.L, rules={"banned_topics": ["gambling"]}), words)
        self.assertTrue(all("casino" not in (k.get("text") or "") for k in keep))
        self.assertTrue(all(not k.get("merged_from") for k in keep))

    def wav(self, x, sr=16000):
        p = tempfile.mktemp(suffix=".wav")
        with wave.open(p, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
        return p

    def test_audio_transient_hit_not_music_not_unmute(self):
        from bulk.finders import audio_transient as AT
        sr = 16000; rs = np.random.RandomState(0); n = 300
        x = (rs.randn(sr * n) * 0.02).astype(np.float32)                          # calm bed
        k = int(sr * 1.5); x[sr * 150:sr * 150 + k] += (rs.randn(k) * 0.6 * np.exp(-np.arange(k) / (0.5 * sr))).astype(np.float32)   # crash: hit that rings 1.5 s
        t = np.arange(sr * 40) / sr
        x[sr * 200:sr * 240] += (0.15 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)        # steady loud tone: no hit after its onset
        x[sr * 60:sr * 70] = 0.0; x[sr * 70:int(sr * 70.4)] += (rs.randn(int(sr * 0.4)) * 0.02).astype(np.float32)   # silence -> bed again
        p = self.wav(x)
        class C: pass
        c = C(); c.t0, c.dur, c.prior = 0.0, float(n), []
        c.audio_segments = lambda scope="all", around_s=30: [(0.0, p)]
        out = AT.run(c, {})
        pk = [(k["peak_s"], k["score"]) for k in out["candidates"]]
        self.assertTrue(any(149 <= q <= 151.5 for q, _s in pk), pk)
        self.assertFalse(any(66 <= q <= 72 for q, _s in pk), pk)                # sound back after silence is no hit
        self.assertFalse(any(203 <= q <= 240 for q, _s in pk), pk)              # the steady tone after its onset is no hit
        hit = next(k for k in out["candidates"] if 149 <= k["peak_s"] <= 151.5)
        self.assertGreaterEqual(hit["signals"]["step_db"], 6); self.assertIn("audio_impact", out["series"])

    def test_transient_weight_and_solo(self):
        from bulk.finders.combine import combine
        from bulk.finders.common import cand
        weak = cand("audio_transient", "impact", 100, 0.8, 99, 101, transient_solo=False)
        strong = cand("audio_transient", "impact", 400, 0.95, 399, 401, transient_solo=True)
        keep, drop = combine([weak, strong], "x", 3600, self.L)
        self.assertEqual([k["peak_s"] for k in keep], [400]); self.assertTrue(keep[0].get("transient_pass"))
        # a hit lifts a moment other finders agree on
        sp = cand("speech", "punchline", 405, 0.7, 403, 405, speech_cue=1.0, speech_loud_db=8, speech_agree=0.0)
        k1, _ = combine([sp], "x", 3600, self.L); k2, _ = combine([sp, weak | {"peak_s": 402.0, "start_s": 401.0, "end_s": 403.0}], "x", 3600, self.L)
        self.assertEqual(k1, []); self.assertEqual(len(k2), 1)

    @unittest.skipUnless(HAVE_CV, "cv2")
    def test_cam_border_synthetic(self):
        import sys
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        from framing import cam_border as CB
        rs = np.random.RandomState(0); W, H = 640, 360; cam = (0, 200, 180, 300)
        room = (rs.rand(cam[3] - cam[1], cam[2] - cam[0], 3) * 60 + 100).astype(np.uint8)
        room[:, 40] = 255                                                          # a still door frame INSIDE the cam
        frames, faces = [], []
        for i in range(20):
            f = (rs.rand(H, W, 3) * 255).astype(np.uint8)                           # changing game
            f[cam[1]:cam[3], cam[0]:cam[2]] = room
            f[cam[1], cam[0]:cam[2]] = 255; f[cam[1]:cam[3], cam[2] - 1] = 255     # cam border (top, right)
            frames.append(f); dx = i % 3
            faces.append([(80 + dx, 225, 110 + dx, 262, 0.95)] + ([(400, 50, 470, 130, 0.9)] if i == 3 else []))   # one game face once
        r = CB.detect_cam(frames, faces)
        self.assertGreater(CB.iou(r["box"], cam), 0.85, r)
        self.assertEqual(r["sides"]["left"], "flush"); self.assertEqual(r["sides"]["right"], "border")
        self.assertIsNone(CB.detect_cam(frames, [[] for _ in frames])["box"])


@unittest.skipUnless(HAVE_NP, "numpy")
class TestVoiceGate(unittest.TestCase):
    """voice_gate with a fake speaker model: embeddings are chosen per time span (streamer = e1, game = e2)."""
    def setUp(self):
        from bulk.finders import voice_gate as VG
        self.VG = VG; self._orig = (VG.extractor, VG.embed, VG.model_path, VG._audio_reader)
        e1 = np.zeros(8); e1[0] = 1.0; e2 = np.zeros(8); e2[1] = 1.0; self.e1, self.e2 = e1, e2
        self.game = [(60, 75), (270, 280), (300, 320)]                        # cutscene seconds: other voices / crowd
        def emb(E, x, sr, a, b, min_s=1.0):
            m = (a + b) / 2
            v = (self.e2 if any(g0 <= m <= g1 for g0, g1 in self.game) else self.e1) + np.random.RandomState(int(m * 10)).randn(8) * 0.05
            return v / np.linalg.norm(v)
        VG.extractor = lambda p, t=1: object(); VG.embed = emb; VG.model_path = lambda c: "/fake/model.onnx"
        VG._audio_reader = lambda ctx: (lambda a, b: (np.zeros(16000 * 700, np.float32), 16000, 0.0))

    def tearDown(self):
        self.VG.extractor, self.VG.embed, self.VG.model_path, self.VG._audio_reader = self._orig

    def ctx(self, words, series=None):
        class C: pass
        c = C(); c.t0, c.dur, c.words, c.series, c.files, c.prior = 0.0, 700.0, words, series or {}, {}, []
        return c

    @staticmethod
    def words():
        w = []
        for t in list(range(5, 700, 40)) + [61, 64, 67, 70, 262, 302, 306, 310, 314]:   # streamer all stream long; game lines in two scenes
            w += [{"w": "hey", "s": t, "e": t + 0.6}, {"w": "there.", "s": t + 0.6, "e": t + 1.6}]
        return sorted(w, key=lambda q: q["s"])

    def test_enroll_picks_the_cluster_spread_over_most_minutes(self):
        rs = np.random.RandomState(0)
        def u(v): v = v + rs.randn(8) * 0.05; return v / np.linalg.norm(v)
        segs = [{"s": t, "e": t + 1.5, "emb": u(self.e1)} for t in range(0, 600, 60)]                 # 10 x 1.5 s over 10 minutes
        segs += [{"s": 300 + i * 3, "e": 300 + i * 3 + 2.8, "emb": u(self.e2)} for i in range(15)]     # 15 x 2.8 s in one scene (more seconds)
        cen, info = self.VG.enroll(segs, dict(self.VG.DEFAULT))
        self.assertGreater(float(cen @ self.e1), 0.9, info); self.assertEqual(info["top"][0]["n"], 10)
        cen, info = self.VG.enroll(segs[:2], dict(self.VG.DEFAULT))
        self.assertIsNone(cen); self.assertIn("skipped", info)

    def test_apply_gates_game_lines_and_laughs_not_screams(self):
        from bulk.finders.common import cand
        ser = [0.0] * 701
        for i in range(272, 276): ser[i] = 0.6                                # game crowd laughter right after a line
        cs = [cand("speech", "punchline", 71.6, 0.8, 70, 71.6, speech_cue=1.0, speech_loud_db=8, speech_agree=0.0),   # game line
              cand("speech", "punchline", 126.6, 0.8, 125, 126.6, speech_cue=1.0, speech_loud_db=8, speech_agree=0.0),  # streamer line
              cand("speech", "punchline", 263.6, 0.7, 262, 263.6, speech_cue=0.4, speech_loud_db=8, speech_agree=1.0, speech_agree_src="tag_laugh"),
              cand("audio_tags", "laugh", 274, 0.8, 272, 276, tag_laugh=0.6), cand("audio_tags", "laugh", 400, 0.8, 399, 402, tag_laugh=0.6),
              cand("audio_tags", "scream", 305, 0.7, 304, 307, tag_scream=0.5), cand("audio_transient", "impact", 310, 0.9, 309, 311)]
        before = [x["score"] for x in cs]
        info = self.VG.apply(self.ctx(self.words(), {"tag_laugh": ser}), cs, {})
        s = {(x["finder"], x["kind"], x["peak_s"]): x for x in cs}
        self.assertLess(s[("speech", "punchline", 71.6)]["score"], 0.25, info)              # game line -> floor
        self.assertEqual(s[("speech", "punchline", 126.6)]["score"], 0.8)                  # streamer line unchanged
        self.assertLess(s[("audio_tags", "laugh", 274)]["score"], 0.2)                     # crowd laughter in a cutscene
        self.assertEqual(s[("audio_tags", "laugh", 400)]["score"], 0.8)                    # streamer laughing
        self.assertEqual(s[("audio_tags", "scream", 305)]["score"], before[5])             # screams are not gated
        self.assertEqual(s[("audio_transient", "impact", 310)]["score"], before[6])        # sound hits are not gated
        sp = s[("speech", "punchline", 263.6)]["signals"]                                  # streamer line 'agreed' by game laughter
        self.assertLess(sp["speech_agree"], 0.25); self.assertEqual(sp["speech_agree_gated_from"], 1.0)
        self.assertEqual(info["gated"]["tags"], 2); self.assertIn("voice_p", s[("speech", "punchline", 71.6)]["signals"])

    def test_apply_skips_without_model_or_words(self):
        from bulk.finders.common import cand
        cs = [cand("speech", "punchline", 71.6, 0.8, 70, 71.6)]
        self.VG.model_path = lambda c: None
        self.assertIn("no speaker model", self.VG.apply(self.ctx(self.words()), cs, {})["skipped"]); self.assertEqual(cs[0]["score"], 0.8)
        self.VG.model_path = lambda c: "/fake/model.onnx"
        self.assertIn("no timed words", self.VG.apply(self.ctx([]), cs, {})["skipped"])
        self.assertEqual(self.VG.apply(self.ctx(self.words()), cs, {"on": False}), {"skipped": "off"}); self.assertEqual(cs[0]["score"], 0.8)


if __name__ == "__main__":
    unittest.main()
