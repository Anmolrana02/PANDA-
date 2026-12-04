# Decision 002 - Our own source rules for fields the trust matrix does not cover

Date: 2026-12-04. Status: accepted (temporary, until the mentor answers).
Save as `docs/decisions/002-own-rules-for-uncovered-fields.md`.

## Problem

`trust.csv` (client version `client-v2.0-caqh-nppes-web-google-2026-10-21`)
has active rules for only 12 of the 29 audit fields. `npi_type` has rows, but
all of them are `is_active=false`. The planner cannot plan evidence for a
field with no active rule.

## Decision

1. Build the 13 trust-matrix fields first (12 active + `npi_type`).
2. Never edit `trust.csv`. It is the client's file.
3. Put our own rules in a separate file, `data_plane/policy/trust_supplement.csv`,
   with the same columns and its own version:
   `panda-supplement-v0.1-2026-12-04`. Every row's `rule_notes` starts with
   "PANDA team rule, NOT client-approved".
4. The loader reads both files. If a field has a client rule, the client rule
   wins; the supplement only fills gaps.
5. Every case pins BOTH versions (client matrix + supplement). Every finding
   records which version its rule came from, so a reviewer can tell a client
   rule from one of ours.
6. The supplement is our own work, not client data, so it may be committed.
   It lives in `data_plane/policy/`, not `data_plane/seed/`, because
   `.gitignore` and `.claude/settings.json` hide every CSV in `seed/`.

## What the supplement covers (12 fields, 29 rows)

npi_type (re-activated copy), board_certifications, medical_school,
languages, office_hours, weekend_hours, patient_age_restrictions,
office_languages, accommodations (ADA), interpreter_services, telehealth,
practice_organization.

How the rules were chosen: copy the pattern of the nearest client rule.
Office details follow the phone/address rules (CAQH rank 1, website rank 2,
short freshness, outreach allowed). Static credentials follow the degree rule
(long freshness, auto-close allowed), except board certifications, which
always go to review on a mismatch. Same five weight sets and the same
rank -> trust score (0.85 / 0.60 / 0.30) as the client file.

## Still waiting on the mentor (5 fields, no rule written)

| Field | Why we did not write a rule |
|---|---|
| accreditation_status | Empty in all 1000 Gold rows and absent from CAQH. Nothing to check. |
| license_status | No Gold column. The real source (state licensing boards) is not one of our four sources. |
| license_number | No Gold column. CAQH `licence` holds a licence TYPE (e.g. "CP"), not a number. NPPES does return licence numbers, but there is nothing published to compare with. |
| expiration_date | No Gold column, no source among our four. |
| network_participation | This is the insurer's own contract data (pd_offer_cd, lob_source). No outside source can confirm which plans a provider is in. |

Until then these five appear in every report as CANNOT_BE_VERIFIED with
reason `NO_SOURCE_RULE`, so all 29 fields are always present.

## Code changes

Specs `docs/specs/00b-trust-supplement-loader.md` (loader) and
`docs/specs/01c-contract-updates.md` (field catalog coverage CLIENT_RULE /
TEAM_RULE / PENDING_MENTOR, `supplement_version`, `rule_origin`,
`NO_SOURCE_RULE`).

## When the mentor answers

Delete the matching supplement rows and bump the supplement version. If he
gives a new client matrix, the client rows win automatically.
