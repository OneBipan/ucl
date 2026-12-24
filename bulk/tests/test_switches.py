"""docs/SWITCHES.md is generated and current; bulk.doctor validates and lists switches (stdlib, no network)."""
import io, os, unittest
from contextlib import redirect_stdout

from bulk import switches as SW, doctor as DR, spec as SP, overlays as OV, qa_registry as QR, layouts as LY
from bulk.moments import SIGNALS


class T(unittest.TestCase):
    def test_switches_doc_is_current(self):
        with open(SW.DOC, encoding="utf-8") as f: cur = f.read()
        self.assertEqual(cur, SW.render(), "docs/SWITCHES.md is stale: run python -m bulk.switches --write")

    def test_doc_lists_every_switch_from_every_registry(self):
        txt = SW.render()
        for k in SW.bool_keys(SP.resolve("_default", None)): self.assertIn(f"| `{k}` |", txt)
        for o in OV.OVERLAYS: self.assertIn(f"`{o['switch']}`", txt)
        for i in QR.ids(): self.assertIn(f"| `{i}` |", txt)
        for n in LY.LAYOUTS: self.assertIn(f"| `{n}` |", txt)
        for s in SIGNALS: self.assertIn(f"| `{s}` |", txt)
        for t in SP.campaign_types(): self.assertIn(f"type:{t}", txt)
        self.assertIn("RESERVED", txt)

    def test_doctor_tjr(self):
        r = DR.check("tjr")
        self.assertTrue(r["ok"]); self.assertEqual(r["type"], "react_facecam_screen")
        self.assertIn("title.enabled", r["on"]); self.assertIn("captions.enabled", r["off"])
        self.assertEqual(r["layouts"]["facecam_screen"]["render"], "bridge")
        self.assertTrue(r["moments"]["enabled"]); self.assertFalse(r["moments"]["signals"]["audio_energy"]["on"])
        self.assertEqual(r["unhonoured"], [])
        buf = io.StringIO()
        with redirect_stdout(buf): rc = DR.main(["tjr"])
        self.assertEqual(rc, 0); self.assertIn("moments (moment-first ingest): ENABLED", buf.getvalue())

    def test_doctor_reports_reserved_geometry_and_invalid(self):
        r = DR.check("_default", "watermark.enabled=true,type=irl")
        self.assertTrue(r["ok"]); self.assertTrue(any("watermark" in x for x in r["unhonoured"]))
        self.assertTrue(any("geometry only" in w for w in r["warnings"]))
        bad = DR.check("_default", "moments.signals.chapters.weight=9")
        self.assertFalse(bad["ok"]); self.assertTrue(bad["errors"])
        with redirect_stdout(io.StringIO()): self.assertEqual(DR.main(["_default", "--overrides", "qa.checks.screen_text=advisory"]), 1)


if __name__ == "__main__":
    unittest.main()
