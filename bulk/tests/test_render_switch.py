"""render.engine switch (spec, layouts registry, doctor, switches doc) and the bulk.yml render_engine input (2026-12-24)."""
import io, os, re, unittest
from contextlib import redirect_stdout
from bulk import spec as SP, doctor as DR, layouts as LY, switches as SW

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestSwitch(unittest.TestCase):
    def test_default_is_engine_everywhere(self):
        for c, _ in [("_default", 0), ("tjr", 0)]:
            S = SP.resolve(c, "facecam_screen")
            self.assertEqual(S["render"]["engine"], "engine"); self.assertFalse(S["render"]["fx"]["enabled"]); self.assertFalse(S["render"]["sfx"]["enabled"])
        self.assertEqual(SP.not_implemented_enabled(SP.resolve("tjr", "facecam_screen")), [])

    def test_bad_value_rejected(self):
        with self.assertRaises(SP.SpecError): SP.resolve("tjr", None, "render.engine=gpu")
        with self.assertRaises(SP.SpecError): SP.resolve("tjr", None, "render.threads=99")

    def test_geometry_layouts_honoured_only_by_repo(self):
        eng = SP.not_implemented_enabled(SP.resolve("_default", None, "type=irl"))
        self.assertTrue(any("full_frame" in x for x in eng))
        rep = SP.not_implemented_enabled(SP.resolve("_default", None, "type=irl,render.engine=repo"))
        self.assertFalse(any("layout geometry" in x for x in rep))
        for n in ("full_frame", "podcast_split", "gaming_facecam", "passthrough", "sports_follow"):
            self.assertFalse(LY.rendered(n)); self.assertTrue(LY.rendered(n, "repo"))
        self.assertTrue(LY.rendered("facecam_screen")); self.assertFalse(LY.rendered("fallback", "repo"))

    def test_fx_and_sfx_switched_on_are_listed(self):
        S = SP.resolve("tjr", None, "render.engine=repo,render.fx.enabled=true,render.fx.punch_in.enabled=true,render.sfx.enabled=true")
        un = SP.not_implemented_enabled(S)
        self.assertTrue(any("punch_in" in x for x in un)); self.assertTrue(any("render.sfx" in x for x in un))
        S = SP.resolve("tjr", None, "render.fx.enabled=true,render.fx.grade.enabled=true")
        self.assertTrue(any("only the repo renderer" in x for x in SP.not_implemented_enabled(S)))

    def test_doctor_repo(self):
        r = DR.check("_default", "type=irl,render.engine=repo")
        self.assertEqual(r["render_engine"], "repo"); self.assertFalse(any("geometry only" in w for w in r["warnings"]))
        self.assertEqual(r["layouts"]["irl"]["render"], "repo")
        r = DR.check("_default", "type=irl")
        self.assertEqual(r["render_engine"], "engine"); self.assertTrue(any("geometry only" in w for w in r["warnings"]))
        with redirect_stdout(io.StringIO()) as b: DR.main(["tjr"])
        self.assertIn("final video: render.engine=engine", b.getvalue())

    def test_switches_doc_has_renderer_section(self):
        txt = SW.render()
        self.assertIn("## Renderer (`render.engine`", txt); self.assertIn("| `render.engine` | engine |", txt)
        self.assertIn("drawn by bulk/render when render.engine=repo", txt)

    @unittest.skipUnless(os.path.exists(os.path.join(REPO, ".github", "workflows", "bulk.yml")), "tests job sparse checkout has no .github")
    def test_workflow_input(self):
        y = open(os.path.join(REPO, ".github", "workflows", "bulk.yml"), encoding="utf-8").read()
        self.assertIn("render_engine:", y); self.assertIn('default: ""', y.split("render_engine:")[1][:400])
        self.assertIn('case "$RENGINE" in ""|engine|repo)', y)
        self.assertEqual(len(re.findall(r"^      [a-z_]+:\n        description", y.split("permissions:")[0], re.M)), 10)   # <= 10 dispatch inputs (10th: finders, 2026-12-29)


if __name__ == "__main__":
    unittest.main()
