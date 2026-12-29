"""Visual banned-logo check (bulk/logo_match.py) + its qa_card wiring + card validation. Needs numpy / cv2 / ffmpeg (skips otherwise)."""
import os, shutil, subprocess, tempfile, unittest

from bulk import card as C

try:
    import numpy as np, cv2
    HAVE = shutil.which("ffmpeg") is not None
except ImportError:
    HAVE = False


def base(**kw):
    c = {"slug": "t_card", "type": "gaming", "length": {"min_s": 3, "max_s": 20}}
    c.update(kw); return c


@unittest.skipUnless(HAVE, "numpy / cv2 / ffmpeg not installed")
class LogoMatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = cls.d = tempfile.mkdtemp()
        word = np.zeros((120, 340, 4), np.uint8); word[:] = (40, 180, 60, 255)              # textured word logo on a green badge
        cv2.putText(word, "STAKE", (70, 85), cv2.FONT_HERSHEY_DUPLEX, 2.2, (255, 255, 255, 255), 5)
        cv2.fillPoly(word, [np.array([[35, 20], [45, 50], [70, 50], [50, 68], [58, 98], [35, 80], [12, 98], [20, 68], [0, 50], [25, 50]], np.int32)], (0, 220, 255, 255))
        cls.word = os.path.join(d, "stake.png"); cv2.imwrite(cls.word, word)
        flat = np.zeros((200, 200, 4), np.uint8); cv2.circle(flat, (100, 100), 95, (30, 30, 220, 255), -1)  # flat logo, transparent corners
        cv2.rectangle(flat, (40, 85), (160, 115), (255, 255, 255, 255), -1)
        cls.flat = os.path.join(d, "flat.png"); cv2.imwrite(cls.flat, flat)
        cap = np.zeros((140, 900, 4), np.uint8); cap[:, :, 3] = 255                              # caption-like: white bold words on black
        cv2.putText(cap, "WE MAKE THE STAKES", (10, 100), cv2.FONT_HERSHEY_DUPLEX, 2.4, (255, 255, 255, 255), 7)
        cls.cap = os.path.join(d, "cap.png"); cv2.imwrite(cls.cap, cap)
        src = ["-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=30:duration=6", "-f", "lavfi", "-i", "sine=frequency=330:duration=6"]
        def mk(name, overlays):
            p = os.path.join(d, name); ins, fc, last = [], [], "0:v"
            for k, (img, flt, x, y) in enumerate(overlays):
                ins += ["-i", img]; fc.append(f"[{k + 2}:v]{flt}[l{k}];[{last}][l{k}]overlay={x}:{y}[v{k}]"); last = f"v{k}"
            cmd = ["ffmpeg", "-v", "error", "-y"] + src + ins
            cmd += (["-filter_complex", ";".join(fc), "-map", f"[{last}]", "-map", "1:a"] if fc else ["-map", "0:v", "-map", "1:a"])
            subprocess.run(cmd + ["-t", "6", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", p], check=True)
            return p
        cls.with_logos = mk("with.mp4", [(cls.word, "scale=230:-1,rotate=0.12:c=none:ow=rotw(0.12):oh=roth(0.12)", 700, 300), (cls.flat, "scale=110:-1", 80, 1500)])
        cls.clean = mk("clean.mp4", [(cls.cap, "scale=1000:-1", 40, 1250)])

    def test_finds_rotated_word_logo_and_flat_logo(self):
        from bulk import logo_match as LM
        hits, notes = LM.scan(self.with_logos, 6.0, [self.word, self.flat], n=6)
        self.assertEqual(notes, [])
        self.assertGreaterEqual(len({h["t"] for h in hits.get("stake.png", [])}), 3, hits)
        self.assertTrue(all(h["method"] == "orb" for h in hits["stake.png"]))
        self.assertGreaterEqual(len({h["t"] for h in hits.get("flat.png", [])}), 3, hits)
        x, y, w, h = hits["stake.png"][0]["box"]                       # analysis frame is 720 x 1280: overlay at (700, 300) * 2/3
        self.assertTrue(440 <= x <= 500 and 180 <= y <= 230, hits["stake.png"][0])

    def test_no_false_hit_on_clean_clip_or_caption_words(self):
        from bulk import logo_match as LM
        hits, _ = LM.scan(self.clean, 6.0, [self.word, self.flat], n=6)
        self.assertEqual(hits, {})

    def test_own_drawn_area_masked(self):
        from bulk import logo_match as LM
        mask = [(600, 200, 480, 420, None), (0, 1400, 400, 300, None)]   # 1080 x 1920 px rects over both logos
        hits, _ = LM.scan(self.with_logos, 6.0, [self.word, self.flat], n=6, mask=mask)
        self.assertEqual(hits, {})

    def test_unreadable_logo_is_a_note(self):
        from bulk import logo_match as LM
        bad = os.path.join(self.d, "bad.png"); open(bad, "w").write("not an image")
        hits, notes = LM.scan(self.clean, 6.0, [bad, os.path.join(self.d, "missing.png")], n=2)
        self.assertEqual(hits, {}); self.assertEqual(len(notes), 2)

    def test_qa_card_hard_fails_on_picture(self):
        from bulk import qa_card as QA
        c = C.resolve(base(brand={"ban_logo_files": [self.word], "ban_watermarks": False}))
        v = QA.check(self.with_logos, c)
        self.assertIn("banned_logo", {h["id"] for h in v["hard_fail"]}, v)
        self.assertTrue(any("logo picture 'stake.png'" in h["why"] for h in v["hard_fail"]))
        self.assertGreaterEqual(v["metrics"]["logo_visual"]["stake.png"], 2)


class Validate(unittest.TestCase):
    def test_ban_logo_files_must_exist_or_be_fetched(self):
        e, w = C.validate(base(brand={"ban_logo_files": ["assets/none/logo.png"]}))
        self.assertTrue(any("ban_logo_files" in x for x in e), e)
        e, w = C.validate(base(brand={"ban_logo_files": ["assets/none/logo.png"]}, asset_urls={"assets/none/logo.png": "https://example.com/l.png"}))
        self.assertEqual(e, []); self.assertTrue(any("ban_logo_files" in x for x in w), w)


if __name__ == "__main__":
    unittest.main()
