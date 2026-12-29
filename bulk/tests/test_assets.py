"""Card asset URLs fetched on the runner (bulk/assets.py, `python -m bulk.card assets / asset-pin`). Stdlib, local HTTP server."""
import hashlib, http.server, json, os, shutil, subprocess, sys, tempfile, threading, unittest

from bulk import assets as AS, card as C

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SONG = b"ID3" + bytes(range(256)) * 400          # fake mp3 bytes
SHA = hashlib.sha256(SONG).hexdigest()


class _H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        if self.path.startswith("/song.mp3"):
            self.send_response(200); self.send_header("Content-Type", "audio/mpeg"); self.end_headers(); self.wfile.write(SONG)
        elif self.path.startswith("/page"):
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(b"<!DOCTYPE html><html>sign in</html>")
        else:
            self.send_response(404); self.end_headers()


class Assets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for k in ("NO_PROXY", "no_proxy"):                 # the local test server must not go through a proxy (sandbox / CI env)
            os.environ[k] = ",".join(x for x in (os.environ.get(k), "127.0.0.1", "localhost") if x)
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls): cls.srv.shutdown()

    def setUp(self): self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True)

    def test_url_kinds(self):
        fid = "1AbCdEfGhIjKlMnOpQrStUv"
        want = f"https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t"
        for u in (f"https://drive.google.com/file/d/{fid}/view?usp=sharing", f"https://drive.google.com/open?id={fid}",
                  f"https://drive.google.com/uc?id={fid}&export=download", f"https://drive.usercontent.google.com/download?id={fid}"):
            self.assertEqual(AS.direct_url(u), want, u)
        self.assertIn("dl=1", AS.direct_url("https://www.dropbox.com/s/abc/song.mp3?dl=0"))
        self.assertEqual(AS.direct_url("https://cdn.example.com/a.mp3"), "https://cdn.example.com/a.mp3")
        with self.assertRaises(AS.AssetError): AS.direct_url("file:///etc/passwd")
        with self.assertRaises(AS.AssetError): AS.safe_rel("../x.mp3")
        with self.assertRaises(AS.AssetError): AS.entry({"url": "https://x/a", "sha256": "abc"})

    def test_download_checksum_ok_and_present(self):
        rows = AS.fetch_all({"assets/s/song.mp3": {"url": self.base + "/song.mp3", "sha256": SHA}}, self.d, require_sha=True, cache="")
        self.assertEqual(rows[0]["status"], "downloaded", rows); self.assertEqual(rows[0]["sha256"], SHA)
        with open(os.path.join(self.d, "assets/s/song.mp3"), "rb") as f: self.assertEqual(f.read(), SONG)
        rows = AS.fetch_all({"assets/s/song.mp3": {"url": self.base + "/song.mp3", "sha256": SHA}}, self.d, cache="")
        self.assertEqual(rows[0]["status"], "present")

    def test_mismatch_refused_and_removed(self):
        bad = "0" * 64
        rows = AS.fetch_all({"a/song.mp3": {"url": self.base + "/song.mp3", "sha256": bad}}, self.d, cache="")
        self.assertEqual(rows[0]["status"], "error"); self.assertIn("sha256 mismatch", rows[0]["error"])
        self.assertFalse(os.path.exists(os.path.join(self.d, "a/song.mp3"))); self.assertFalse(os.path.exists(os.path.join(self.d, "a/song.mp3.part")))
        os.makedirs(os.path.join(self.d, "a"), exist_ok=True); open(os.path.join(self.d, "a/song.mp3"), "wb").write(b"wrong file")   # wrong file in place -> replaced
        rows = AS.fetch_all({"a/song.mp3": {"url": self.base + "/song.mp3", "sha256": SHA}}, self.d, cache="")
        self.assertEqual(rows[0]["status"], "downloaded")

    def test_unpinned_html_404(self):
        rows = AS.fetch_all({"a.mp3": self.base + "/song.mp3"}, self.d, require_sha=True, cache="")
        self.assertEqual(rows[0]["status"], "error"); self.assertIn("no sha256", rows[0]["error"])
        rows = AS.fetch_all({"a.mp3": self.base + "/song.mp3"}, self.d, cache="")
        self.assertEqual(rows[0]["status"], "downloaded"); self.assertIn("warning", rows[0])
        rows = AS.fetch_all({"b.mp3": self.base + "/page"}, self.d, cache="")
        self.assertEqual(rows[0]["status"], "error"); self.assertIn("web page", rows[0]["error"]); self.assertFalse(os.path.exists(os.path.join(self.d, "b.mp3")))
        rows = AS.fetch_all({"c.mp3": self.base + "/missing"}, self.d, cache="")
        self.assertEqual(rows[0]["status"], "error"); self.assertNotIn("127.0.0.1", rows[0]["error"])        # no url in logs

    def test_cache_by_sha(self):
        cache = os.path.join(self.d, "cache")
        AS.fetch_all({"x/song.mp3": {"url": self.base + "/song.mp3", "sha256": SHA}}, os.path.join(self.d, "r1"), cache=cache)
        self.assertTrue(os.path.exists(os.path.join(cache, SHA)))
        rows = AS.fetch_all({"x/song.mp3": {"url": "https://unreachable.invalid/song.mp3", "sha256": SHA}}, os.path.join(self.d, "r2"), cache=cache)
        self.assertEqual(rows[0]["status"], "cached")

    def test_pin_and_validate_and_cli(self):
        card = {"slug": "song_card", "type": "music_edit", "audio": {"mode": "song_replace", "song_files": ["assets/song_card/s.mp3"]},
                "asset_urls": {"assets/song_card/s.mp3": self.base + "/song.mp3"}}
        p = os.path.join(self.d, "card.json"); json.dump(card, open(p, "w"))
        e, w = C.validate(C.load(p))
        self.assertEqual(e, [], e); self.assertTrue(any("no sha256 pinned" in x for x in w), w)
        env = dict(os.environ, PYTHONPATH=REPO)
        r = subprocess.run([sys.executable, "-m", "bulk.card", "assets", p, "--require-sha", "--dest", os.path.join(self.d, "rt")], cwd=REPO, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1); self.assertIn("no sha256", r.stdout)
        r = subprocess.run([sys.executable, "-m", "bulk.card", "asset-pin", p, "--dest", os.path.join(self.d, "rt")], cwd=REPO, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.load(open(p))["asset_urls"]["assets/song_card/s.mp3"], {"url": self.base + "/song.mp3", "sha256": SHA})
        r = subprocess.run([sys.executable, "-m", "bulk.card", "assets", p, "--require-sha", "--dest", os.path.join(self.d, "rt2")], cwd=REPO, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout); self.assertEqual(json.loads(r.stdout)["assets"][0]["status"], "downloaded")
        self.assertNotIn("127.0.0.1", r.stdout)
        bad = dict(card, asset_urls={"../x.mp3": "https://a/b"}); e, w = C.validate(bad)
        self.assertTrue(any("asset_urls ../x.mp3" in x for x in e), e)


if __name__ == "__main__":
    unittest.main()
