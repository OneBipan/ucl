"""CPU per step (bulk/cputime.py) and its use in bulk.yml (every timed step writes a cpu row; public copies are numbers only)."""
import json, os, re, subprocess, sys, tempfile, unittest
from bulk import cputime as CT

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WF = os.path.join(REPO, ".github", "workflows", "bulk.yml")


class T(unittest.TestCase):
    def test_parse_times_sums_shell_and_children(self):
        self.assertEqual(CT.parse_times("0m0.010s 0m0.005s\n1m2.500s 0m3.250s\n"), (62.51, 3.25))
        self.assertEqual(CT.parse_times(""), (0.0, 0.0))

    def test_row_and_read_back(self):
        r = CT.row("render", 100.0, "0m0.0s 0m0.0s\n2m0.0s 0m40.0s", now=160.0)
        self.assertEqual(r, "render wall=60.0 user=120.0 sys=40.0 cpu_pct=267")
        d = tempfile.mkdtemp(); p = os.path.join(d, "cpu.txt")
        open(p, "w").write(r + "\nsecret https://x.example/v wall=1\nqa_output wall=5.0 user=4.0 sys=1.0 cpu_pct=100\n")
        s = CT.summary([p])
        self.assertEqual(set(s["steps"]), {"render", "qa_output"}); self.assertNotIn("example", json.dumps(s))
        self.assertEqual(s["total"], {"wall": 65.0, "cpu": 165.0, "cpu_pct": 254})
        with self.assertRaises(ValueError): CT.row("bad name; rm", 0, "")

    def test_real_bash_step_counts_child_cpu(self):
        d = tempfile.mkdtemp(); f = os.path.join(d, "cpu.txt")
        script = (f't0=$(date +%s); python3 -c "sum(i*i for i in range(3000000))"; times > {d}/t; '
                  f'python3 {REPO}/bulk/cputime.py add {f} work "$t0" {d}/t')
        subprocess.run(["bash", "-c", script], check=True, capture_output=True)
        v = CT.read(f)["work"]; self.assertGreater(v["user"], 0.05)

    @unittest.skipUnless(os.path.exists(WF), "tests job sparse checkout has no .github")
    def test_every_timed_step_logs_cpu(self):
        y = open(WF, encoding="utf-8").read()
        timed = re.findall(r'echo "([a-z_]+) \$\(\( \$\(date \+%s\)-t0 \)\)" >> "\$OUT/logs/times\.txt"', y)
        cpu = re.findall(r'cputime\.py" add "\$OUT/logs/cpu\.txt" ([a-z_]+) "\$t0"', y)
        self.assertEqual(timed, cpu); self.assertGreaterEqual(len(timed), 20)
        self.assertIn('cputime.py" json "$OUT/logs/cpu.txt" > "$P/cpu_c$N.json"', y)


if __name__ == "__main__":
    unittest.main()
