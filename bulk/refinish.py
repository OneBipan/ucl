#!/usr/bin/env python3
"""Render-time endings: re-apply spec cuts.finish_thought (bulk/plan.py finish_thought) to clips that were planned before
it existed (tjr5 plans of 2026-12-20: meta.length_fix has no 'finish_thought'). A clip already planned with it is left
alone (no double extension). Stdlib only; runs on the runner right after the plans are decrypted, in the matrix job (so
the footage segment key covers the extended span) and in each render job (same inputs -> same spans).

usage: python3 -m bulk.refinish <plans.json> <job_dir> <spec.json> [--report out.json]
  plans.json   decrypted jobs/<job>_bulkplans.json (edited in place)
  job_dir      decrypted pack dir (cache/<fid>_words.json)
  spec.json    resolved campaign spec (python3 -m bulk.spec resolve <campaign> any)
Prints only counts and times (the public Actions log never carries transcript text); --report gets the full rows."""
import json, os, sys

from .plan import finish_thought, _span


def _end(clip): return max(_span(b["span"])[1] for b in clip.get("beats") or [{"span": "0-0"}])


def _dur(clip): return round(sum(_span(b["span"])[1] - _span(b["span"])[0] for b in clip.get("beats") or []), 2)


def refinish(plans, words_for, spec):
    """-> rows [{item, clip, status, old_end, new_end, added}] ; edits plans in place (beats, meta.length_fix, edited_s)."""
    cuts = (spec or {}).get("cuts") or {}; ft = cuts.get("finish_thought") or {}
    hi = float(cuts.get("max_len", 60)); rows = []
    for i, it in enumerate(plans.get("items") or []):
        metas = [m for m in it.get("meta") or [] if "rank" in m]
        words = None
        for j, clip in enumerate((it.get("answer") or {}).get("clips") or []):
            m = metas[j] if j < len(metas) else {}
            lf = m.setdefault("length_fix", {}) if m else {}
            row = {"item": i, "clip": j + 1, "old_end": round(_end(clip), 2)}
            if not ft.get("enabled"): rows.append(dict(row, status="off")); continue
            if "finish_thought" in lf: rows.append(dict(row, status="planned_with_it", new_end=row["old_end"])); continue
            if words is None: words = words_for(it.get("fid"))
            if not words: rows.append(dict(row, status="no_words")); continue
            fin = finish_thought(clip, words, hi, ft)
            if m:
                lf["finish_thought"] = fin; lf["finish_thought_at"] = "render (bulk.refinish)"
                if fin: m["edited_s"] = _dur(clip); m["end_before_finish"] = row["old_end"]
            rows.append(dict(row, status="extended" if fin else "kept", new_end=round(_end(clip), 2), added=fin))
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
    for r in rows:                                           # no text in the log
        print(f"refinish item {r['item']} clip {r['clip']}: {r['status']} end {r['old_end']} -> {r.get('new_end', r['old_end'])}"
              + (f" (+{len(r.get('added') or [])} sentence(s))" if r.get("added") else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
