"""Automatic headings (bulk/plan.clean_heading + bulk/titles): found by the offline render-job simulation 2026-12-25.
1) a fallback title built from the clip's sentences kept a swear word -> the engine director stops the clip ("swear word in
   heading") -> render FAIL; 2) payoff / event / cause are cut at 160 characters by the engine planner and were joined with
   spaces, so a candidate ran from one field into the next and kept the cut word ('... money righ Where the actual ...')."""
import unittest

from bulk import plan, titles as TT

CUT_EVENT = ("Where the actual fuck are we supposed to put our money now? Everyone's trying to sell their house, houses are "
             "down, everything is down. Who is making money righ")[:160]
PAYOFF = "Who is anyone making any sort of money? This is down, just literally all of December, just straight down, bro. Just down, down, down all damn December, bro."


class SwearGate(unittest.TestCase):
    def test_swear_rejected(self):
        for t in ("Where the actual fuck is the money", "This shit went down all December", "He called the chat an asshole twice"):
            v = TT.evaluate(t, None)
            self.assertFalse(v["ok"], t); self.assertTrue(any(r.startswith("swear word") for r in v["reasons"]), v["reasons"])

    def test_starred_and_clean_words_pass_the_swear_rule(self):
        for t in ("Where the actual f*** is our money going", "Passing the class assignment in December", "Classic Dickens style reading"):
            rs = TT.evaluate(t, None)["reasons"]
            if "Dickens" in t: self.assertTrue(any(r.startswith("swear word") for r in rs))     # same reach as the engine rule
            else: self.assertFalse(any(r.startswith("swear word") for r in rs), (t, rs))

    def test_candidates_never_swear(self):
        c = TT.candidates({"spoken": "Where the actual fuck are we supposed to put our money now in December."}, None, None, 5)
        self.assertTrue(all(not TT.SWEAR_RX.search(x["title"]) for x in c), c)


class SpokenEvidence(unittest.TestCase):
    def test_fields_on_own_lines_and_cut_tail_dropped(self):
        self.assertEqual(len(CUT_EVENT), 160)
        ev = plan.spoken_evidence({"payoff": PAYOFF, "event": CUT_EVENT, "cause": CUT_EVENT})
        self.assertEqual(ev.count("\n"), 1)                                 # event == cause kept once
        self.assertNotIn("righ", ev); self.assertTrue(ev.endswith("everything is down."))
        for s in TT._sentences(ev): self.assertFalse(s.endswith("righ"))

    def test_uncut_field_kept_whole(self):
        ev = plan.spoken_evidence({"payoff": "Short payoff with no stop", "event": "", "cause": None})
        self.assertEqual(ev, "Short payoff with no stop")

    def test_clean_heading_picks_clean_title(self):
        c = {"title": "Tjr: Where The Actual Are We Supposed To", "heading": "Tjr: Where The Actual Are We Supposed To",
             "payoff": PAYOFF, "event": CUT_EVENT, "cause": CUT_EVENT, "opening": "heading"}
        pick = plan.clean_heading(c, {}, None, "tjr")
        self.assertTrue(pick); self.assertFalse(TT.SWEAR_RX.search(pick)); self.assertNotIn("righ", pick)
        self.assertEqual(c["heading"], pick); self.assertEqual(c["title"], pick)
        for x in c["title_gate"].get("candidates", []):
            self.assertFalse(TT.SWEAR_RX.search(x["title"])); self.assertNotIn("righ", x["title"].split())


if __name__ == "__main__":
    unittest.main()
