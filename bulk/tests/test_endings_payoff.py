"""Payoff-aware endings (bulk/endings.py, spec cuts.ending): end search, reaction, new topic, tail guard, max length,
fades, loop, shrink, refinish on old plans, QA 'ending' strict mode. Synthetic word timings only (stdlib; the ffmpeg
and engine tests skip when those are missing)."""
import json, os, shutil, subprocess, tempfile, unittest
from bulk import endings as EN, qa_output as Q, spec as SP

LEX = EN.lexicon("_default")
SPEC = {"campaign": "_default", "cuts": {"min_len": 1, "max_len": 70, "ending": dict(EN.DEFAULTS, enabled=True)}}


def W(text, t0=0.0, step=0.4, gaps=None):
    """words of `text`, each 0.3 s long every `step` s; gaps {index: extra pause before that word}"""
    out, t = [], t0
    for i, w in enumerate(text.split()):
        t += (gaps or {}).get(i, 0); out.append({"w": w, "s": round(t, 3), "e": round(t + 0.3, 3)}); t += step
    return out


def idx(ws, word, nth=0):
    return [i for i, w in enumerate(ws) if w["w"] == word][nth]


def clip(s, e): return {"beats": [{"span": f"{s:.2f}-{e:.2f}", "role": "payoff", "why": ""}]}


def end_of(c): return float(c["beats"][-1]["span"].split("-")[1])


def spec(**kw):
    S = json.loads(json.dumps(SPEC)); S["cuts"]["ending"].update(kw); return S


