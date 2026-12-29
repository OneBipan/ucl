"""finders-v2 in the moments stage (bulk/moments/fv2.py) + the bulk.yml switch (default off). Stdlib only."""
import json, os, re, subprocess, sys, tempfile, unittest

from bulk import spec as SP
from bulk.moments import fv2 as F2, fetchplan as FP, shards as SH
from bulk.util import load_json

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DUR = 4493.0


def fm(s, e, p, score, finders=("chat_heat",), kind="chat_laugh", text="that jacket is pretty trim", why="39 unique chatters"):
    return {"source_id": "kick:x", "start_s": s, "end_s": e, "peak_s": p, "score": score, "kind": kind, "finders": list(finders),
            "signals": {"chat_unique": 39.0, "chat_z": 8.7, "score_chat_heat_chat_laugh": score, "chat_class": "laugh"},
            "why": why, "text": text, "edges": {"lead_in_s": 14.0}, "url": "https://kick.com/secret/videos/abc"}


REPORT = {"source": {"duration": DUR, "url": "https://kick.com/secret/videos/abc", "title": "SECRET TITLE"}, "wall_s": 400.0,
          "finders": {"chat_heat": {"candidates": 19, "cpu_s": 0.1, "wall_s": 0.1},
                      "audio_tags": {"candidates": 0, "cpu_s": 19.3, "wall_s": 70.3},
                      "speech": {"candidates": 25, "cpu_s": 153.6, "wall_s": 334.2},
                      "replay_heat": {"candidates": 0, "skipped": "no heatmap", "cpu_s": 0, "wall_s": 0},
                      "audio_transient": {"candidates": 0, "error": "Unsupported: https://kick.com/secret failed", "cpu_s": 0, "wall_s": 0}},
          "voice_gate": {"sentences": 80, "cpu_s": 5.0, "wall_s": 5.1}}


def spec(ov=""):
    return SP.resolve("tjr", None, ov)


class Switch(unittest.TestCase):
    def test_default_off_everywhere(self):
        self.assertIs(SP.resolve("_default", None)["moments"]["finders_v2"], False)
        for c in ("tjr", "_default"):
            self.assertEqual(F2.which(SP.resolve(c, None)), "v1")

    def test_input_wins_then_spec(self):
        self.assertEqual(F2.which(spec(), "v2"), "v2")
        self.assertEqual(F2.which(spec("moments.finders_v2=true"), ""), "v2")
        self.assertEqual(F2.which(spec("moments.finders_v2=true"), "v1"), "v1")
        with self.assertRaises(ValueError): F2.which(spec(), "v3")

    def test_spec_keys_validated(self):
        with self.assertRaises(SP.SpecError): spec("moments.v2_speech_scope=everything")
        with self.assertRaises(SP.SpecError): spec('moments.v2_finders=["chat_heat","bogus"]')

    def test_cli_which(self):
        env = dict(os.environ, PYTHONPATH=REPO, F="", O="moments.finders_v2=true")
        run = lambda *a: subprocess.run([sys.executable, "-m", "bulk.moments", "fv2", "--which", "--campaign", "tjr", *a], cwd=REPO, env=env,
                                        capture_output=True, text=True)
        self.assertEqual(run("--finders-env", "F").stdout.strip(), "v1")
        self.assertEqual(run("--finders-env", "F", "--overrides-env", "O").stdout.strip(), "v2")

    @unittest.skipUnless(os.path.exists(os.path.join(REPO, ".github", "workflows", "bulk.yml")), "tests job sparse checkout has no .github")
    def test_workflow_guarded_default_v1(self):
        with open(os.path.join(REPO, ".github", "workflows", "bulk.yml")) as f: y = f.read()
        self.assertRegex(y, r"\n      finders:\n        description: [^\n]+\n        required: false\n        default: \"\"\n")
        for step in ("Collect moment inputs", "Score moments, fetch plan, candidates", "Install yt-dlp + curl_cffi"):
            i = y.index("- name: " + step); self.assertIn("if: steps.fsw.outputs.finders == 'v1'", y[i:i + 250])
        for step in ("Finders v2 (", "Install finders v2", "Restore finder model cache"):
            i = y.index("- name: " + step); self.assertIn("if: steps.fsw.outputs.finders == 'v2'", y[i:i + 250])
        i = y.index("- name: Finders v2 ("); blk = y[i:y.index("- name: Winpack shard plan")]
        self.assertIn('> "$OUT/logs/finders.log" 2>&1', blk)            # finder output never in the public log
        self.assertIn('--url-file "$RUNNER_TEMP/url"', blk)


