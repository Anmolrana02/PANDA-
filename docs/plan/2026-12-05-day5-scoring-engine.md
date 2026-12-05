# Plan - spec 05 Part B: the scoring engine (day 5, 2026-12-05)

## Context

Every verified finding gets a confidence score from the trust rules, with no
LLM, and fatal findings are flagged. Part B builds that as pure functions:
- `agent_plane/graph/scoring/acl_engine.py`;
- `confidence_policy.json`, whose numbers live outside the code.

SCORE uses it in Part D.

Branch `feat/05b-scoring` from main (Part A merged, PR #24).

## Measured on the real rules (84 active rows)

- **Tiers:** tier_1 30, tier_2 45, tier_3 7, tier_3_fatal 2 (both npi_type).
- **claims_support:** High 3, Medium 42, Low 39.
- **human_review_required** is "true" only for accepting_new_patients.
- **Allowed actions:** four distinct lists. Every one includes HITL and EXPERT.
- **Row values are text** ("0.85", "true", "365"). Weights and allowed actions
  are already parsed (a dict and a list).
- provider_name's trust names give freshness 90 and 365, so the strictest is 90
  (spec B11).

## Shape

- **`ConfidencePolicy`** is a frozen Pydantic model with nested frozen models.
  It refuses extra or missing keys and numbers outside 0–1.
  `load_policy(path=POLICY_PATH)`.
- **`FieldSettings(tier, freshness_days, allowed_actions, human_review_required)`**
  comes from `field_settings(field, rules)`.
- **`score_row(field, row, winner, others, rules, policy, validated_at, winner_rank)`**
  returns `Confidence`.
  - `others` holds the other usable assertions, each with its comparison
    outcome (B3).
  - `winner_rank` is added for the D3 deduction.
- **`action_for(status, score, settings, policy)`** returns the action word (D6).
- **`score_report(report, state, rules, policy)`** returns
  `(ValidationReport, CaseScore)`.
- `confidence_policy.json` gets exactly the spec's content. The old `_comment`
  key goes, because extra keys are refused.
- The "HAND-WRITTEN" header in `acl_engine.py` goes (B0).

## Gaps in the spec, filled with defaults (change any of them)

1. **Rank** has the same meaning as in spec 04 Part D: the position by the plan's
   trust weight for the field, 1 = best planned source.
   `validation_agent._ranked_sources` becomes public `ranked_sources`, and its
   `_usable` becomes public `usable`, so scoring uses the very same rules.
2. **Finding the winner:**
   - it is the first assertion, in rank order, whose source is in the row's
     `evidence_sources`, whose value equals the row's `evidence_value`, and
     which is usable;
   - for a location row, its office must also be one of the row's
     `evidence_location_refs`;
   - the others are the remaining usable assertions for the same row.
   - **A scored row with no winner found raises `ValueError`.** That would be a
     bug in VALIDATE, not data.
3. **D5 for allowed actions:** an action counts as allowed only if every active
   rule of the field allows it (the intersection). The spec names the strictest
   choice for the other settings but not for this one.
4. **Text in the rules is read strictly:**
   - "true"/"false" (any case) for human review;
   - numbers for trust score and freshness;
   - a claims_support or quality label missing from the policy;
   - a tier not in tier_1 … tier_3_fatal;
   - weights that aren't exactly the five factors.

   Any of these raises `ValueError` naming the field. Nothing is guessed.
5. **Rounding:** the row score is rounded to 4 places (spec B2). The case score
   and coverage are rounded to 4 places too (B9 expects 0.6667).
6. **Coverage with no rows of planned fields** is 0.0. A case score is None when
   no row is scored, and then the band is None (Part A's rule).
7. **Unscored rows:** `Confidence(scored=False, action="HITL")`, as B5 says. This
   replaces spec 04's "needs_review" placeholder in rows.

## Step 1 - failing tests (then stop)

`agent_plane/tests/test_scoring.py`, with made-up rules shaped like the real
rows:
- B1–B12 as in the spec. B11 and B12 are `seed`; B12 prints the case-band
  counts.
- **Extras:**
  - the `field_settings` strictest picks (tier, freshness, human review),
    allowed actions as an intersection, and a field with no rule raising;
  - weights disagreeing between trust names → `ValueError`;
  - recency at exactly f and exactly 2f;
  - quality TRANSFORMED = 0.8;
  - corroboration for a DISCREPANCY row compares other sources with the
    winner's value, not Gold's;
  - each D6 line, plus the fallback to HITL when an action isn't allowed;
  - the score clamped at 0;
  - the entry status recomputed after FATAL_FLAW;
  - a scored row with no matching winner raises;
  - `load_policy` reads the committed file.

## Step 2 - code (then stop)

`acl_engine.py`, `confidence_policy.json`, and the two names in
validation_agent made public.

## Step 3 - verify and close out (then stop)

- pytest (Postgres, seed), ruff, ruff format, mypy.
- B12 band counts in the spec Progress; plan.md, session log, CLAUDE.md,
  memory.
- Stop for "commit, push".
