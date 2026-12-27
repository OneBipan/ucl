# brief2card — campaign brief -> campaign card (deterministic, agent-neutral)

Turns a campaign brief (a ClippingAlpha campaign page saved as text, a pasted Content Rewards / Clipster brief, or the
owner's `campaigns/<x>.md` note) into one **card** JSON + one **questions** JSON. Stdlib only (uses `jsonschema` when
installed). No model, no network: same input -> same output.

```
python -m tools.brief2card one   <brief.md> --out card.json --questions q.json [--answers a.json]
python -m tools.brief2card batch <brief_dir> <out_dir> [--answers <answers_dir>]
python -m tools.brief2card validate [--v0] <card.json>...
python -m tools.brief2card.coverage <cards_dir> <live_campaigns.csv> <briefs_dir> --json coverage.json
python -m unittest tools.brief2card.tests.test_brief2card        # 30 tests on 69 real briefs + 2 owner campaigns
```

## Flow
1. **Rules** (`extract.py`): regex/keyword rules fill CPM / min / max payout / per-creator cap / budget, platforms,
   tags per platform, hashtags, required caption, pinned comment, length window, hook window, captions, language(s),
   banned logos / other watermarks, AI ban, #ad required / forbidden, logo (place, size, whole clip, pick one), official
   sound (name, pool, in-app, from first second), beat sync, added-music rule, dialogue audible, layouts ("black bars,
   no blur", fill screen, keep logo/face/product visible), CTA / end card, lyrics, slides / native photo mode, account
   (dedicated page, display name, handle, bio lines, link in bio, warm-up, face on camera), eligibility (tier-1 %, min
   views / engagement / followers, analytics proof), posting (submit window, keep-live days, caps, approval, likes
   visible, no collab / boosting). Every value carries its evidence line in `card.provenance`.
2. **Questions** (`<slug>.questions.json`): what a rule cannot decide — `type`, `source.kind` / `source.items`,
   `frame.layout`, CTA text, logo file / place, sound pool, lyrics text, snippet offset, fixed lines. Each question has
   `field`, `choices`, `rule_guess`, `evidence`. Any AI agent (or a person) answers from the brief text only:
   `{"slug": ..., "answers": {"<field path>": value}}` (`null` = keep rule value, `"__delete__"` = remove a wrong rule
   value). `--answers` merges them and re-derives `needs` / `gaps`.
3. **Validate** (`validate.py`, `schema/card.schema.json`): view `p1` = draft v0 + proposal P1 (default); view `v0` =
   draft v0 only (P1 fields fail). `to_v0()` down-converts.
4. **card-1** (`card1.py`): the same card in core-engine's card-1 format (ucl_repo `campaigns/card_schema.json`, WIP);
   P1-only values go to card-1 `gaps` as `path=value`. All 71 pass `python -m bulk.card validate` (0 errors).
5. **needs** (`capabilities.py`): capability codes the clip needs + how far the core reaches each (`STATUS` = committed
   ucl-v1 f1764f7; `STATUS_WIP` = with core-engine card-1 + finders work in progress, unverified). `coverage.py` buckets
   cards (full / small / medium / cant) and extrapolates to the live-campaign CSV by stratum.

## Limits (honest)
- Rules were tuned on these 69 ClippingAlpha extracts + 2 owner notes; recall on other brief styles is unmeasured.
  Hand-checked golden values: 17 briefs (tests). Expect some false positives in long rule lists (evidence is always shown).
- ClippingAlpha mirrors hide members-only links: `source.items`, logo files, CTA cards and exact caption lines are
  usually "behind join" and stay questions.