class Convert(unittest.TestCase):
    def setUp(self):
        self.S = spec()
        self.fm = [fm(2013.0, 2049.28, 2027.0, 0.908), fm(2377.89, 2401.33, 2394.33, 0.61, ("speech", "chat_heat"), "punchline"),
                   fm(2395.0, 2420.0, 2405.0, 0.55, ("audio_tags",), "laugh")]
        self.dropped = [{"start_s": 10, "end_s": 30, "peak_s": 20, "score": 0.3, "dropped": "card bans gambling (casino x3)"},
                        {"start_s": 40, "end_s": 60, "peak_s": 50, "score": 0.4, "dropped": "merged into 530.2-600.0"}]

    def test_windows_clip_ids(self):
        res = F2.convert(self.fm, DUR, self.S, self.dropped, REPORT)
        self.assertEqual(len(res["moments"]), 3)
        self.assertEqual([m["id"] for m in res["moments"]], ["M001", "M002", "M003"])
        self.assertEqual(sorted(m["rank"] for m in res["moments"]), [1, 2, 3])
        m1 = res["moments"][0]
        self.assertEqual(m1["clip"], [2013.0, 2049.28])
        self.assertLessEqual(m1["window"][0], 2013.0); self.assertGreaterEqual(m1["window"][1], 2049.28)
        self.assertEqual(m1["window"], [2008.0, 2054.28])
        self.assertEqual(m1["support"], ["chat_heat"]); self.assertEqual(m1["families"], ["chat"])
        self.assertNotIn("chat_class", m1["signals"])                  # numbers only
        # moments 2 and 3 overlap -> one fetch window
        self.assertEqual(len(res["windows"]), 2); self.assertEqual(res["windows"][1]["moments"], ["M002", "M003"])
        self.assertEqual(res["moments"][2]["fetch_window"], 1)
        self.assertEqual(res["signals_used"], ["audio_tags", "chat_heat", "speech"])
        cls = sorted(d["dropped"] for d in res["dropped"])
        self.assertEqual(cls, ["finders: card bans gambling", "finders: merged"])

    def test_min_max_window(self):
        S2 = spec("moments.min_window_s=60")
        r = F2.convert([fm(100.0, 110.0, 105.0, 0.8)], DUR, S2)
        a, b = r["moments"][0]["window"]; self.assertAlmostEqual(b - a, 60.0, places=1); self.assertLessEqual(a, 100.0)
        r = F2.convert([fm(100.0, 190.0, 180.0, 0.8)], DUR, spec("moments.max_window_s=50"))
        a, b = r["moments"][0]["window"]; self.assertAlmostEqual(b - a, 50.0, places=1); self.assertTrue(a <= 180.0 <= b)

    def test_budget_and_max(self):
        S = spec("moments.max_moments=2")
        r = F2.convert(self.fm, DUR, S)
        self.assertEqual(len(r["moments"]), 2); self.assertIn("max_moments", [d["dropped"] for d in r["dropped"]])
        S = spec("moments.max_fetch_share=0.01")                         # 44.9 s budget: only the first window fits
        r = F2.convert(self.fm, DUR, S)
        self.assertEqual(len(r["moments"]), 1); self.assertIn("fetch budget", [d["dropped"] for d in r["dropped"]])

    def test_zero_moments_is_valid(self):
        r = F2.convert([], DUR, self.S, [], REPORT)
        self.assertEqual(r["moments"], []); self.assertEqual(r["windows"], [])


