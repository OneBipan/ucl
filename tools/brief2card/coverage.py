"""Coverage of a set of cards against the core (capabilities.STATUS), extrapolated to a campaign list.

  python -m tools.brief2card.coverage <cards_dir> <live_campaigns.csv> <briefs_dir> [--json out.json]

Strata (ClippingAlpha label x name heuristic of the CSV; every live campaign falls in exactly one):
  MUSIC | UGC | LOGO | CLIP-creator (creator / trading / gambling) | CLIP-brand | CLIP-movie | CLIP-podcast |
  CLIP-gaming | CLIP-other (music-named, sports, repost, slideshow, logo-named clipping)
Each sampled brief (matched to the CSV by its ClippingAlpha URL) stands for count(stratum) / briefs(stratum) live
campaigns. Cards without a CSV match (the owner's own campaigns) are reported but not weighted.
"""
import argparse
import collections
import csv
import glob
import json
import os

from .capabilities import LABEL, ORDER, STATUS, STATUS_WIP, bucket

BUCKETS = ("full", "small", "medium", "cant")


def stratum(ca_type, heur):
    if ca_type in ("MUSIC", "UGC", "LOGO"):
        return ca_type
    return {"creator_personal_brand_other": "CLIP-creator", "trading_crypto_finance": "CLIP-creator",
            "gambling_casino": "CLIP-creator", "brand_product": "CLIP-brand", "movie_tv_anime": "CLIP-movie",
            "podcast_interview": "CLIP-podcast", "gaming": "CLIP-gaming"}.get(heur, "CLIP-other")


def load(cards_dir, csv_path, briefs_dir):
    rows = list(csv.DictReader(open(csv_path, encoding="utf-8")))
    by_url = {r["clippingalpha_url"]: r for r in rows}
    live = collections.Counter(stratum(r["ca_type"], r["heuristic_type"]) for r in rows)
    cards = []
    for p in sorted(glob.glob(os.path.join(cards_dir, "*.json"))):
        if os.path.basename(p).startswith("_"):
            continue
        c = json.load(open(p, encoding="utf-8"))
        r = by_url.get(c.get("url"))
        c["_stratum"] = stratum(r["ca_type"], r["heuristic_type"]) if r else None
        cards.append(c)
    samp = collections.Counter(c["_stratum"] for c in cards if c["_stratum"])
    for c in cards:
        s = c["_stratum"]
        c["_w"] = live[s] / samp[s] if s and samp[s] else 0.0
    return rows, live, samp, cards


def summarize(cards, live, samp, status=STATUS):
    out = {"strata": {}, "total_live": sum(live.values())}
    tot = collections.Counter()
    for s in sorted(live):
        cs = [c for c in cards if c["_stratum"] == s]
        b = collections.Counter(bucket(c["needs"], status) for c in cs)
        est = {k: round(live[s] * b[k] / max(1, len(cs)), 1) for k in BUCKETS}
        for k in BUCKETS:
            tot[k] += est[k]
        out["strata"][s] = {"live": live[s], "briefs": len(cs), "briefs_by_bucket": {k: b[k] for k in BUCKETS}, "est_live_by_bucket": est}
    out["est_live_total"] = {k: round(tot[k], 1) for k in BUCKETS}
    out["est_live_pct"] = {k: round(100 * tot[k] / out["total_live"], 1) for k in BUCKETS}
    sampled = [c for c in cards if c["_stratum"]]
    b = collections.Counter(bucket(c["needs"], status) for c in sampled)
    out["briefs_total"] = len(sampled)
    out["briefs_by_bucket"] = {k: b[k] for k in BUCKETS}
    return out


def rank_missing(cards, status=STATUS, top=10, sizes=("S", "M")):
    """Greedy: repeatedly add the missing capability that unlocks (makes every need met) the most weighted
    campaigns; ties / zero-unlock steps fall back to the capability needed by the most remaining weight.
    Only capabilities whose size is in `sizes` are candidates (default: engine work S / M; 'cant' blockers are
    listed separately by outside_blockers())."""
    st = dict(status)
    sampled = [c for c in cards if c["_stratum"]]
    need_w = collections.Counter()
    need_n = collections.Counter()
    for c in sampled:
        for k in c["needs"]:
            if st.get(k, "M") != "built":
                need_w[k] += c["_w"]
                need_n[k] += 1
    ranking, unlocked_total = [], 0.0

    def ok(c):
        return all(st.get(k, "M") == "built" for k in c["needs"])
    base = sum(c["_w"] for c in sampled if ok(c))
    for _ in range(top):
        cand = [k for k in need_w if st.get(k, "M") != "built" and status.get(k, "M") in sizes]
        if not cand:
            break
        best, best_gain, best_n = None, -1, 0
        for k in cand:
            st2 = dict(st, **{k: "built"})
            locked = [c for c in sampled if not ok(c)]
            gain_cs = [c for c in locked if all(st2.get(x, "M") == "built" for x in c["needs"])]
            gain = sum(c["_w"] for c in gain_cs)
            key = (gain, need_w[k])
            if best is None or key > (best_gain, need_w[best]):
                best, best_gain, best_n = k, gain, len(gain_cs)
        unlocked_total += best_gain
        ranking.append({"capability": best, "label": LABEL.get(best, best), "size": status.get(best, "M"),
                        "needed_by_briefs": need_n[best], "needed_by_live_est": round(need_w[best]),
                        "unlocks_briefs_now": best_n, "unlocks_live_est_now": round(best_gain),
                        "cumulative_full_live_est": round(base + unlocked_total)})
        st[best] = "built"
    return ranking, round(base)


