#!/usr/bin/env python3
"""Render-time endings: re-apply spec cuts.finish_thought (bulk/plan.py finish_thought) and then the payoff-aware ending
search + tail (spec cuts.ending, bulk/endings.py) to clips that were planned before they existed (tjr5 plans of 2026-12-20:
meta.length_fix has neither 'finish_thought' nor 'ending'). A clip already planned with one is left alone for that step (no
double extension). The render-only ending uses the plaintext word timings of the decrypted pack only (no audio series on
the runner at this point), so the matrix job and every render job compute identical spans. Stdlib only; runs on the runner right after the plans are decrypted, in the matrix job (so
the footage segment key covers the extended span) and in each render job (same inputs -> same spans).

usage: python3 -m bulk.refinish <plans.json> <job_dir> <spec.json> [--report out.json]
  plans.json   decrypted jobs/<job>_bulkplans.json (edited in place)
  job_dir      decrypted pack dir (cache/<fid>_words.json)
  spec.json    resolved campaign spec (python3 -m bulk.spec resolve <campaign> any)
Prints only counts and times (the public Actions log never carries transcript text); --report gets the full rows."""
import json, os, sys

from .plan import finish_thought, _span
from . import endings as EN


def _end(clip): return max(_span(b["span"])[1] for b in clip.get("beats") or [{"span": "0-0"}])


def _dur(clip): return round(sum(_span(b["span"])[1] - _span(b["span"])[0] for b in clip.get("beats") or []), 2)


def refinish(plans, words_for, spec):
    """-> rows [{item, clip, status, old_end, new_end, added}] ; edits plans in place (beats, meta.length_fix, edited_s)."""
    cuts = (spec or {}).get("cuts") or {}; ft = cuts.get("finish_thought") or {}
    hi = float(cuts.get("max_len", 60)); lo = float(cuts.get("min_len", 0)); rows = []
    en_on = EN.params(spec).get("enabled"); lex = EN.lexicon((spec or {}).get("campaign") or "_default") if en_on else None
    for i, it in enumerate(plans.get("items") or []):
        metas = [m for m in it.get("meta") or [] if "rank" in m]
        words = None
        for j, clip in enumerate((it.get("answer") or {}).get("clips") or []):
            m = metas[j] if j < len(metas) else {}
            lf = m.setdefault("length_fix", {}) if m else {}
            row = {"item": i, "clip": j + 1, "old_end": round(_end(clip), 2)}
            if not ft.get("enabled"): row["status"] = "off"
            elif "finish_thought" in lf: row.update(status="planned_with_it", new_end=row["old_end"])
            else:
                if words is None: words = words_for(it.get("fid"))
                if not words: row["status"] = "no_words"
                else:
                    fin = finish_thought(clip, words, hi, ft)
                    if m:
                        lf["finish_thought"] = fin; lf["finish_thought_at"] = "render (bulk.refinish)"
                        if fin: m["edited_s"] = _dur(clip); m["end_before_finish"] = row["old_end"]
                    row.update(status="extended" if fin else "kept", new_end=round(_end(clip), 2), added=fin)
            # payoff-aware ending + tail (spec cuts.ending)
            if not en_on: row["ending"] = "off"
            elif "ending" in lf: row["ending"] = "planned_with_it"
            else:
                if words is None: words = words_for(it.get("fid"))
                er = EN.apply_to_clip(clip, words or [], spec, lex, hi, lo)
                if m:
                    lf["ending"] = er; lf["ending_at"] = "render (bulk.refinish)"
                    if er.get("status") == "moved": m["edited_s"] = _dur(clip)
                row["ending"] = er.get("status"); row["ending_row"] = er
                row["new_end"] = round(_end(clip), 2)
            rows.append(row)
    return rows


def main(a):
    rep = None
    if "--report" in a: k = a.index("--report"); rep = a[k + 1]; del a[k:k + 2]
    pp, jd, sp = a[:3]
    plans = json.load(open(pp, encoding="utf-8")); spec = json.load(open(sp, encoding="utf-8")) if os.path.exists(sp) else {}
    def words_for(fid):
        p = os.path.join(jd, "cache", f"{fid}_words.json")
        if not os.path.exists(p): return []
        w = json.load(open(p, encoding="utf-8")); w = w.get("words", []) if isinstance(w, dict) else w
        return sorted(w, key=lambda x: x["s"])
    rows = refinish(plans, words_for, spec)
    json.dump(plans, open(pp, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    if rep: json.dump(rows, open(rep, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    for r in rows:                                           # no text in the log: counts, times, scores, word classes
        er = r.get("ending_row") or {}
        print(f"refinish item {r['item']} clip {r['clip']}: finish {r['status']} ending {r.get('ending')} end {r['old_end']} -> {r.get('new_end', r['old_end'])}"
              + (f" (+{len(r.get('added') or [])} sentence(s))" if r.get("added") else "")
              + (f" tail {er.get('tail')} s score {er.get('score')} last={er.get('last_class')} complete={er.get('complete')}"
                 f"{' reaction ' + str(er['reaction'][1]) + ' s' if er.get('reaction') else ''}"
                 f"{' trim_start ' + str(er['trim_start']['old']) + '->' + str(er['trim_start']['new']) if er.get('trim_start') else ''}"
                 f"{' REVIEW ' + str(len(er.get('review') or [])) if er.get('review') else ''}" if er else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
