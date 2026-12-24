"""bulk/moments/winpack.py: moments -> window-only pack -> plan (offline: fake fetch / coarse / ASR, no network).
Engine parts (planner via bulk.plan, ucl/sections.py subjob) run only when the engine is importable (local checkout);
the runner tests job has no engine and skips them."""
import io, json, os, shutil, sys, tempfile, unittest
from contextlib import redirect_stdout, redirect_stderr

from bulk import spec as SP, util as U
from bulk.moments import winpack as WP
from bulk.moments import __main__ as CLI
from bulk.tests.test_moments import synth_inputs, PEAKS


def _engine_dir():
    try:
        import ucl.sections as ES
        return os.path.dirname(os.path.dirname(os.path.abspath(ES.__file__)))
    except Exception: return None


class Fakes:
    """Stands in for the engine: fetch writes an empty file and snaps the start 0.5 s earlier (like HLS segment edges);
    coarse gives one cut and one silence per window and a flat -20 dB; asr returns the full-source words of the window in
    window-local time (what the real ASR on the window file returns)."""
    def __init__(self, words, fail=()):
        self.words, self.win, self.fail, self.calls = words, {}, set(fail), []

    def fetch(self, src, a, b, out):
        self.calls.append((src.get("production_format"), a, b))
        if len(self.calls) - 1 in self.fail: raise RuntimeError("HTTP 403 for https://secret.example/playlist.m3u8")
        a0 = max(0.0, a - 0.5); open(out, "wb").close(); self.win[out] = (a0, b)
        return {"a": a0, "b": b, "path": out, "bytes": 1000}

    def coarse(self, path):
        a, b = self.win[path]; n = int((b - a) * 10)
        return {"source": {"w": 640, "h": 360, "fps": 30.0, "has_audio": True}, "cuts": [5.0],
                "audio": {"silences": [[1.0, 2.0]], "db_10hz": [-20.0] * n}}, None

    def asr(self, path, cache):
        a, b = self.win[path]
        return [dict(w, s=round(w["s"] - a, 3), e=round(w["e"] - a, 3)) for w in self.words if a <= w["s"] and w["e"] <= b]


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(); inp = synth_inputs(os.path.join(self.tmp, "in"))
        self.words = U.load_json(os.path.join(inp, "words.json"))
        os.remove(os.path.join(inp, "words.json"))                 # the moments stage had NO transcript (no pack, no captions)
        self.mdir = os.path.join(self.tmp, "m")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(CLI.main(["run", inp, self.mdir, "--source", "src1", "--campaign", "tjr"]), 0)
        self.S = SP.resolve("tjr", None, "")
        self.job = os.path.join(self.tmp, "job.json")
        U.dump_json({"job_id": "t", "sources": [{"id": "src1", "kind": "ytdlp", "url": "https://secret.example/v", "requirements": ""}]}, self.job)
        self.jd = os.path.join(self.tmp, "pack")

    def tearDown(self): shutil.rmtree(self.tmp, ignore_errors=True)

    def run_wp(self, fail=()):
        F = Fakes(self.words, fail)
        summ = WP.run(None, self.job, self.mdir, self.jd, "src1", self.S, os.path.join(self.tmp, "work"),
                      fetch=F.fetch, coarse=F.coarse, asr=F.asr, log=os.path.join(self.tmp, "errors.json"))
        return summ, F

    # ---------------- pure helpers
    def test_merge_windows_joins_touching_padded_windows(self):
        plan = {"windows": [{"fetch_a": 10, "fetch_b": 50, "moments": ["M1"], "cache_key": "k1"},
                            {"fetch_a": 50.5, "fetch_b": 80, "moments": ["M2"], "cache_key": "k2"},
                            {"fetch_a": 200, "fetch_b": 240, "moments": ["M3"], "cache_key": "k3"}]}
        m = WP.merge_windows(plan)
        self.assertEqual([(r["a"], r["b"], r["moments"]) for r in m], [(10, 80, ["M1", "M2"]), (200, 240, ["M3"])])
        self.assertEqual([r["i"] for r in m], [0, 1])

    def test_tail_pad_and_source_end(self):
        S = SP.resolve("tjr", None, "")
        self.assertEqual(WP.tail_pad(S), float(S["cuts"]["finish_thought"]["max_extend_s"]) + 2)
        m = WP.merge_windows({"windows": [{"fetch_a": 0, "fetch_b": 95, "moments": ["M1"], "cache_key": "k"}]}, tail=10, dur=100)
        self.assertEqual((m[0]["a"], m[0]["b"]), (0, 100))

    def test_clamp_trims_and_drops_outside_coverage(self):
        jd = os.path.join(self.tmp, "c"); os.makedirs(os.path.join(jd, "cache"))
        U.dump_json({"coverage": [[100, 150], [300, 360]]}, os.path.join(jd, "cache", "media_map_f.json"))
        P = {"items": [{"source": "f", "fid": "f", "answer": {"clips": [
                {"beats": [{"span": "110.00-120.00"}, {"span": "140.00-155.00"}]},
                {"beats": [{"span": "200.00-220.00"}]},
                {"beats": [{"span": "300.00-330.00"}]}]},
             "meta": [{"rank": 1}, {"rank": 2}, {"plan_id": "x", "dropped": ["y"]}, {"rank": 3}]}]}
        pp = os.path.join(self.tmp, "p.json"); U.dump_json(P, pp)
        n = WP.clamp_plans(pp, jd, "f")
        self.assertEqual(n, {"trimmed": 1, "beats_dropped": 1, "clips_dropped": 1})
        Q = U.load_json(pp); cl = Q["items"][0]["answer"]["clips"]
        self.assertEqual([[b["span"] for b in c["beats"]] for c in cl], [["110.00-120.00", "140.00-150.00"], ["300.00-330.00"]])
        self.assertEqual(len([m for m in Q["items"][0]["meta"] if "rank" in m]), 2)     # render picks meta rows by rank

    def test_shift_and_dedupe_words(self):
        w = WP.shift_words([{"w": "a", "s": 0.0, "e": 0.3}, {"w": "b", "s": 9.8, "e": 10.4}], 100.0, hi=110.0)
        self.assertEqual([(x["s"], x["e"]) for x in w], [(100.0, 100.3)])          # word running past the window end dropped
        d = WP.dedupe_words([{"w": "x", "s": 5.0, "e": 5.4}, {"w": "x", "s": 5.02, "e": 5.41}, {"w": "y", "s": 5.5, "e": 5.8}])
        self.assertEqual([x["w"] for x in d], ["x", "y"])

    def test_per_second_db_unknown_outside_windows(self):
        s = WP.per_second_db([(10.0, [-20.0] * 20)], 40.0)
        self.assertEqual(len(s), 40); self.assertIsNone(s[5]); self.assertEqual(s[10], -20.0); self.assertEqual(s[11], -20.0); self.assertIsNone(s[12])

    # ---------------- end to end with fakes
    def test_run_writes_pack_in_engine_layout_source_time(self):
        summ, F = self.run_wp()
        self.assertEqual(summ["verdict"], "OK"); self.assertEqual(summ["windows"], summ["windows_ok"])
        self.assertTrue(all(c[0] == WP.ANALYSIS_FORMAT for c in F.calls))     # analysis fetch is the low-res format
        for f in ("rules.json", "job_state.json", "understanding.json", "decisions/decision_request.json", "decisions/analysis_src1.json",
                  "cache/src1_words.json", "cache/media_map_src1.json", "cache/timeline_src1.json"):
            self.assertTrue(os.path.exists(os.path.join(self.jd, f)), f)
        an = U.load_json(os.path.join(self.jd, "decisions", "analysis_src1.json"))
        self.assertEqual(an["dur"], 3600.0); self.assertEqual(an["version"], WP.VERSION)
        self.assertLess(an["coverage_share"], 0.5)
        mm = U.load_json(os.path.join(self.jd, "cache", "media_map_src1.json"))
        self.assertEqual(mm["source"]["dur"], 3600.0)
        ws = U.load_json(os.path.join(self.jd, "cache", "src1_words.json"))
        # every word sits inside an analysed window and equals the full-source word (times shifted back correctly)
        full = {(w["s"], w["w"]) for w in self.words}
        self.assertTrue(ws and all((w["s"], w["w"]) in full for w in ws))
        self.assertTrue(all(any(a - 0.01 <= w["s"] and w["e"] <= b + 0.01 for a, b in mm["coverage"]) for w in ws))
        # cuts / silences shifted by the REAL window start (fake fetch snapped 0.5 s earlier)
        self.assertTrue(all(any(abs(c - (a + 5.0)) < 0.02 for a, _ in mm["coverage"]) for c in mm["cuts"]))
        # footage removed, nothing but the pack left
        self.assertEqual([f for f in os.listdir(os.path.join(self.tmp, "work")) if f.endswith(".mp4")], [])

    def test_candidates_rebuilt_on_window_words(self):
        old = U.load_json(os.path.join(self.mdir, "candidates.json"))
        self.assertTrue(all(c["text"] == "" for c in old["candidates"]))       # moments had no transcript
        self.run_wp()
        C = U.load_json(os.path.join(self.mdir, "candidates_win.json"))
        self.assertGreater(C["selected"], 0)
        self.assertTrue(any(c["text"] for c in C["candidates"]))
        for p in PEAKS:
            self.assertTrue(any(c["s"] <= p <= c["e"] for c in C["candidates"]), p)
        self.assertEqual(sorted(c["rank"] for c in C["candidates"]), list(range(1, C["selected"] + 1)))
        sig = U.load_json(os.path.join(self.mdir, "signals_win.json"))
        self.assertEqual(len(sig["series"]["audio_db"]), 3600)

    def test_non_compliant_candidate_not_planned(self):
        S = SP.resolve("tjr", None, "")
        S.setdefault("compliance", {})["negative_patterns"] = [r"\bmy god\b"]
        self.run_wp()
        C = WP.recandidates(self.mdir, U.load_json(os.path.join(self.jd, "cache", "src1_words.json")), S)
        flagged = [c for c in C["candidates"] if not c["compliance"]["ok"]]
        self.assertEqual(flagged, [])
        self.assertGreater(len(C["dropped_compliance"]), 0)

    def test_failed_window_keeps_others_and_hides_message(self):
        summ, _ = self.run_wp(fail=(0,))
        self.assertEqual(len(summ["windows_failed"]), 1)
        self.assertEqual(summ["windows_failed"][0]["status"], "failed: RuntimeError")
        pub = json.dumps(summ) + open(os.path.join(self.mdir, "winpack.json")).read()
        self.assertNotIn("secret.example", pub)                               # url only in the (encrypted) error log
        self.assertIn("secret.example", open(os.path.join(self.tmp, "errors.json")).read())

    def test_summary_has_no_text(self):
        summ, _ = self.run_wp()
        txt = json.dumps(summ)
        for w in ("oh", "god", "stuff", "talk"):
            self.assertNotIn(f'"{w}', txt)
        self.assertNotIn("secret.example", txt)

    def test_cli_refuses_when_moments_off(self):
        e = io.StringIO()
        with redirect_stderr(e), redirect_stdout(io.StringIO()):
            rc = CLI.main(["winpack", "eng", self.job, self.mdir, self.jd, "--source", "src1", "--campaign", "_default"])
        self.assertEqual(rc, 2); self.assertIn("moments.enabled is false", e.getvalue())

    # ---------------- engine parity (local checkout only)
    def test_engine_plan_and_sections_read_the_window_pack(self):
        eng = _engine_dir()
        if not eng: self.skipTest("engine not importable")
        try:
            import numpy  # noqa: F401  (planner imports it through the engine)
            from ucl import planner  # noqa: F401
        except Exception as ex: self.skipTest(f"engine planner not importable: {ex}")
        import ucl.analyze as AN
        F = Fakes(self.words)
        WP.run(None, self.job, self.mdir, self.jd, "src1", self.S, os.path.join(self.tmp, "work"),
               fetch=F.fetch, coarse=F.coarse, asr=F.asr, job_files=AN._job_files)
        U.dump_json(SP.resolve("tjr", "any", ""), os.path.join(self.tmp, "spec.json"))
        from bulk import plan as PLN
        out = os.path.join(self.tmp, "plans.json"); cwd = os.getcwd()
        try:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                PLN.main([eng, self.jd, "src1", os.path.join(self.mdir, "candidates_win.json"), os.path.join(self.tmp, "pw"), out,
                          "--source", "src1", "--max-clips", "6", "--signals", os.path.join(self.mdir, "signals_win.json"),
                          "--spec", os.path.join(self.tmp, "spec.json")])
        finally: os.chdir(cwd)
        WP.clamp_plans(out, self.jd, "src1")
        P = U.load_json(out); clips = P["items"][0]["answer"]["clips"]
        self.assertGreater(len(clips), 0, P["items"][0]["meta"])
        mm = U.load_json(os.path.join(self.jd, "cache", "media_map_src1.json"))
        for c in clips:                                                   # every planned beat lies in analysed footage
            for b in c["beats"]:
                a, e = (float(x) for x in b["span"].split("-"))
                self.assertTrue(any(lo - 0.05 <= a and e <= hi + 0.05 for lo, hi in mm["coverage"]), b["span"])
        # render job's section step reads the same pack: clip window + subjob in local time
        import ucl.sections as ES
        dur = U.load_json(os.path.join(self.jd, "decisions", "analysis_src1.json"))["dur"]
        a, b = ES.clip_window(clips[0], dur)
        sj = ES.subjob(self.jd, "src1", a, b, os.path.join(self.tmp, "none.mp4"), os.path.join(self.tmp, "sub"))
        sw = U.load_json(os.path.join(sj, "cache", "src1_words.json"))
        self.assertTrue(sw and all(0 <= w["s"] <= b - a for w in sw))


if __name__ == "__main__":
    unittest.main()
