"""Campaign-type layer (presets/_types/<type>/campaign.json) and the registries the spec derives from (2026-12-23).
The frozen fixture holds the resolved specs of commit 52a6f90 (before the type layer): TJR and _default must resolve to the
same value on every key the fixture has, for every footage type; only new keys may appear."""
import hashlib, json, os, unittest
from bulk import spec as SP, overlays as OV, qa_registry as QR, layouts as LY

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures", "spec_before_types_52a6f90.json")
NEW_TOP = {"type", "moments", "render"}                         # new top-level sections
NEW_FRAMING = {"layout_for", "layouts"}               # new framing keys
NEW_KEYS = {"qa.checks.caption_ocr", "qa.checks.output_format", "qa.checks.edge_text"}                 # 2026-12-24: EDL caption OCR check policy (repo renderer only)
# 2026-12-25 text system + output formats + repo-renderer fixes: new keys only (no existing value changes)
NEW_PREFIXES = ("text.", "output.facecam_screen_by_format.", "output.cam_max_share", "title.text", "title.position", "title.x_pct", "title.y_pct",
                "title.auto_avoid", "captions.x_pct", "captions.y_pct", "captions.position_by_format.", "captions.auto_avoid", "captions.mode",
                "captions.max_lines", "captions.max_words", "cuts.ending.snap.", "framing.zoom.min_fit")


def flat(d, p=""):
    out = {}
    for k, v in d.items():
        q = f"{p}.{k}" if p else k
        if isinstance(v, dict) and v: out.update(flat(v, q))
        else: out[q] = v
    return out


class TestTjrIdentical(unittest.TestCase):
    def test_resolved_specs_unchanged_except_new_keys(self):
        F = json.load(open(FIX, encoding="utf-8"))
        self.assertEqual(len(F["specs"]), 2 * (1 + len(SP.FOOTAGE_TYPES)))
        for key, rec in F["specs"].items():
            camp, ft = key.split(":")
            S = SP.resolve(camp, None if ft == "any" else ft)
            reg = S.pop("_registry"); S.pop("_meta")
            a, b = flat(rec["spec"]), flat(S)
            changed = {k: (a[k], b.get(k, "<missing>")) for k in a if b.get(k, KeyError) != a[k]}
            self.assertEqual(changed, {}, f"{key}: resolved values changed")
            for k in b:
                if k in a: continue
                top = k.split(".")[0]
                self.assertTrue(top in NEW_TOP or (top == "framing" and k.split(".")[1] in NEW_FRAMING) or k in NEW_KEYS or k.startswith(NEW_PREFIXES), f"{key}: unexpected new key {k}")
            self.assertEqual(hashlib.sha256(json.dumps(reg, sort_keys=True, ensure_ascii=False).encode()).hexdigest(), rec["registry_sha256"],
                             f"{key}: registry changed")

    def test_tjr_layers_and_type(self):
        S = SP.resolve("tjr", "facecam_screen")
        self.assertEqual(S["type"], "react_facecam_screen")
        lay = [l["layer"] for l in S["_meta"]["layers"]]
        self.assertEqual(lay[:2], ["default", "type"])
        self.assertIn("campaign", lay)
        # 2026-12-25: + min_fit 0.8 (repo renderer only: a too-wide target shown whole; the engine path keeps zoom.min)
        self.assertEqual(S["framing"]["zoom"], {"mode": "fit_content", "max": 2.5, "min": 1.0, "margin_px": 16, "min_fit": 0.8})
        self.assertEqual(SP.not_implemented_enabled(S), [])        # spec_unhonoured unchanged for TJR
        self.assertTrue(S["cuts"]["finish_thought"]["enabled"])
        self.assertFalse(S["captions"]["enabled"])

    def test_tjr_render_spec_route_unchanged(self):
        S = SP.resolve("tjr", "facecam_screen")
        self.assertEqual(S["framing"]["layout_for"], {"facecam_screen": "facecam_screen"})
        self.assertEqual([k for k, v in S["framing"]["layouts"].items() if v.get("enabled")], ["facecam_screen"])


