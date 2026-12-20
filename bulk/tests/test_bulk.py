"""Unit tests for bulk/ (stdlib only): python -m unittest discover -s bulk/tests -t ."""
import json, os, random, tempfile, unittest
from bulk import discover as D, presets as PR, plan as PL


def words_for(dur, seed=1):
    random.seed(seed); out, t = [], 0.5
    filler = "so the market is moving and we are watching this level right here okay".split()
    while t < dur - 1:
        w = random.choice(filler); out.append({"w": w + ("." if random.random() < 0.12 else ""), "s": round(t, 2), "e": round(t + 0.3, 2)}); t += 0.4
    return out


def inject(words, t, text):
    ws = text.split(); rest = [w for w in words if not (t <= w["s"] < t + 0.4 * len(ws) + 0.2)]
    rest += [{"w": x, "s": round(t + 0.4 * i, 2), "e": round(t + 0.4 * i + 0.3, 2)} for i, x in enumerate(ws)]
    return sorted(rest, key=lambda w: w["s"])


class Discover(unittest.TestCase):
    def setUp(self):
        self.dur = 3600.0; w = words_for(self.dur)
        self.events = [300, 700, 1100, 1500, 1900, 2300, 2700, 3100, 3400, 500, 1300, 2100]
        for i, t in enumerate(self.events):
            w = inject(w, t, ["haha bro you're wrong, that's hilarious!", "I just bought it for $4,500 dollars!", "no way! that's insane!",
                              "let's go! boom! huge!"][i % 4])
        self.words = w; n = int(self.dur) + 1
        rnd = random.Random(2)
        self.sig = {"audio_db": [-30 + rnd.random() for _ in range(n)], "chat_msgs": [rnd.randint(0, 2) for _ in range(n)],
                    "shout": [0.0] * n, "motion": [rnd.random() for _ in range(n)]}
        for t in self.events:
            for k in range(t, t + 5): self.sig["audio_db"][k] = -8; self.sig["shout"][k] = 0.6
            for k in range(t + 4, t + 12): self.sig["chat_msgs"][k] = 25

    def test_many_sized_to_stream(self):
        r = D.discover(self.words, self.dur, self.sig, {})
        self.assertGreaterEqual(r["selected"], 10)                       # >= 10 per hour
        hit = sum(any(c["s"] <= t <= c["e"] for c in r["candidates"]) for t in self.events)
        self.assertGreaterEqual(hit, 11)                                 # the planted moments are found
        for c in r["candidates"]:
            self.assertLessEqual(c["e"] - c["s"], 70 + 1e-6); self.assertGreaterEqual(c["e"] - c["s"], 8)
            self.assertTrue(c["reason"]); self.assertIn("signals", c)

    def test_dedupe(self):
        r = D.discover(self.words, self.dur, self.sig, {})
        cs = r["candidates"]
        for a in cs:
            for b in cs:
                if a is not b: self.assertLessEqual(D._ov(a, b), 0.35 + 1e-9)

    def test_categories_and_money(self):
        r = D.discover(self.words, self.dur, self.sig, {})
        cats = {c["category"] for c in r["candidates"]}
        self.assertTrue({"money", "funny", "shock", "hype"} & cats, cats)
        m = [c for c in r["candidates"] if "$4,500" in " ".join(c["compliance"]["money_exact"])]
        self.assertTrue(m)

    def test_compliance_negative_goes_to_agent(self):
        w = inject(self.words, 1700, "honestly this guy is a scam and a fraud!")
        sig = {k: list(v) for k, v in self.sig.items()}
        for k in range(1700, 1705): sig["audio_db"][k] = -8; sig["shout"][k] = 0.6     # a real moment: words + loud audio
        r = D.discover(w, self.dur, sig, {"compliance": {"negative_patterns": [r"\bscam\b"]}, "floor": 0.0})
        flagged = [c for c in r["candidates"] if not c["compliance"]["ok"]]
        self.assertTrue(flagged); self.assertTrue(all(c["uncertain"] for c in flagged))
        rq = D.agent_request(r, "job", "src")
        self.assertTrue(rq and all(q["field"] == "selection" for q in rq["questions"]))
        self.assertEqual(rq["version"], "ucl-agent-request-1")

    def test_transcript_only_still_works(self):
        r = D.discover(self.words, self.dur, None, {})
        self.assertGreaterEqual(r["selected"], 10)
        self.assertGreaterEqual(sum(any(c["s"] <= t <= c["e"] for c in r["candidates"]) for t in self.events), 10)
        self.assertEqual(r["signals_available"], ["cue"])

    def test_chat_lag(self):
        s = [0.0] * 20; s[10] = 5
        self.assertEqual(D.chat_lagged(s, 6).index(5), 4)


