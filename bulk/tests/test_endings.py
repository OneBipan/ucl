"""Endings: plan.finish_thought (spec cuts.finish_thought) and output QA 'ending' / 'zoom' / QA policy (stdlib only)."""
import unittest
from bulk import plan as PL, qa_output as Q

FT = {"enabled": True, "when": "unfinished", "max_extend_s": 8.0, "continue_gap_s": 1.5, "stop_gap_s": 1.2}


def W(text, t0=0.0, step=0.4, gaps=None):
    out, t = [], t0
    for i, w in enumerate(text.split()):
        t += (gaps or {}).get(i, 0); out.append({"w": w, "s": round(t, 2), "e": round(t + 0.3, 2)}); t += step
    return out


class FinishThought(unittest.TestCase):
    def clip(self, end): return {"beats": [{"span": f"0.00-{end:.2f}", "role": "payoff", "why": ""}]}

    def test_extends_unfinished_by_whole_sentence(self):
        words = W("we were up big and then it hit the stop because the news came out. then we left.")
        c = self.clip(words[5]["e"])                                  # clip ends on "then" (unfinished)
        added = PL.finish_thought(c, words, 70, FT)
        self.assertEqual(len(added), 1); self.assertTrue(added[0][2].endswith("out."))
        self.assertEqual(float(c["beats"][-1]["span"].split("-")[1]), words[14]["e"])

    def test_finished_ending_untouched(self):
        words = W("that was the trade. now look at this chart here.", gaps={4: 0.5})
        c = self.clip(words[3]["e"]); self.assertEqual(PL.finish_thought(c, words, 70, FT), [])

    def test_continuation_word_extends(self):
        words = W("that was the trade. because nobody saw it coming.")
        c = self.clip(words[3]["e"]); self.assertEqual(len(PL.finish_thought(c, words, 70, FT)), 1)

    def test_stop_gap_and_continue_gap(self):
        words = W("and so we", 0) + W("waited a long time.", 5.0)       # next speech 3.9 s later: not continued
        c = self.clip(words[2]["e"]); self.assertEqual(PL.finish_thought(c, words, 70, FT), [])
        words = W("and so we waited a long time.", gaps={4: 1.5})     # 1.5 s pause inside the sentence = topic break
        c = self.clip(words[2]["e"]); self.assertEqual(PL.finish_thought(c, words, 70, FT), [])

    def test_caps_max_len_and_extension(self):
        words = W("so the thing is " + "word " * 30 + "end.")
        c = self.clip(words[3]["e"])
        self.assertEqual(PL.finish_thought(c, words, 70, dict(FT, max_extend_s=4.0)), [])
        self.assertEqual(PL.finish_thought(c, words, 5.0, FT), [])

    def test_disabled(self):
        words = W("and then it went. ok.")
        self.assertEqual(PL.finish_thought(self.clip(words[1]["e"]), words, 70, dict(FT, enabled=False)), [])


def P(end): return {"director": {"beats": [{"s": 0.0, "e": end}]}}


class EndingCheck(unittest.TestCase):
    def test_conjunction_review(self):
        words = W("we went in and")
        r = Q.ending(P(words[-1]["e"]), words); self.assertEqual(r["status"], "REVIEW"); self.assertIn("unfinished", r["evidence"]["why"])

    def test_no_punct_speech_continues_review(self):
        words = W("we went in hard right now")
        r = Q.ending(P(words[3]["e"]), words); self.assertEqual(r["status"], "REVIEW")

    def test_no_punct_but_pause_pass(self):
        words = W("we went in hard", 0) + W("next.", 5)
        self.assertEqual(Q.ending(P(words[3]["e"]), words)["status"], "PASS")

    def test_sentence_end_pass_and_never_fail(self):
        words = W("we went in hard. and then")
        self.assertEqual(Q.ending(P(words[3]["e"]), words)["status"], "PASS")
        for end in (0.3, 1.0, 2.0): self.assertIn(Q.ending(P(end), words)["status"], ("PASS", "REVIEW", "SKIPPED"))