class TestTypes(unittest.TestCase):
    def test_all_types_present_and_valid(self):
        self.assertEqual(set(SP.campaign_types()), {"react_facecam_screen", "irl", "podcast", "gaming", "talking_head", "sports"})
        for t in SP.campaign_types():
            for ft in (None,) + SP.FOOTAGE_TYPES:
                S = SP.resolve("_default", ft, f"type={t}")
                self.assertEqual(S["type"], t)
                self.assertTrue(S["moments"]["enabled"])

    def test_type_order_campaign_wins(self):
        S = SP.resolve("_default", "irl", "type=irl")
        self.assertEqual(S["framing"]["layout_for"]["irl"], "full_frame")
        self.assertTrue(S["framing"]["layouts"]["full_frame"]["enabled"])
        S2 = SP.resolve("_default", "irl", "type=irl,captions.enabled=false")
        self.assertFalse(S2["captions"]["enabled"])                  # run override beats the type

    def test_unknown_type_did_you_mean(self):
        with self.assertRaises(SP.SpecError) as cm: SP.resolve("_default", None, "type=podcst")
        self.assertIn("did you mean 'podcast'", str(cm.exception))

    def test_layout_for_must_be_enabled_and_known(self):
        with self.assertRaises(SP.SpecError) as cm: SP.resolve("_default", None, "framing.layout_for.irl=full_frame")
        self.assertIn("framing.layouts.full_frame.enabled is false", str(cm.exception))
        with self.assertRaises(SP.SpecError) as cm: SP.resolve("_default", None, "framing.layout_for.irl=fullframe")
        self.assertIn("did you mean 'full_frame'", str(cm.exception))
        with self.assertRaises(SP.SpecError) as cm: SP.resolve("_default", None, "framing.layout_for.selfie=fallback")
        self.assertIn("unknown footage type", str(cm.exception))

    def test_geometry_layouts_listed_unhonoured(self):
        S = SP.resolve("_default", "irl", "type=irl")
        un = SP.not_implemented_enabled(S)
        self.assertTrue(any("layout_for.irl=full_frame" in x for x in un), un)

    def test_moments_validation(self):
        with self.assertRaises(SP.SpecError) as cm: SP.resolve("_default", None, "moments.signals.chapters.weight=9")
        self.assertIn("out of range", str(cm.exception))
        off = ",".join(f"moments.signals.{k}.enabled=false" for k in ("viewer_clips", "youtube_heatmap", "chat_velocity", "comment_timestamps",
                                                                     "chapters", "transcript_keywords", "audio_energy"))
        with self.assertRaises(SP.SpecError) as cm: SP.resolve("_default", None, "moments.enabled=true," + off)
        self.assertIn("no signal", str(cm.exception))


class TestRegistries(unittest.TestCase):
    def test_graphic_switches_and_reserved_unchanged(self):
        self.assertEqual(SP.GRAPHIC_SWITCHES, ("name_tag", "meter", "number_pop", "quote_line", "end_card", "progress_bar", "emoji_inline",
                                               "flash", "zoom_punch", "splash_insert"))
        self.assertEqual(SP.NOT_IMPLEMENTED, {
            "watermark.enabled": "watermark not built", "cta.enabled": "CTA overlay not built", "intro_hook.enabled": "intro hook card not built",
            "music.enabled": "music bed not built", "sfx.enabled": "spec control of engine sfx not built", "punch_in.enabled": "punch-in not built",
            "framing.hud_avoid.enabled": "HUD avoidance not built", "compliance.logo_blur": "logo blur not built"})

    def test_every_overlay_switch_is_a_spec_key(self):
        S = SP.resolve("_default", None)
        for o in OV.OVERLAYS:
            self.assertIsInstance(SP.get(S, o["switch"]), bool, o["switch"])
            for q in o["qa"]: self.assertIn(q, QR.ids())

    def test_qa_registry_matches_spec_and_locked(self):
        S = SP.resolve("_default", None)
        self.assertEqual(set(S["qa"]["checks"]), set(QR.ids()) - {"framing_handoff", "framing_fallback"} | {"framing_handoff", "framing_fallback"})
        self.assertEqual(SP.LOCKED_REQUIRED, QR.LOCKED_REQUIRED)
        from bulk import qa_output as Q
        self.assertEqual(Q.LOCKED_REQUIRED, QR.LOCKED_REQUIRED)

    def test_every_layout_has_a_spec_section(self):
        S = SP.resolve("_default", None)
        for n in LY.LAYOUTS:
            if n != "fallback": self.assertIn(n, S["framing"]["layouts"])


if __name__ == "__main__":
    unittest.main()