class Write(unittest.TestCase):
    def test_files_edges_public_summary(self):
        S = spec(); words = [{"w": "that", "s": 2014.0, "e": 2014.3}, {"w": "jacket", "s": 2014.4, "e": 2014.8}]
        res = F2.convert([fm(2013.0, 2049.28, 2027.0, 0.908), fm(3290.26, 3329.0, 3307.0, 0.7, kind="chat_shock")], DUR, S,
                         [{"start_s": 1, "end_s": 2, "peak_s": 1, "score": 0.1, "dropped": "card bans gambling (casino)"}], REPORT)
        with tempfile.TemporaryDirectory() as d:
            summ = F2.write(d, "tjr5", S, res, words, REPORT, "tjr5")
            for f in ("moments.json", "fetch_plan.json", "fetch_answer.json", "fetch_sections.sh", "candidates.json", "summary.json"):
                self.assertTrue(os.path.exists(os.path.join(d, f)), f)
            C = load_json(os.path.join(d, "candidates.json"))["candidates"]
            self.assertEqual((C[0]["s"], C[0]["e"]), (2013.0, 2049.28))        # finder edges kept, not peak - 16 / + 9
            self.assertEqual(C[0]["category"], "chat_laugh"); self.assertTrue(C[0]["reason"].startswith("finders_v2: "))
            for c in C:
                for k in ("id", "rank", "s", "e", "score", "text", "cues", "category", "signals", "reason", "compliance", "uncertain", "confidence", "seg_key"):
                    self.assertIn(k, c)
            M = load_json(os.path.join(d, "moments.json")); self.assertEqual(M["engine"], "finders_v2")
            pub = json.dumps(summ)
            for secret in ("kick.com", "SECRET", "jacket", "casino", "chatters", "Unsupported"):
                self.assertNotIn(secret, pub)
            self.assertEqual(summ["engine"], "finders_v2"); self.assertEqual(summ["verdict"], "OK")
            self.assertEqual(summ["finders"]["audio_transient"]["status"], "error"); self.assertEqual(summ["finders"]["replay_heat"]["status"], "skipped")
            self.assertEqual(summ["finders"]["voice_gate"]["status"], "ran")
            with open(os.path.join(d, "fetch_sections.sh")) as f: self.assertNotIn("http", f.read())
            # the winpack shard plan reads the same files unchanged
            sh = SH.plan(load_json(os.path.join(d, "fetch_plan.json")), DUR, S)
            self.assertEqual(sh["windows"], 2); self.assertGreaterEqual(sh["n"], 1)

    def test_fetchplan_without_clip_unchanged(self):
        S = spec(); res = {"moments": [{"id": "M001", "rank": 1, "peak": 500.0, "window": [470.0, 520.0], "fused": 0.6, "score": 0.6,
                                        "signals": {"chat_velocity": 0.8}, "support": ["chat_velocity"], "families": ["chat"], "fetch_window": 0}],
                           "windows": [{"a": 470.0, "b": 520.0, "secs": 50.0, "moments": ["M001"]}], "budget_s": 1000, "dur": DUR, "signals_used": ["chat_velocity"]}
        plan = FP.fetch_plan(res, "tjr", DUR); c = FP.candidates(res, None, S, plan)["candidates"][0]
        self.assertEqual((c["s"], c["e"]), (484.0, 509.0))                   # peak - 16, peak + 9 (owner floor), as before
        res["moments"][0]["clip"] = [475.0, 515.0]
        c = FP.candidates(res, None, S, plan)["candidates"][0]; self.assertEqual((c["s"], c["e"]), (475.0, 515.0))

    def test_cli_from_finders(self):
        with tempfile.TemporaryDirectory() as d:
            fd = os.path.join(d, "f"); os.makedirs(fd)
            json.dump([fm(2013.0, 2049.28, 2027.0, 0.908)], open(os.path.join(fd, "moments.json"), "w"))
            json.dump([], open(os.path.join(fd, "moments_dropped.json"), "w")); json.dump(REPORT, open(os.path.join(fd, "report.json"), "w"))
            r = subprocess.run([sys.executable, "-m", "bulk.moments", "fv2", os.path.join(d, "out"), "--source", "tjr5", "--from-finders", fd, "--campaign", "tjr", "--force"],
                               cwd=REPO, env=dict(os.environ, PYTHONPATH=REPO), capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertRegex(r.stdout, r"^finders_v2 moments: 1 kept"); self.assertNotIn("kick.com", r.stdout)
            r = subprocess.run([sys.executable, "-m", "bulk.moments", "fv2", os.path.join(d, "o2"), "--source", "tjr5", "--from-finders", fd, "--campaign", "_default"],
                               cwd=REPO, env=dict(os.environ, PYTHONPATH=REPO), capture_output=True, text=True)
            self.assertEqual(r.returncode, 2); self.assertIn("moments.enabled is false", r.stderr)


class CardCfg(unittest.TestCase):
    def test_card_and_cfg_from_spec(self):
        S = spec()
        c = F2.card_for(S); self.assertEqual(c["finder"], S["moments"]["v2_finders"])
        self.assertEqual(c["length"], {"min_s": float(S["cuts"]["min_len"]), "max_s": float(S["cuts"]["max_len"])})
        c = F2.card_for(S, {"finder": ["chat_heat"], "length": {"min_s": 5, "max_s": 20}}); self.assertEqual(c["finder"], ["chat_heat"])
        g = F2.cfg_for(S, 4); self.assertEqual(g["speech"], {"scope": "around", "threads": 4}); self.assertEqual(g["audio_tags"]["threads"], 2)


if __name__ == "__main__":
    unittest.main()