class Search(unittest.TestCase):
    def test_dangling_word_extended(self):
        # the ASR put a full stop after a preposition ("into."): still dangling -> extend by the next whole sentence,
        # stop before the new topic
        ws = W("it is so cool to see streamers getting into. this whole trading thing. so anyway let's look at the chart.", gaps={13: 1.0})
        c = clip(0, ws[idx(ws, "into.")]["e"])
        r = EN.apply_to_clip(c, ws, SPEC, LEX)
        thing = ws[idx(ws, "thing.")]
        self.assertEqual(r["status"], "moved"); self.assertTrue(r["complete"])
        self.assertAlmostEqual(r["last_word_end"], thing["e"], places=2)
        self.assertAlmostEqual(end_of(c), thing["e"] + 0.5, places=2)            # tail 0.5 (next speech 1.1 s later)
        self.assertLess(end_of(c), ws[idx(ws, "so", 1)]["s"])

    def test_reaction_included(self):
        ws = W("and then it hit the target. bro no way! okay so next one.", gaps={6: 0.0, 9: 1.5})
        c = clip(0, ws[idx(ws, "target.")]["e"])
        r = EN.apply_to_clip(c, ws, SPEC, LEX)
        way = ws[idx(ws, "way!")]
        self.assertEqual(r["reaction"][0], "words"); self.assertLessEqual(r["reaction"][1], 2.5)
        self.assertAlmostEqual(r["last_word_end"], way["e"], places=2)
        self.assertLess(end_of(c), ws[idx(ws, "okay")]["s"] - 0.08 + 1e-6)

    def test_reaction_audio_burst(self):
        # no words after the punchline, but the per-second audio is loud (laughing): kept up to reaction_max_s
        ws = W("he lost it all.") + W("next clip now.", 8.0)
        e = ws[3]["e"]; db = [-40.0] * 20
        for t in range(1, 4): db[t] = -14.0
        r = EN.apply_to_clip(clip(0, e), ws, SPEC, LEX, audio={"db": db, "laugh": []})
        self.assertEqual(r["reaction"][0], "audio"); self.assertLessEqual(r["last_word_end"] - e, 2.5 + 1e-6)
        r2 = EN.apply_to_clip(clip(0, e), ws, SPEC, LEX)                            # no audio: plain sentence end + tail
        self.assertIsNone(r2["reaction"]); self.assertAlmostEqual(r2["cut"], e + 0.5, places=2)

    def test_new_topic_not_included(self):
        ws = W("we made money. that was the trade okay so let's look at the next chart.", gaps={3: 0.6, 7: 0.15})
        old = ws[idx(ws, "trade")]["e"]
        cands = EN.candidates(ws, 0, old, EN.params(SPEC), LEX)
        chart = next(x for x in cands if x["i"] == idx(ws, "chart."))
        self.assertIn("extends into a new topic / setup", chart["why"])
        c = clip(0, old); r = EN.apply_to_clip(c, ws, SPEC, LEX)
        self.assertAlmostEqual(r["last_word_end"], ws[idx(ws, "money.")]["e"], places=2)
        self.assertLess(end_of(c), ws[idx(ws, "okay")]["s"])

    def test_tail_stops_before_next_speech(self):
        ws = W("the trade worked perfectly today.", 0) + W("okay so next one.", 2.2)
        r = EN.apply_to_clip(clip(0, ws[4]["e"]), ws, SPEC, LEX)
        nxt = ws[5]
        self.assertLessEqual(r["cut"], nxt["s"] - 0.08 + 1e-6)                    # never the first phoneme of the next word
        self.assertGreaterEqual(r["tail"], 0.12)
        ws2 = W("the trade worked.", 0) + W("ok bye.", 1.25)                         # gap 0.15: tail 0.07 < min -> REVIEW
        r2 = EN.apply_to_clip(clip(0, ws2[2]["e"]), ws2, spec(max_extend_s=0.0), LEX)
        self.assertLessEqual(r2["cut"], ws2[3]["s"] - 0.08 + 1e-6); self.assertTrue(any("tail shorter" in x for x in r2["review"]))

    def test_max_length_respected_trim_start(self):
        ws = W("first part goes on for quite a while here. second part starts now and keeps going. done.", gaps={16: 1.0})
        e_old = ws[idx(ws, "and")]["e"]                                             # ends on a conjunction
        S = spec(); S["cuts"]["max_len"] = round(e_old + 0.5, 2)
        c = clip(0, e_old); r = EN.apply_to_clip(c, ws, S, LEX)
        s_new = float(c["beats"][0]["span"].split("-")[0])
        self.assertIsNotNone(r["trim_start"]); self.assertGreaterEqual(s_new, ws[idx(ws, "second")]["s"] - 0.05 - 1e-6)
        self.assertLessEqual(end_of(c) - s_new, S["cuts"]["max_len"] + 1e-6)

    def test_max_length_no_clean_start_keeps_and_reviews(self):
        ws = W("this sentence goes on and on without any break in it and then it ends right here.")
        e_old = ws[idx(ws, "then")]["e"]
        S = spec(trim_start=False); S["cuts"]["max_len"] = round(e_old + 0.3, 2)
        c = clip(0, e_old); r = EN.apply_to_clip(c, ws, S, LEX)
        self.assertTrue(any(x.startswith("limited_by_max_len") for x in r["review"]))
        self.assertLessEqual(end_of(c), S["cuts"]["max_len"] + 1e-6)

    def test_never_trims_below_min_len(self):
        ws = W("short one. and then it goes", gaps={2: 0.5})
        S = spec(); S["cuts"]["min_len"] = ws[-1]["e"] - 0.1
        c = clip(0, ws[-1]["e"]); EN.apply_to_clip(c, ws, S, LEX)
        self.assertGreaterEqual(end_of(c), S["cuts"]["min_len"])

    def test_off_and_no_text_in_rows(self):
        ws = W("we went in and")
        self.assertEqual(EN.apply_to_clip(clip(0, ws[-1]["e"]), ws, spec(enabled=False), LEX)["status"], "off")
        r = EN.apply_to_clip(clip(0, ws[-1]["e"]), ws, SPEC, LEX)
        blob = json.dumps(r)
        for w in ("went", "and"): self.assertNotIn(f'"{w}"', blob)


