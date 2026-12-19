"""Framing regression corpus (framing/corpus/*.json: derived boxes of real streams + expectations). stdlib only.
Every owner rejection or QA miss becomes a new case here, so the same framing bug cannot come back."""
import glob, json, os, unittest
from framing.interface import Box, Sample, Shot, OUT_H
from framing.registry import route

HERE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "corpus")


def load(p):
    c = json.load(open(p))
    smp = [Sample(s["t"], [Box(*r[:4], label=r[4], conf=r[5]) for r in s["regions"]], [Box(*f[:4], "face", f[4]) for f in s["faces"]])
           for s in c["samples"]]
    return c, Shot(c["name"], smp[0].t, smp[-1].t, c["W"], c["H"], smp, c.get("words", []))


class Corpus(unittest.TestCase):
    def test_cases(self):
        files = sorted(glob.glob(os.path.join(HERE, "*.json")))
        self.assertTrue(files, "corpus is empty")
        for p in files:
            c, shot = load(p); e = c["expect"]; r = route(shot)
            with self.subTest(case=c["name"]):
                self.assertEqual(r.footage_type, e["footage_type"])
                if "cam_contains" in e: self.assertTrue(r.cam is not None and r.cam.contains(*e["cam_contains"]), r.cam)
                if e.get("no_gap"): self.assertEqual(r.cam_h + r.window["h"], OUT_H)
                if "native_width" in e: self.assertEqual(r.window["w"], min(e["native_width"], c["W"]))
                if e.get("window_never_over_cam"):
                    for k in r.path: self.assertGreaterEqual(k.x, e.get("cam_x2", r.cam.x2) - 24, (c["name"], k))


if __name__ == "__main__":
    unittest.main()
