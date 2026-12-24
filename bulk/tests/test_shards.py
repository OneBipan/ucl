"""Winpack shards (bulk/moments/shards.py) + shard / join (bulk/moments/winpack.py): LPT plan, same pack as the serial
run, missing shard handling, prefetch overlap. Offline fakes (bulk/tests/test_winpack.Fakes)."""
import io, json, os, shutil, tempfile, threading, time, unittest
from contextlib import redirect_stdout

from bulk import util as U
from bulk.moments import shards as SH, winpack as WP
from bulk.moments import __main__ as CLI
from bulk.tests import test_winpack as TW
Fakes = TW.Fakes


def fp(windows):
    return {"windows": [{"fetch_a": a, "fetch_b": b, "moments": [f"m{i}"], "cache_key": f"k{i}"} for i, (a, b) in enumerate(windows)]}


class TestPlan(unittest.TestCase):
    S = {"cuts": {"finish_thought": {"enabled": True, "max_extend_s": 8.0}}}

    def test_cost_n_and_lpt(self):
        ws = [(i * 300.0, i * 300.0 + L) for i, L in enumerate([40] * 12 + [30, 84, 88, 132])]
        sh = SH.plan(fp(ws), 6000.0, self.S)
        total = sum(SH.FIXED_S + SH.PER_S * (b - a + 10.0) for a, b in ws)
        self.assertAlmostEqual(sh["cost_total_s"], total, places=2)
        self.assertEqual(sh["n"], -(-int(total * 1000) // 40000))                    # ceil(total / 40)
        self.assertEqual(sorted(w["i"] for w in SH.all_windows(sh)), list(range(16)))
        self.assertLessEqual(sh["max_shard_cost_s"], sh["lower_bound_s"] * 4 / 3 + 1e-6)
        for b in sh["shards"]:                                                       # longest first inside a shard
            c = [SH.cost(w) for w in b["windows"]]; self.assertEqual(c, sorted(c, reverse=True))

    def test_windows_equal_the_serial_merge(self):
        ws = [(100, 160), (165, 200), (900, 960)]
        sh = SH.plan(fp(ws), 2000.0, self.S)
        ref = WP.merge_windows(fp(ws), tail=WP.tail_pad(self.S), dur=2000.0)
        self.assertEqual([(w["a"], w["b"]) for w in SH.all_windows(sh)], [(w["a"], w["b"]) for w in ref])

    def test_cap_and_small(self):
        sh = SH.plan(fp([(i * 1000.0, i * 1000.0 + 600) for i in range(30)]), 40000.0, self.S)
        self.assertEqual(sh["n"], 20)
        sh = SH.plan(fp([(10.0, 40.0)]), 100.0, self.S)
        self.assertEqual(sh["n"], 1)
        sh = SH.plan(fp([]), 100.0, self.S)
        self.assertEqual(sh["n"], 1); self.assertEqual(sh["windows"], 0)

    def test_public_has_numbers_only(self):
        sh = SH.plan(fp([(10.0, 40.0), (500.0, 560.0)]), 1000.0, self.S)
        txt = json.dumps(SH.public(sh))
        self.assertNotIn("moments", txt); self.assertNotIn("k0", txt)


class TestShardJoin(unittest.TestCase):
    """The winpack fixture (moments run on a synthetic 1 h source), used by composition."""

    def setUp(self):
        self.fx = TW.T("run_wp"); self.fx.setUp()
        for k in ("tmp", "mdir", "S", "job", "jd", "words"): setattr(self, k, getattr(self.fx, k))

    def tearDown(self): self.fx.tearDown()

    def run_wp(self): return self.fx.run_wp()

    def _shard_all(self, skip=(), target=None):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(CLI.main(["shards", self.mdir, "--campaign", "tjr", "--github-output", os.path.join(self.tmp, "gho")]), 0)
        if target:                                   # force more shards on the small fixture
            sh = SH.plan(U.load_json(os.path.join(self.mdir, "fetch_plan.json")), float(U.load_json(os.path.join(self.mdir, "moments.json"))["dur"]),
                         self.S, target_s=target); U.dump_json(sh, os.path.join(self.mdir, "shards.json"))
            open(os.path.join(self.tmp, "gho"), "w").write("shards=" + json.dumps([b["k"] for b in sh["shards"]]))
        ks = json.loads(open(os.path.join(self.tmp, "gho")).read().split("=", 1)[1])
        rows = os.path.join(self.tmp, "rows"); F = Fakes(self.words)
        for k in ks:
            if k in skip: continue
            r = WP.run_shard(None, self.job, self.mdir, k, rows, "src1", self.S, os.path.join(self.tmp, f"w{k}"), fetch=F.fetch, coarse=F.coarse, asr=F.asr)
            self.assertEqual(r["k"], k)
        jd = os.path.join(self.tmp, "pack_join")
        return WP.join(None, self.job, self.mdir, jd, rows, "src1", self.S, job_files=None), jd, ks

    def test_join_equals_serial_run(self):
        serial, _ = self.run_wp()
        cs = U.load_json(os.path.join(self.mdir, "candidates_win.json"))
        joined, jd, ks = self._shard_all(target=5)
        self.assertGreaterEqual(len(ks), 2)
        cj = U.load_json(os.path.join(self.mdir, "candidates_win.json"))
        self.assertEqual(U.load_json(os.path.join(jd, "cache", "src1_words.json")), U.load_json(os.path.join(self.jd, "cache", "src1_words.json")))
        self.assertEqual(json.dumps(cj["candidates"], sort_keys=True), json.dumps(cs["candidates"], sort_keys=True))
        for k in ("windows", "windows_ok", "analysed_s", "words", "candidates", "verdict"): self.assertEqual(joined[k], serial[k], k)
        self.assertEqual(joined["shards"]["missing_windows"], [])

    def test_missing_shard_keeps_the_others(self):
        joined, _, _ = self._shard_all(skip={0}, target=5)
        sh = SH.load(self.mdir); self.assertGreaterEqual(sh["n"], 2)
        self.assertEqual(sorted(joined["shards"]["missing_windows"]), sorted(w["i"] for w in SH.windows_of(sh, 0)))
        self.assertTrue(joined["windows_ok"] >= 1)


class TestPrefetch(unittest.TestCase):
    def test_next_window_downloads_while_current_is_analysed(self):
        log, lock = [], threading.Lock()
        def ev(x):
            with lock: log.append((round(time.time(), 3), x))
        def fetch(src, a, b, out):
            ev(f"fetch{a}+"); time.sleep(0.15); open(out, "wb").close(); ev(f"fetch{a}-"); return {"a": a, "b": b, "path": out}
        def coarse(path): time.sleep(0.05); return {"source": {}, "cuts": [], "audio": {"silences": [], "db_10hz": []}}, None
        def asr(path, c): ev("asr+"); time.sleep(0.2); ev("asr-"); return []
        ws = [{"i": i, "a": float(i * 100), "b": float(i * 100 + 20)} for i in range(3)]
        d = tempfile.mkdtemp()
        rows, errs = WP.analyse(ws, {}, "s", 1000.0, d, fetch, coarse, asr, prefetch=True)
        self.assertEqual([r["status"] for r in rows], ["ok"] * 3); self.assertEqual(errs, [])
        names = [x for _, x in log]
        self.assertLess(names.index("fetch100.0+"), names.index("asr-"))         # window 2's download began before window 1's ASR ended
        self.assertEqual(os.listdir(d), [])                                       # every window file deleted
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