class ZoomAndPolicy(unittest.TestCase):
    def pl(self, w): return {"video": [{"layout": {"panel": {"win": {"w": w, "h": 700, "pad": False}}}}]}

    def test_zoom_within_spec(self):
        S = {"framing": {"zoom": {"mode": "fit_content", "max": 2.0}}}
        self.assertEqual(Q.zoom_check(self.pl(606), S)["status"], "PASS")
        self.assertEqual(Q.zoom_check(self.pl(500), S)["status"], "FAIL")              # 2.16x > max
        self.assertEqual(Q.zoom_check(self.pl(606), {"framing": {"zoom": {"mode": "none"}}})["status"], "FAIL")
        self.assertEqual(Q.zoom_check(self.pl(1080), None)["status"], "PASS")

    def segpl(self, segs):
        return {"video": [{"layout": {"panel": {"win": {"w": segs[0]["w"], "h": segs[0]["h"], "pad": False, "segs_out": segs}}}}]}

    def test_zoom_per_segment(self):
        S = {"framing": {"zoom": {"mode": "fit_content", "max": 2.5}}}
        ok = [{"t0": 0, "t1": 6, "w": 604, "h": 730, "kind": "Video", "focus": [626, 170, 1170, 507], "target_whole": True},
              {"t0": 6, "t1": 20, "w": 700, "h": 846, "kind": "Column", "focus": [617, 0, 1174, 1080], "target_whole": True}]
        r = Q.zoom_check(self.segpl(ok), S)
        self.assertEqual(r["status"], "PASS"); self.assertEqual(len(r["evidence"]["segments"]), 2)
        self.assertEqual(r["evidence"]["scales"], [1.7881, 1.5429])
        over = [dict(ok[0], w=420), ok[1]]                                                  # 2.57x on one segment
        self.assertEqual(Q.zoom_check(self.segpl(over), S)["status"], "FAIL")
        cut = [dict(ok[0], video_cut=True), ok[1]]
        self.assertEqual(Q.zoom_check(self.segpl(cut), S)["status"], "REVIEW")
        side = [ok[0], dict(ok[1], sidebar_in_window=True)]
        self.assertEqual(Q.zoom_check(self.segpl(side), S)["status"], "REVIEW")
        self.assertEqual(Q.zoom_check(self.segpl(ok), {"framing": {"zoom": {"mode": "none"}}})["status"], "FAIL")

    def test_text_placement(self):
        fr = {"spec_applied": [{"clip": "tjr_c5.mp4", "placement": {"captions": {"level": "seam_band", "band": [663, 862], "over": ["header", "page"]},
                                                                     "title": {"level": "over_seam", "band": [478, 663], "over": ["page"]}}}]}
        self.assertEqual(Q.text_placement(fr, "tjr_c5.mp4")["status"], "PASS")
        fr["spec_applied"][0]["placement"]["captions"]["over"] = ["focus", "page"]
        self.assertEqual(Q.text_placement(fr, "tjr_c5.mp4")["status"], "REVIEW")
        fr["spec_applied"][0]["placement"]["captions"]["over"] = []; fr["spec_applied"][0]["placement"]["title"]["over"] = ["extra"]
        self.assertEqual(Q.text_placement(fr, "tjr_c5.mp4")["status"], "REVIEW")
        self.assertEqual(Q.text_placement({}, "tjr_c5.mp4")["status"], "SKIPPED")

    def test_policy_never_passes(self):
        chk = [{"id": "ending", "status": "REVIEW", "evidence": {}}, {"id": "window_edges", "status": "FAIL", "evidence": {}},
               {"id": "face_in_cam", "status": "FAIL", "evidence": {}}]
        adv = Q.apply_policy(chk, {"qa": {"checks": {"ending": "advisory", "window_edges": "advisory", "face_in_cam": "advisory"}}})
        self.assertEqual(sorted(adv), ["ending", "window_edges"])
        self.assertEqual([c["status"] for c in chk], ["REVIEW", "REVIEW", "FAIL"])     # locked check stays FAIL; none became PASS

    def test_caption_layer_skipped_when_spec_disables(self):
        S = {"captions": {"enabled": False}}
        self.assertEqual(Q.caption_layer({"director": {"beats": []}}, [], {}, S)["status"], "SKIPPED")
        # 2026-12-23 owner: captions off -> caption checks not applicable; captions_exact (shown captions exact) does not require them
        self.assertEqual(Q.caption_layer({"director": {"beats": []}}, [], {"compliance": {"render_checks": ["captions_exact"]}}, S)["status"], "SKIPPED")
        self.assertEqual(Q.caption_layer({"director": {"beats": []}}, [], {"compliance": {"render_checks": ["captions_required"]}}, S)["status"], "REVIEW")
        self.assertEqual(Q.caption_layer({"director": {"beats": []}}, [], {}, None)["status"], "FAIL")     # no spec: unchanged


if __name__ == "__main__":
    unittest.main()


class Refinish(unittest.TestCase):
    def test_extends_once_and_skips_planned(self):
        from bulk.refinish import refinish
        words = [{"w": w, "s": i * 0.4, "e": i * 0.4 + 0.3} for i, w in enumerate("we went in and the price".split())]
        words += [{"w": w, "s": 2.6 + i * 0.4, "e": 2.9 + i * 0.4} for i, w in enumerate("just kept going up.".split())]
        plans = {"items": [{"fid": "f", "answer": {"clips": [{"beats": [{"span": "0.00-2.30"}]}, {"beats": [{"span": "0.00-2.30"}]}]},
                            "meta": [{"rank": 1, "length_fix": {"status": "ok"}}, {"rank": 2, "length_fix": {"finish_thought": []}}]}]}
        spec = {"cuts": {"max_len": 60, "finish_thought": {"enabled": True, "max_extend_s": 8, "continue_gap_s": 1.5, "stop_gap_s": 1.2}}}
        rows = refinish(plans, lambda fid: words, spec)
        self.assertEqual([r["status"] for r in rows], ["extended", "planned_with_it"])
        self.assertAlmostEqual(rows[0]["new_end"], 4.1, delta=0.01)
        self.assertEqual(plans["items"][0]["meta"][0]["length_fix"]["finish_thought_at"], "render (bulk.refinish)")
        rows2 = refinish(plans, lambda fid: words, spec)                 # second pass: no double extension
        self.assertEqual(rows2[0]["status"], "planned_with_it")

    def test_off(self):
        from bulk.refinish import refinish
        plans = {"items": [{"fid": "f", "answer": {"clips": [{"beats": [{"span": "0-2"}]}]}, "meta": [{"rank": 1}]}]}
        self.assertEqual(refinish(plans, lambda f: [], {"cuts": {"finish_thought": {"enabled": False}}})[0]["status"], "off")
