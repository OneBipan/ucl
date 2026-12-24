"""bulk/moments: moment-first ingest, offline (fixtures + a synthetic 1 h source; no network, stdlib only)."""
import hashlib, io, json, math, os, re, shutil, sys, tempfile, unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timezone

from bulk import signals as SG, spec as SP, util as U
from bulk.moments import SIGNALS, series as SE, score as SC, fetchplan as FP, collect as CO
from bulk.moments import __main__ as CLI

FX = os.path.join(os.path.dirname(__file__), "fixtures", "moments")
DUR = 3600.0
PEAKS = (1205, 2500)           # planted moments (heatmap + comments + chat + clips agree)


def synth_inputs(d, chat=True, clips=True, captions=True):
    os.makedirs(d, exist_ok=True)
    hm = []
    for i in range(100):                       # 36 s heat segments, two hot ones
        a = i * 36; v = 0.15 + 0.05 * math.sin(i)
        if a <= PEAKS[0] < a + 36: v = 1.0
        if a <= PEAKS[1] < a + 36: v = 0.8
        hm.append({"start_time": a, "end_time": a + 36, "value": round(v, 3)})
    desc = "Stream timeline\n0:00 intro\n10:00 news\n30:00 reacts\n\nbest part at 41:40 and 1:99 is not a time"
    comments = [{"text": "20:05 lmaooo", "like_count": 300}, {"text": "the 20:07 moment", "like_count": 12},
                {"text": "41:41 no way", "like_count": 40}, {"text": "first", "like_count": 0}, {"text": "99:99 broken", "like_count": 1}]
    info = {"duration": DUR, "platform": "youtube", "heatmap": hm, "chapters": [{"start_time": 0, "end_time": 600, "title": "intro"},
            {"start_time": 600, "end_time": 1800, "title": "news"}, {"start_time": 1800, "end_time": DUR, "title": "reacts"}],
            "description": desc, "comments": comments}
    U.dump_json(info, os.path.join(d, "info.json"))
    if chat:
        msgs = [[t + 0.5, "hello"] for t in range(0, int(DUR), 7)]
        for p in PEAKS: msgs += [[p + 3 + k * 0.1, "KEKW"] for k in range(60)]
        U.dump_json(sorted(msgs), os.path.join(d, "chat.json"))
    if clips: U.dump_json([[PEAKS[0] - 20, PEAKS[0] + 10, 900], [PEAKS[1] - 15, PEAKS[1] + 12, 50]], os.path.join(d, "clip_spans.json"))
    if captions:
        words, t = [], 0.0
        while t < DUR:
            near = any(p - 8 <= t <= p + 4 for p in PEAKS)
            for w in (["oh", "my", "god", "no", "way!"] if near else ["so", "we", "talk", "about", "stuff."]):
                words.append({"w": w, "s": round(t, 2), "e": round(t + 0.3, 2)}); t += 0.4
            t += 0.6
        U.dump_json(words, os.path.join(d, "words.json"))
    return d


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.inp = synth_inputs(os.path.join(self.tmp, "in"))

    def tearDown(self): shutil.rmtree(self.tmp, ignore_errors=True)

    def spec(self, ov="", campaign="tjr"): return SP.resolve(campaign, None, ov)

    # ---------------- registry / spec
    def test_signal_list_matches_spec_and_builders(self):
        S = SP.resolve("_default", None)
        self.assertEqual(set(SIGNALS), set(SE.BUILDERS))
        self.assertEqual(set(SIGNALS), {k for k, v in S["moments"]["signals"].items() if isinstance(v, dict)})
        self.assertFalse(S["moments"]["enabled"])                         # off by default
        self.assertFalse(S["moments"]["signals"]["audio_energy"]["enabled"])
        self.assertTrue(self.spec()["moments"]["enabled"])                # TJR via type react_facecam_screen

    # ---------------- parsers (bulk.signals split, captions, timestamps)
    def test_platform_parsers(self):
        with open(os.path.join(FX, "yt_chat.jsonl")) as f: m = SG.youtube_chat_lines(f)
        self.assertEqual(m, [(12.5, "LMAO :UCkszU:")])
        t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
        k = SG.kick_chat_messages(U.load_json(os.path.join(FX, "kick_chat.json")), t0)
        self.assertEqual([(round(a, 1), b) for a, b in k], [(5.0, "KEKW"), (6.5, "")])
        seen = set(); sp = SG.twitch_clip_spans(U.load_json(os.path.join(FX, "twitch_edges.json")), "555", seen)
        self.assertEqual(sp, [(100.0, 130.0, 120)]); self.assertEqual(seen, {"One"})
        kc, stop = SG.kick_clip_spans(U.load_json(os.path.join(FX, "kick_clips.json"))["clips"], t0, 7200)
        self.assertEqual(kc[0], (1170.0, 1200.0, 50)); self.assertTrue(stop); self.assertEqual(len(kc), 1)   # 12:30 is > dur + 120

    def test_vtt_rolling_and_plain(self):
        with open(os.path.join(FX, "yt_auto.vtt")) as f: w = SE.parse_vtt(f.read())
        self.assertEqual([x["w"] for x in w], ["oh", "my", "god", "no", "way", "bro", "Plain", "cue", "&", "two", "words"])
        self.assertEqual((w[1]["s"], w[3]["s"]), (1.4, 3.01))
        self.assertTrue(all(x["e"] > x["s"] for x in w))

    def test_json3(self):
        w = SE.parse_json3(U.load_json(os.path.join(FX, "captions.json3")))
        self.assertEqual([x["w"] for x in w], ["let's", "go", "clip", "that", "now"])
        self.assertEqual((w[0]["s"], w[1]["s"]), (1.0, 1.5))

    def test_timestamps(self):
        self.assertEqual(U.parse_ts("1:02:03"), 3723); self.assertEqual(U.parse_ts("20:05"), 1205); self.assertIsNone(U.parse_ts("1:99"))
        self.assertEqual(U.find_ts("at 41:40 and 1:99, 12:30:15"), [2500, 45015])
        chap, loose = SE.description_chapters("0:00 intro\n10:00 news\n30:00 reacts\nbest part at 41:40")
        self.assertEqual([t for t, _ in chap], [0, 600, 1800]); self.assertEqual(loose, [2500])
        chap, loose = SE.description_chapters("5:00 a\n10:00 b")      # no 0:00 / < 3 lines: not chapters, loose stamps
        self.assertEqual(chap, []); self.assertEqual(sorted(loose), [300, 600])
        pts = SE.comment_points([{"text": "20:05 and 20:05 again", "like_count": 99}, {"text": "2:00:00"}], 3600)
        self.assertEqual(len(pts), 1); self.assertAlmostEqual(pts[0][1], 2.0)

    def test_pcm_db_and_audio_format(self):
        import array
        a = array.array("h", [0] * 8000 + [16384, -16384] * 4000); db = CO.pcm_db(a.tobytes())
        self.assertEqual(db[0], -90.0); self.assertAlmostEqual(db[1], -6.02, places=1)
        fm = [{"vcodec": "avc1", "acodec": "mp4a", "url": "v", "tbr": 900}, {"vcodec": "none", "acodec": "opus", "abr": 160, "url": "a1"},
              {"vcodec": "none", "acodec": "opus", "abr": 48, "url": "a2"}]
        self.assertEqual(CO.pick_audio_format(fm, 64)[0]["url"], "a2")
        self.assertIsNone(CO.pick_audio_format(fm[:1], 64)[0])                       # video only, fallback off
        self.assertEqual(CO.pick_audio_format(fm[:1], 64, allow_video=True)[0]["url"], "v")

    # ---------------- series + score
    def test_series_each_signal(self):
        S = self.spec("moments.signals.audio_energy.enabled=false")
        I = SE.load_inputs(self.inp); ser, why, off = SE.build_all(I, DUR, S["moments"], S)
        self.assertEqual(set(ser), {"viewer_clips", "youtube_heatmap", "chat_velocity", "comment_timestamps", "chapters", "transcript_keywords"})
        self.assertEqual(off, ["audio_energy"])
        for k, s in ser.items():
            self.assertEqual(len(s), int(DUR) + 1, k); self.assertTrue(all(0 <= x <= 1 for x in s), k)
        for k in ("youtube_heatmap", "comment_timestamps", "viewer_clips", "chat_velocity", "transcript_keywords"):
            self.assertGreater(max(ser[k][PEAKS[0] - 8:PEAKS[0] + 9]), 0.5, k)
        self.assertGreater(ser["chapters"][600], 0.9); self.assertEqual(ser["chapters"][0], 0.0)
        self.assertLess(max(ser["youtube_heatmap"][100:900]), 0.05)

    def test_missing_inputs_are_skipped_not_errors(self):
        d = synth_inputs(os.path.join(self.tmp, "bare"), chat=False, clips=False, captions=False)
        S = self.spec(); I = SE.load_inputs(d); ser, why, off = SE.build_all(I, DUR, S["moments"], S)
        self.assertNotIn("chat_velocity", ser); self.assertIn("chat", why["chat_velocity"])
        self.assertNotIn("transcript_keywords", ser); self.assertIn("youtube_heatmap", ser)

    def test_moments_found_scored_budgeted(self):
        S = self.spec(); I = SE.load_inputs(self.inp); ser, _, _ = SE.build_all(I, DUR, S["moments"], S)
        r = SC.score(ser, DUR, S["moments"], spans=I["clip_spans"])
        top = sorted(r["moments"], key=lambda m: m["rank"])[:2]
        self.assertEqual(sorted(min(PEAKS, key=lambda p: abs(p - m["peak"])) for m in top), sorted(PEAKS))
        for m in top:
            self.assertLessEqual(min(abs(m["peak"] - p) for p in PEAKS), 10)
            self.assertGreaterEqual(len(m["support"]), 3)
            a, b = m["window"]; self.assertLessEqual(a, m["peak"] - 10); self.assertGreaterEqual(b, m["peak"] + 5)
            self.assertLessEqual(b - a, S["moments"]["max_window_s"])
        self.assertLessEqual(r["fetch_s"], r["budget_s"])
        self.assertLess(r["fetch_s"], 0.1 * DUR)                          # moment-first: a small share of the source
        w0 = next(m for m in r["moments"] if abs(m["peak"] - PEAKS[0]) <= 10)["window"]
        self.assertLessEqual(w0[0], PEAKS[0] - 23)                        # covers the viewer clip (start - 3)

    def test_budget_and_max_moments(self):
        S = self.spec("moments.max_fetch_share=0.02,moments.min_score=0.05"); I = SE.load_inputs(self.inp)
        ser, _, _ = SE.build_all(I, DUR, S["moments"], S); r = SC.score(ser, DUR, S["moments"], spans=I["clip_spans"])
        self.assertLessEqual(r["fetch_s"], 0.02 * DUR + 1e-6)
        self.assertTrue(any(d["dropped"] == "fetch budget" for d in r["dropped"]))
        S2 = self.spec("moments.max_moments=1,moments.min_score=0.05"); r2 = SC.score(ser, DUR, S2["moments"], spans=I["clip_spans"])
        self.assertEqual(len(r2["moments"]), 1); self.assertTrue(any(d["dropped"] == "max_moments" for d in r2["dropped"]))

    def test_switch_and_weight_change_result(self):
        I = SE.load_inputs(self.inp)
        S = self.spec("moments.signals.youtube_heatmap.enabled=false,moments.signals.viewer_clips.enabled=false")
        ser, _, off = SE.build_all(I, DUR, S["moments"], S)
        self.assertNotIn("youtube_heatmap", ser); self.assertIn("youtube_heatmap", off)
        S0 = self.spec("moments.signals.chapters.weight=0"); ser0, _, off0 = SE.build_all(I, DUR, S0["moments"], S0)
        self.assertNotIn("chapters", ser0); self.assertIn("chapters", off0)

    def test_merge_windows(self):
        self.assertEqual(SC.merge_windows([(50, 60), (0, 10), (12, 20)], 2), [[0, 20, [1, 2]], [50, 60, [0]]])
        self.assertEqual(SC.peaks([0, .5, .9, .5, 0, .2, .95, .1], .4, 3), [6, 2])

    # ---------------- fetch plan + candidates + CLI
    def test_run_outputs_contracts(self):
        out = os.path.join(self.tmp, "out")
        with redirect_stdout(io.StringIO()):
            rc = CLI.main(["run", self.inp, out, "--source", "tjr", "--campaign", "tjr", "--job-id", "tjr5"])
        self.assertEqual(rc, 0)
        for f in ("moments.json", "fetch_plan.json", "fetch_answer.json", "fetch_sections.sh", "candidates.json", "summary.json"):
            self.assertTrue(os.path.exists(os.path.join(out, f)), f)
        plan = U.load_json(os.path.join(out, "fetch_plan.json")); ans = U.load_json(os.path.join(out, "fetch_answer.json"))
        self.assertEqual(len(plan["windows"]), len(ans["clips"]))
        # the seg-v1 key bulk.yml's render matrix computes from a clip's beat spans (same python as the workflow)
        for w, c in zip(plan["windows"], ans["clips"]):
            sp = [float(v) for b in c["beats"] for m in [re.match(r'\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)', str(b.get('span')))] if m for v in m.groups()]
            self.assertEqual(w["seg_key"], hashlib.sha1(f"tjr:{min(sp):.2f}-{max(sp):.2f}".encode()).hexdigest()[:12])
            self.assertEqual(w["cache_key"], "seg-v1-" + w["seg_key"])
            self.assertAlmostEqual(w["fetch_a"], max(0, w["a"] - 3)); self.assertAlmostEqual(w["fetch_b"], min(DUR, w["b"] + 3))
        with open(os.path.join(out, "fetch_sections.sh")) as f: sh = f.read()
        self.assertEqual(sh.count("--download-sections"), len(plan["windows"]))
        self.assertIn('"$SOURCE_URL"', sh); self.assertNotIn("http", sh)
        C = U.load_json(os.path.join(out, "candidates.json"))
        self.assertGreaterEqual(C["selected"], 2)
        for c in C["candidates"]:            # every key bulk/plan.py reads from a discovery candidate
            for k in ("id", "rank", "s", "e", "score", "text", "cues", "category", "signals", "reason", "compliance", "uncertain", "confidence"):
                self.assertIn(k, c)
            self.assertTrue(c["id"].startswith("M")); self.assertLessEqual(c["s"], c["peak"]); self.assertLess(c["peak"], c["e"])
            S = self.spec(); self.assertGreaterEqual(c["e"] - c["s"], S["cuts"]["min_len"] - 0.01); self.assertLessEqual(c["e"] - c["s"], S["cuts"]["max_len"] + 0.01)
            w = plan["windows"][c["fetch_window"]]; self.assertTrue(w["a"] <= c["s"] and c["e"] <= w["b"])
        hot = [c for c in C["candidates"] if min(abs(c["peak"] - p) for p in PEAKS) <= 10]
        self.assertTrue(all(c["peak"] - c["s"] >= 14 - 0.01 for c in hot))       # owner floor: >= 14 s lead-in when the window allows
        self.assertTrue(any("shock" in c["cues"] for c in hot))
        with open(os.path.join(out, "summary.json")) as f: summ = f.read()     # verdict-style only
        for bad in ("KEKW", "lmao", "oh my", "http", "news", "intro"): self.assertNotIn(bad, summ)
        self.assertEqual(json.loads(summ)["verdict"], "OK")

    def test_sections_engine_accepts_answer(self):
        try: from ucl import sections as ES                   # engine source (local checkout); the runner tests job has no engine
        except Exception: self.skipTest("engine ucl/sections.py not importable")
        out = os.path.join(self.tmp, "out2")
        with redirect_stdout(io.StringIO()): CLI.main(["run", self.inp, out, "--source", "tjr", "--campaign", "tjr"])
        plan = U.load_json(os.path.join(out, "fetch_plan.json")); ans = U.load_json(os.path.join(out, "fetch_answer.json"))
        wins = [ES.clip_window(c, DUR) for c in ans["clips"]]
        self.assertEqual([(w["fetch_a"], w["fetch_b"]) for w in plan["windows"]], wins)

    def test_disabled_campaign_refuses(self):
        out = os.path.join(self.tmp, "o3")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit): CLI.main(["run", self.inp, out, "--source", "x", "--campaign", "_default"])
            self.assertEqual(CLI.main(["run", self.inp, out, "--source", "x", "--campaign", "_default", "--force"]), 0)
            self.assertEqual(CLI.main(["run", self.inp, out, "--source", "bad/name", "--campaign", "tjr"]), 2)

    def test_signals_cli(self):
        buf = io.StringIO()
        with redirect_stdout(buf): CLI.main(["signals", "--campaign", "tjr"])
        txt = buf.getvalue(); self.assertIn("moments.enabled=true", txt); self.assertIn("off audio_energy", txt)
        self.assertEqual(len([l for l in txt.splitlines() if l.startswith("  ")]), len(SIGNALS))


if __name__ == "__main__":
    unittest.main()
