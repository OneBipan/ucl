"""Font installer (offline, injected fetch) and the zoomed window filter string (stdlib only)."""
import hashlib, json, os, shutil, tempfile, unittest
from bulk import fonts as FO, render_bridge as RB


class Fonts(unittest.TestCase):
    def test_ok_bad_hash_and_failure(self):
        d = tempfile.mkdtemp(); man = os.path.join(d, "m.json"); good = b"font-bytes"
        json.dump({"fonts": [{"family": "A", "file": "a.ttf", "url": "u1", "sha256": hashlib.sha256(good).hexdigest()},
                             {"family": "B", "file": "b.ttf", "url": "u2", "sha256": "0" * 64},
                             {"family": "C", "file": "c.ttf", "url": "u3", "sha256": "0" * 64}]}, open(man, "w"))
        def fetch(url, p):
            if url == "u3": raise OSError("network down")
            open(p, "wb").write(good)
        st = FO.install(os.path.join(d, "fonts"), man, os.path.join(d, "dl"), fetch)
        self.assertEqual([f["status"] for f in st["fonts"]], ["ok", "skipped", "skipped"])
        self.assertTrue(os.path.exists(os.path.join(d, "fonts", "a.ttf"))); self.assertFalse(os.path.exists(os.path.join(d, "fonts", "b.ttf")))
        shutil.rmtree(d)

    def test_manifest_pinned_and_open_licence(self):
        M = json.load(open(FO.MANIFEST, encoding="utf-8"))
        for f in M["fonts"]:
            self.assertEqual(len(f["sha256"]), 64); self.assertIn(f["licence"], ("OFL-1.1", "Apache-2.0"))
            self.assertTrue(f.get("repo_file"), f["id"])                       # vendored: the runner never downloads
            if f.get("url"): self.assertTrue(f["url"].startswith("https://"))


class WindowFilter(unittest.TestCase):
    def test_zoomed_static(self):
        f = RB.window_filter("c2", "game", {"x": 602, "y": 34, "w": 606, "h": 732}, 1306)
        self.assertEqual(f, ["[c2]crop=606:732:602:34,scale=1080:1306:flags=lanczos,setsar=1[game]"])

    def test_pan_expression(self):
        f = RB.window_filter("c2", "game", {"x": 0, "y": 0, "w": 606, "h": 732}, 1306, [(0.0, 602, 34), (2.0, 700, 34)])[0]
        self.assertIn("crop=606:732:'if(lt(t\\,0.000)\\,602\\,", f); self.assertIn(":34,scale=1080:1306", f)

    def test_legacy_view(self):
        v = RB.legacy_view({"framing": {"follow": {"pan_px_s": 500, "hold_px": 30}, "cam": {"max_frac": 0.4}}, "captions": {"style": "boxed"}})
        self.assertEqual(v["framing"], {"pan_px_s": 500, "hold_px": 30, "max_cam_frac": 0.4}); self.assertEqual(v["captions"]["style"], "boxed")


if __name__ == "__main__":
    unittest.main()