class Presets(unittest.TestCase):
    def test_feedback_bounded_and_preserve(self):
        P = {"framing": {"pan_px_s": 600, "hold_px": 24}, "captions": {"red_cap": 2}, "cuts": {"min_len": 15, "max_len": 60}}
        new, ch = PR.apply_feedback(P, {"verdict": "revise", "reasons": ["framing:pan_too_fast", "captions:too_many_red", "free text"],
                                        "preserve": ["captions"]}, now="t")
        self.assertEqual(new["framing"]["pan_px_s"], 480); self.assertEqual(new["captions"]["red_cap"], 2)
        self.assertEqual(len(ch), 1); self.assertEqual(new["history"][-1]["verdict"], "revise")
        for _ in range(20): new, _ = PR.apply_feedback(new, {"reasons": ["framing:pan_too_fast"]}, now="t")
        self.assertEqual(new["framing"]["pan_px_s"], 200)

    def test_approve_saves_style(self):
        new, _ = PR.apply_feedback({"status": "draft"}, {"verdict": "approve", "clip": "c1"}, {"layout": "cam_top_window"}, now="t")
        self.assertEqual(new["status"], "approved"); self.assertEqual(new["approved"][0]["style"]["layout"], "cam_top_window")

    def test_resolve_fallback(self):
        d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "_default")); json.dump({"x": 1}, open(os.path.join(d, "_default", "facecam_screen.json"), "w"))
        self.assertTrue(PR.path("newcampaign", "facecam_screen", d).endswith("_default/facecam_screen.json"))
        self.assertTrue(PR.path("tjr", "facecam_screen"))


class Plan(unittest.TestCase):
    def test_response_rejects(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "r.json")
        json.dump({"answers": [{"id": "D003-selection", "action": "reject_clip"}, {"id": "D004-selection", "action": "accept"}]}, open(p, "w"))
        self.assertEqual(PL.load_response(p), {"D003"})


if __name__ == "__main__":
    unittest.main()


class QualityNotQuota(unittest.TestCase):
    def test_dead_stream_gives_few(self):
        dur = 3600.0; w = words_for(dur); n = int(dur) + 1; rnd = random.Random(3)
        sig = {"audio_db": [-30 + rnd.random() for _ in range(n)], "chat_msgs": [rnd.randint(0, 2) for _ in range(n)]}
        w = inject(w, 900, "no way that's insane!")              # one word-only spike, nothing else happens
        r = D.discover(w, dur, sig, {})
        self.assertLessEqual(r["selected"], 2)                   # never filled up to 10/h

    def test_length_restore(self):
        clip = {"beats": [{"span": "100.00-102.00", "role": "cause"}, {"span": "120.00-124.00", "role": "payoff"}],
                "dropped": [{"span": "102.00-120.00", "why": "dead air 18 s"}]}
        audio = [-20.0] * 200
        for t in range(102, 112): audio[t] = -80.0                 # quiet, then a loud reaction 112-120
        st, d, add = PL.restore_length(clip, audio, [], 15, 60)
        self.assertEqual(st, "restored"); self.assertGreaterEqual(d, 13.5)
        self.assertTrue(all(a >= 112 for a, b in add))           # the quiet part stays cut



class SmartEdges(unittest.TestCase):
    def setUp(self):
        self.dur = 3600.0; self.w = words_for(self.dur, 4); n = int(self.dur) + 1; rnd = random.Random(5)
        self.sig = {"audio_db": [-30 + rnd.random() for _ in range(n)], "chat_msgs": [rnd.randint(0, 2) for _ in range(n)], "shout": [0.0] * n}

    def test_long_moment_long_clip(self):
        for k in range(1000, 1040): self.sig["audio_db"][k] = -8; self.sig["shout"][k] = 0.6; self.sig["chat_msgs"][k + 6] = 25
        r = D.discover(self.w, self.dur, self.sig, {})
        c = next(c for c in r["candidates"] if c["s"] <= 1020 <= c["e"])
        self.assertGreaterEqual(c["e"] - c["s"], 38)              # a 40 s moment is not cut to a fixed length
        self.assertLessEqual(c["s"], 1001); self.assertGreaterEqual(c["e"], 1039)

    def test_viewer_clip_sets_edges(self):
        for k in range(2000, 2006): self.sig["audio_db"][k] = -8; self.sig["shout"][k] = 0.6
        n = int(self.dur) + 1; vc = [0.0] * n
        for k in range(1985, 2015): vc[k] = 4.0
        self.sig["viewer_clips"] = vc; self.sig["clip_spans"] = [[1985.0, 2015.0, 9000]]
        r = D.discover(self.w, self.dur, self.sig, {})
        c = next(c for c in r["candidates"] if c["s"] <= 2003 <= c["e"])
        self.assertEqual(c["edges"], "viewer clip"); self.assertIn("audience", c["families"])
        self.assertLess(abs(c["s"] - 1985), 6.5); self.assertLess(abs(c["e"] - 2015), 4.5)