class Render(unittest.TestCase):
    CMD = ["ffmpeg", "-y", "-i", "a.mp4", "-filter_complex",
           "[0:v]scale=1080:1920[base];[base]null[vo];[0:a]asetpts=PTS-STARTPTS[A0];[A0]anull[ac];"
           "[ac]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,alimiter=limit=0.75:level=false[ao]",
           "-map", "[vo]", "-map", "[ao]", "out.mp4"]

    def test_fade_filter_present(self):
        cmd, rep = EN.add_fades(self.CMD, 20.0, 0.25, 0.0)
        fc = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("alimiter=limit=0.75:level=false,afade=t=out:st=19.750:d=0.250[ao]", fc); self.assertNotIn("fade=t=out:st=19.65", fc)
        cmd, rep = EN.add_fades(self.CMD, 20.0, 0.25, 0.35)
        self.assertIn("null,fade=t=out:st=19.650:d=0.350[vo]", cmd[cmd.index("-filter_complex") + 1]); self.assertIn("vfade", rep)
        with self.assertRaises(ValueError): EN.add_fades(["ffmpeg", "-filter_complex", "[0:a]anull[x]"], 5, 0.25, 0)

    def test_render_cfg_styles(self):
        self.assertEqual(EN.render_cfg(SPEC), {"enabled": True, "style": "clean", "audio_fade_s": 0.25, "video_fade_s": 0.0})
        self.assertEqual(EN.render_cfg(spec(style="fade"))["video_fade_s"], EN.STYLE_FADE_VIDEO_S)
        lp = EN.render_cfg(spec(style="loop")); self.assertEqual((lp["audio_fade_s"], lp["video_fade_s"]), (EN.LOOP_DECLICK_S, 0.0))
        self.assertFalse(EN.render_cfg(spec(enabled=False))["enabled"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg missing")
    def test_fade_audible_in_real_ffmpeg(self):
        d = tempfile.mkdtemp(); out = os.path.join(d, "o.mp4")
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=300:duration=3:sample_rate=48000", "-f", "lavfi", "-i",
               "color=c=gray:s=64x64:d=3:r=25", "-filter_complex", "[1:v]null[vo];[0:a]volume=0.5[ao]", "-map", "[vo]", "-map", "[ao]",
               "-t", "3", "-c:a", "aac", out]
        cmd, _ = EN.add_fades(cmd, 3.0, 0.25, 0.3)
        self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", out, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True).stdout
        import array
        a = array.array("h"); a.frombytes(raw[: len(raw) // 2 * 2])
        rms = lambda x: (sum(v * v for v in x) / max(1, len(x))) ** 0.5
        self.assertLess(rms(a[-480:]), 0.1 * rms(a[16000:24000]))
        shutil.rmtree(d)

    def test_shrink_plan_end(self):
        P = {"duration": 10.0, "video": [{"clips": [{"in": 5, "out": 10, "at": 0}, {"in": 20, "out": 25, "at": 5}],
                                          "layout": {"panel": {"win": {"segs_out": [{"t0": 0, "t1": 6}, {"t0": 6, "t1": 10}]}}}}],
             "audio": {"layers": [{"clips": [{"in": 5, "out": 10, "at": 0}, {"in": 20, "out": 25, "at": 5}]}], "sfx": [{"t": 9.9}], "bleeps": [[9.5, 9.9]]},
             "director": {"beats": [{"s": 5, "e": 10, "at": 0}, {"s": 20, "e": 25, "at": 5}]},
             "graphics": [{"id": "title_box", "t0": 0, "t1": 10.0}, {"id": "flash", "t0": 9.8, "t1": 10.0}],
             "captions": {"words": [{"w": "a", "s": 9.0, "e": 9.6}, {"w": "b", "s": 9.7, "e": 9.9}]}}
        self.assertEqual(EN.shrink_plan_end(P, 9.6), 0.4)
        self.assertEqual(P["video"][0]["clips"][-1]["out"], 24.6); self.assertEqual(P["audio"]["layers"][0]["clips"][-1]["out"], 24.6)
        self.assertEqual(P["director"]["beats"][-1]["e"], 24.6); self.assertEqual(P["duration"], 9.6)
        self.assertEqual([g["id"] for g in P["graphics"]], ["title_box"]); self.assertEqual(P["graphics"][0]["t1"], 9.6)
        self.assertEqual([w["w"] for w in P["captions"]["words"]], ["a"]); self.assertEqual(P["audio"]["sfx"], [])
        self.assertEqual(P["video"][0]["layout"]["panel"]["win"]["segs_out"][-1]["t1"], 9.6)
        self.assertEqual(EN.shrink_plan_end(P, 12.0), 0.0)                       # never grows

    def test_loop_pick(self):
        P = EN.params(spec(style="loop"))
        first = bytes(range(0, 250, 5)) * 4
        frames = lambda t: first if t < 0.01 or abs(t - 9.67) < 0.05 else bytes(reversed(first))
        r = EN.loop_pick(10.0, 9.4, None, P, frames)
        self.assertTrue(r["ok"]); self.assertAlmostEqual(r["end"], 9.7, delta=0.07)
        r = EN.loop_pick(10.0, 9.4, None, P, lambda t: first if t < 0.01 else bytes(reversed(first)))
        self.assertFalse(r["ok"]); self.assertIn("clean ending used", r["why"])
        self.assertFalse(EN.loop_pick(10.0, None, None, P, lambda t: first)["ok"])

    def test_bridge_wraps_engine_build_ffmpeg(self):
        try:
            import editplan
        except Exception: self.skipTest("engine source not on the path")
        from bulk import render_bridge as RB
        b0 = editplan.build_ffmpeg
        try:
            RB.STATE.pop("ending_cfg", None)
            editplan.build_ffmpeg = lambda plan, out, *k, **kw: list(self.CMD)
            RB.install_endings(SPEC)
            RB.STATE["ending_cur"] = er = {"enabled": True, "audio_fade_s": 0.25, "video_fade_s": 0.0}
            cmd = editplan.build_ffmpeg({"duration": 12.0, "video": []}, "x.mp4")
            self.assertIn("afade=t=out:st=11.750:d=0.250[ao]", cmd[cmd.index("-filter_complex") + 1])
            self.assertTrue(er["applied"]); self.assertEqual(er["D_rendered"], 12.0)
        finally:
            editplan.build_ffmpeg = b0; RB.STATE["ending_cur"] = None


def QP(beats): return {"director": {"beats": [{"s": s, "e": e, "at": a} for s, e, a in beats]}}


FADE = {"enabled": True, "applied": True, "audio_fade_s": 0.25, "video_fade_s": 0.0, "style": "clean", "filters": {"afade": "afade=t=out:st=9.75:d=0.25"}}


class QAEnding(unittest.TestCase):
    def test_pass_only_when_all_hold(self):
        ws = W("we closed the trade for a win.", 0) + W("next.", 4.0)
        e = ws[6]["e"] + 0.5
        r = Q.ending(QP([(0, e, 0)]), ws, SPEC, FADE)
        self.assertEqual(r["status"], "PASS", r); self.assertNotIn("last", r["evidence"])        # no word text in evidence
        self.assertEqual(Q.ending(QP([(0, ws[6]["e"] + 0.02, 0)]), ws, SPEC, FADE)["status"], "REVIEW")    # no tail
        self.assertIn("audio fade", Q.ending(QP([(0, e, 0)]), ws, SPEC, None)["evidence"]["why"])        # no fade report
        self.assertEqual(Q.ending(QP([(0, e, 0)]), ws, SPEC, dict(FADE, applied=False))["status"], "REVIEW")

    def test_dangling_with_asr_period_reviews(self):
        ws = W("streamers getting into.", 0) + W("it.", 2.5)
        r = Q.ending(QP([(0, ws[2]["e"] + 0.5, 0)]), ws, SPEC, FADE)
        self.assertEqual(r["status"], "REVIEW"); self.assertIn("dangling", r["evidence"]["why"])
        self.assertEqual(Q.ending(QP([(0, ws[2]["e"] + 0.05, 0)]), ws)["status"], "PASS")       # legacy check (spec off) let it through

    def test_bleed_reviews(self):
        ws = W("that was it.", 0) + W("so", 1.3)
        r = Q.ending(QP([(0, 1.27, 0)]), ws, SPEC, FADE)
        self.assertEqual(r["status"], "REVIEW"); self.assertIn("bleed", r["evidence"]["why"])

    def test_measured_audio(self):
        ws = W("we closed the trade for a win.", 0) + W("next.", 4.0); e = ws[6]["e"] + 0.5
        good = {"final_db": -70.0, "prefade_db": -45.0, "tail_db": -48.0, "speech_db": -18.0}
        self.assertEqual(Q.ending(QP([(0, e, 0)]), ws, SPEC, FADE, good)["status"], "PASS")
        loud = dict(good, tail_db=-16.0)
        self.assertIn("speech level", Q.ending(QP([(0, e, 0)]), ws, SPEC, FADE, loud)["evidence"]["why"])
        meta = {"length_fix": {"ending": {"reaction": ["audio", 1.2]}}}
        self.assertEqual(Q.ending(QP([(0, e, 0)]), ws, SPEC, FADE, loud, meta)["status"], "PASS")   # a kept reaction may be loud
        nofade = dict(good, final_db=-20.0, prefade_db=-21.0)
        self.assertIn("fade not measurable", Q.ending(QP([(0, e, 0)]), ws, SPEC, FADE, nofade)["evidence"]["why"])


class Wiring(unittest.TestCase):
    def test_refinish_applies_ending_to_old_plans_once(self):
        from bulk.refinish import refinish
        ws = W("we went in and the price kept going up. bro no way! anyway next chart.", gaps={13: 1.4})
        old_end = ws[idx(ws, "and")]["e"]
        plans = {"items": [{"fid": "f", "answer": {"clips": [{"beats": [{"span": f"0.00-{old_end:.2f}"}]}]}, "meta": [{"rank": 1, "length_fix": {"status": "ok"}}]}]}
        S = spec(); S["cuts"]["finish_thought"] = {"enabled": True, "max_extend_s": 8, "continue_gap_s": 1.5, "stop_gap_s": 1.2}
        rows = refinish(plans, lambda f: ws, S)
        self.assertEqual(rows[0]["status"], "extended"); self.assertEqual(rows[0]["ending"], "moved")
        lf = plans["items"][0]["meta"][0]["length_fix"]; self.assertEqual(lf["ending_at"], "render (bulk.refinish)")
        self.assertAlmostEqual(lf["ending"]["last_word_end"], ws[idx(ws, "way!")]["e"], places=2)       # reaction kept
        self.assertLess(rows[0]["new_end"], ws[idx(ws, "anyway")]["s"])
        self.assertEqual(refinish(plans, lambda f: ws, S)[0]["ending"], "planned_with_it")
        off = spec(enabled=False); self.assertEqual(refinish(json.loads(json.dumps(plans)), lambda f: ws, off)[0]["ending"], "off")

    def test_spec_keys_switch_and_validation(self):
        S = SP.resolve("tjr", "facecam_screen")
        self.assertTrue(S["cuts"]["ending"]["enabled"]); self.assertEqual(S["cuts"]["ending"]["style"], "clean")
        S = SP.resolve("tjr", "facecam_screen", "cuts.ending.enabled=false,cuts.ending.style=fade,cuts.ending.video_fade_s=0.4")
        self.assertFalse(S["cuts"]["ending"]["enabled"]); self.assertEqual(S["cuts"]["ending"]["video_fade_s"], 0.4)
        for bad in ("cuts.ending.style=wipe", "cuts.ending.tail_s=9", "cuts.ending.min_tail_s=0.8,cuts.ending.tail_s=0.3"):
            with self.assertRaises(SP.SpecError): SP.resolve("tjr", "facecam_screen", bad)


if __name__ == "__main__":
    unittest.main()
