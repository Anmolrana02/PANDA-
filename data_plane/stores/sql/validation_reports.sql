-- The validation_reports table in the portal's `panda` database (spec 02d-1 Part B).
-- Shared with the teammate: their first Alembic migration runs this same file.
-- Safe to run more than once. One row per case; the report id is "report-<case_id>".
CREATE TABLE IF NOT EXISTS validation_reports (
    report_id            text PRIMARY KEY,
    case_id              text NOT NULL UNIQUE,
    practitioner_npi     char(10) NOT NULL,
    gold_version         text NOT NULL,
    trust_matrix_version text NOT NULL,
    supplement_version   text NOT NULL,
    total_validations    integer NOT NULL,
    total_conflicts      integer NOT NULL,
    validations          jsonb NOT NULL,   -- the schema-7 entries, as ValidationReport writes them
    conflicts            jsonb NOT NULL,
    validated_at         timestamptz NOT NULL,
    saved_at             timestamptz NOT NULL DEFAULT now()
);

-- Spec 05 Part A: the case result, read by the portal from the same row.
-- All nullable, so rows saved before spec 05 stay valid. Teammate: P1 rule A5
-- means a new migration re-runs this file; every statement is safe to repeat.
ALTER TABLE validation_reports ADD COLUMN IF NOT EXISTS route text;
ALTER TABLE validation_reports ADD COLUMN IF NOT EXISTS case_score double precision;
ALTER TABLE validation_reports ADD COLUMN IF NOT EXISTS coverage double precision;
ALTER TABLE validation_reports ADD COLUMN IF NOT EXISTS staged_actions jsonb;
