"""QA check registry: every output check (bulk/qa_output.py), in the order it runs, what it measures and whether its
policy can ever be advisory. Pure data (stdlib). bulk/qa_output.py runs its checks in ORDER; bulk/spec.py takes
LOCKED_REQUIRED from here; docs/SWITCHES.md lists the policies; python -m bulk.doctor shows them per campaign.

Policy (spec qa.checks.<id>): required | advisory. There is no off. Advisory only turns a FAIL into REVIEW (never PASS).
LOCKED checks are compliance / hard faults and stay required. QA checks are never weakened to reach PASS.
Add a check: a function in bulk/qa_output.py returning c(id, status, **evidence), an entry here (ORDER position), its
lambda in qa_output.main's table, `qa.checks.<id>: "required"` in presets/_default/campaign.json, a test."""

LOCKED_REQUIRED = ("face_in_cam", "no_black_gap", "caption_layer", "screen_text")   # never advisory

CHECKS = (
    ("face_in_cam", "the creator's live face is in the cam panel"),
    ("no_black_gap", "no black gap / band between or inside panels"),
    ("window_edges", "the window keeps its targets whole (rendered segment, output clock)"),
    ("edge_band", "no flat band at a panel edge, no foreign strip at a side"),
    ("caption_layer", "caption layer matches the spoken words (SKIPPED when captions are off)"),
    ("cut_edges", "no word cut at the clip edges"),
    ("ending", "payoff-aware ending: sentence end, tail, no bleed, fade measured"),
    ("zoom", "zoom-to-focus: scale within max, video whole, no sidebar"),
    ("content_centered", "content column centred with equal margins, no divider / sidebar sliver"),
    ("screen_text", "campaign banned_screen patterns not readable on screen (OCR)"),
    ("text_placement", "title / captions never over a face or the focus target"),
    ("title_text", "hook title supported by speech or screen, not generic"),
    ("face_in_window", "no live face in the lower window (pictures inside page media ignored)"),
)
ORDER = tuple(i for i, _ in CHECKS)
# added by qa_output.main after the table when the framing record asks for them
CONDITIONAL = (("framing_handoff", "router confidence < 0.6: agent handoff"),
               ("framing_fallback", "router found no bridge-rendered shot: engine framing used"),
               ("caption_ocr", "repo renderer EDL: OCR of the caption band matches the EDL cue text"),
               ("output_format", "repo renderer: output format other than 9:16 (QA geometry is 9:16): always REVIEW"),
               ("edge_text", "repo renderer EDL, facecam_screen: no text line cut by a cam / window crop edge left in view"))


def ids():
    return ORDER + tuple(i for i, _ in CONDITIONAL)


def doc(i):
    return dict(CHECKS + CONDITIONAL).get(i, "")