def outside_blockers(cards, status=STATUS):
    sampled = [c for c in cards if c["_stratum"]]
    out = []
    for k, v in status.items():
        if v != "cant":
            continue
        cs = [c for c in sampled if k in c["needs"]]
        only = [c for c in cs if all(status.get(x, "M") != "cant" or x == k for x in c["needs"])]
        if cs:
            out.append({"capability": k, "label": LABEL.get(k, k), "briefs": len(cs), "live_est": round(sum(c["_w"] for c in cs)),
                        "sole_outside_blocker_briefs": len(only), "sole_outside_blocker_live_est": round(sum(c["_w"] for c in only))})
    return sorted(out, key=lambda x: -x["live_est"])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cards_dir"); ap.add_argument("csv"); ap.add_argument("briefs_dir"); ap.add_argument("--json")
    a = ap.parse_args(argv)
    rows, live, samp, cards = load(a.cards_dir, a.csv, a.briefs_dir)
    cur = summarize(cards, live, samp)
    # sensitivity: in-app sound attached by the owner at posting time (manual step) instead of 'cant'
    manual = summarize(cards, live, samp, dict(STATUS, in_app_sound_attach="built"))
    ranking, base = rank_missing(cards)
    manual_status = dict(STATUS, in_app_sound_attach="built")
    ranking_manual, base_manual = rank_missing(cards, manual_status)
    blockers = outside_blockers(cards)
    wip = summarize(cards, live, samp, STATUS_WIP)
    wip_manual = summarize(cards, live, samp, dict(STATUS_WIP, in_app_sound_attach="built"))
    ranking_wip, base_wip = rank_missing(cards, dict(STATUS_WIP, in_app_sound_attach="built"))
    per_card = [{"slug": c["slug"], "type": c.get("type"), "stratum": c["_stratum"], "weight": round(c["_w"], 1),
                 "bucket": bucket(c["needs"]), "missing": [k for k in c["needs"] if STATUS.get(k, "M") != "built"]} for c in cards]
    res = {"current": cur, "if_owner_attaches_sound_in_app": manual, "top_missing": ranking, "full_now_live_est": base,
           "top_missing_if_owner_attaches_sound": ranking_manual, "outside_blockers": blockers,
           "with_wip": wip, "with_wip_and_owner_sound": wip_manual, "top_missing_after_wip_owner_sound": ranking_wip,
           "cards": per_card}
    if a.json:
        json.dump(res, open(a.json, "w"), indent=1)
    print("current %:", cur["est_live_pct"], "| briefs:", cur["briefs_by_bucket"])
    print("owner attaches sound in-app %:", manual["est_live_pct"])
    for r in ranking:
        print(f"  {r['size']:2} {r['capability']:24} needed {r['needed_by_briefs']:2} briefs / ~{r['needed_by_live_est']:4} live; unlocks {r['unlocks_briefs_now']:2} / ~{r['unlocks_live_est_now']:4}; cum full ~{r['cumulative_full_live_est']}")
    print("with owner attaching sound:")
    for r in ranking_manual:
        print(f"  {r['size']:2} {r['capability']:24} needed {r['needed_by_briefs']:2} briefs / ~{r['needed_by_live_est']:4} live; unlocks {r['unlocks_briefs_now']:2} / ~{r['unlocks_live_est_now']:4}; cum full ~{r['cumulative_full_live_est']}")
    print("with card-1/finders WIP %:", wip["est_live_pct"], "| + owner sound:", wip_manual["est_live_pct"], wip_manual["briefs_by_bucket"])
    for r in ranking_wip:
        print(f"  WIP {r['size']:2} {r['capability']:24} needed {r['needed_by_briefs']:2} / ~{r['needed_by_live_est']:4}; unlocks {r['unlocks_briefs_now']:2} / ~{r['unlocks_live_est_now']:4}; cum ~{r['cumulative_full_live_est']}")
    for b in blockers:
        print("  outside:", b)


if __name__ == "__main__":
    main()
