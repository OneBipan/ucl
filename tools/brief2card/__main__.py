"""brief2card CLI.

  python -m tools.brief2card one  <brief.txt> [--out card.json] [--questions q.json] [--answers a.json]
  python -m tools.brief2card batch <brief_dir> <out_dir> [--answers answers_dir]
  python -m tools.brief2card validate [--v0] <card.json>...

batch writes <out_dir>/<slug>.json (P1 card), <out_dir>/card1/<slug>.json (the same card in core-engine's card-1
format, P1-only fields listed in its `gaps`), <out_dir>/questions/<slug>.questions.json and <out_dir>/_summary.json
(gap counts, bucket per card). With --answers, <answers_dir>/<slug>.answers.json is merged before validation.
Exit code 1 when any card fails schema validation (p1 view).
"""
import argparse
import collections
import json
import os
import sys

from .capabilities import bucket, missing, needs
from .extract import extract, gaps_of, merge_answers
from .parse import parse
from .card1 import to_card1, validate_card1
from .validate import validate


def slug_for(path):
    """File name -> slug: '__' -> '_', lower case, at most 64 chars (card-1's slug limit), cut at a '-' boundary."""
    s = os.path.splitext(os.path.basename(path))[0].replace("__", "_").lower()
    if len(s) > 64:
        s = s[:64].rsplit("-", 1)[0].rstrip("-_")
    return s


def convert(path, answers=None):
    slug = slug_for(path)
    with open(path, encoding="utf-8") as f:
        b = parse(f.read(), slug=slug)
    card, q = extract(b)
    if answers:
        unexpressed = [g for g in card.get("gaps", []) if not g.get("covered_by_p1")]
        card = merge_answers(card, answers)
        card["needs"] = needs(card, b)
        card["gaps"] = gaps_of(card) + unexpressed
    return card, q


def _dump(obj, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
        f.write("\n")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="brief2card")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a1 = sub.add_parser("one"); a1.add_argument("brief"); a1.add_argument("--out"); a1.add_argument("--questions"); a1.add_argument("--answers")
    a2 = sub.add_parser("batch"); a2.add_argument("brief_dir"); a2.add_argument("out_dir"); a2.add_argument("--answers")
    a3 = sub.add_parser("validate"); a3.add_argument("--v0", action="store_true"); a3.add_argument("cards", nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "one":
        ans = json.load(open(a.answers)) if a.answers else None
        card, q = convert(a.brief, ans)
        errs = validate(card)
        if a.out:
            _dump(card, a.out)
        else:
            print(json.dumps(card, indent=1, ensure_ascii=False))
        if a.questions:
            _dump(q, a.questions)
        for e in errs:
            print("SCHEMA", e, file=sys.stderr)
        return 1 if errs else 0
    if a.cmd == "validate":
        bad = 0
        for p in a.cards:
            e = validate(json.load(open(p)), "v0" if a.v0 else "p1")
            print(("OK   " if not e else "FAIL ") + p)
            for x in e:
                print("     " + x)
            bad += bool(e)
        return 1 if bad else 0
    files = sorted(f for f in os.listdir(a.brief_dir) if f.endswith((".md", ".txt")))
    gap_count, gap_ev = collections.Counter(), {}
    rows, bad = [], 0
    for fn in files:
        slug = slug_for(fn)
        ans = None
        if a.answers:
            ap_ = os.path.join(a.answers, slug + ".answers.json")
            if os.path.exists(ap_):
                ans = json.load(open(ap_))
        card, q = convert(os.path.join(a.brief_dir, fn), ans)
        errs = validate(card)
        bad += bool(errs)
        _dump(card, os.path.join(a.out_dir, card["slug"] + ".json"))
        _dump(q, os.path.join(a.out_dir, "questions", card["slug"] + ".questions.json"))
        c1 = to_card1(card, rel_prefix="../")
        c1_errs = validate_card1(c1)
        _dump(c1, os.path.join(a.out_dir, "card1", card["slug"] + ".json"))
        for g in card.get("gaps", []):
            gap_count[g["code"]] += 1
            gap_ev.setdefault(g["code"], g.get("evidence", ""))
        rows.append({"slug": card["slug"], "type": card.get("type"), "bucket": bucket(card["needs"]),
                     "missing": missing(card["needs"]), "questions": len(q["questions"]), "schema_errors": errs,
                     "card1_errors": c1_errs})
    _dump({"cards": len(rows), "schema_failures": bad,
           "gaps": [{"code": k, "briefs": v, "example": gap_ev[k]} for k, v in gap_count.most_common()],
           "rows": rows}, os.path.join(a.out_dir, "_summary.json"))
    print(f"{len(rows)} cards, {bad} schema failures -> {a.out_dir}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
