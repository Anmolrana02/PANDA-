-- The agent's own record of opened cases (spec 07-infra Part A), in the
-- checkpoint database `panda_checkpoints`. Run on every open; safe to repeat.
-- failure_reason holds an error type and a fixed sentence, never provider data.
CREATE TABLE IF NOT EXISTS agent_cases (
    case_id              text PRIMARY KEY,
    request_id           text UNIQUE NOT NULL,
    npi                  char(10) NOT NULL,
    gold_version         text NOT NULL,
    trust_matrix_version text NOT NULL,
    supplement_version   text NOT NULL,
    dispatch_state       text NOT NULL DEFAULT 'PENDING',
    attempts             int NOT NULL DEFAULT 0,
    lease_owner          text,
    lease_until          timestamptz,
    next_try_at          timestamptz NOT NULL DEFAULT now(),
    failure_reason       text,
    created_at           timestamptz NOT NULL DEFAULT now(),
    finished_at          timestamptz
);

CREATE INDEX IF NOT EXISTS agent_cases_due ON agent_cases (dispatch_state, next_try_at);
