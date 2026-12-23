-- Applied once by the Postgres container on first boot, as aml_admin.
-- Local development passwords only. Rotate before any shared deployment.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- from_account and to_account store the canonical key "BANK:ACCOUNT".
-- tx_from_ts and tx_to_ts are created by pipelines/01_load_transactions.py
-- after COPY, so the first load is not indexed row by row.
CREATE TABLE transactions (
  tx_id          text PRIMARY KEY,
  ts             timestamptz NOT NULL,
  from_bank      text NOT NULL,
  from_account   text NOT NULL,
  to_bank        text NOT NULL,
  to_account     text NOT NULL,
  amount         numeric(18,2) NOT NULL,
  currency       text NOT NULL,
  payment_format text
);

-- Ground truth stays off the API role.
CREATE TABLE eval_labels (
  tx_id         text PRIMARY KEY REFERENCES transactions (tx_id),
  is_laundering boolean NOT NULL
);

CREATE TABLE account_baselines (
  account   text NOT NULL,
  currency  text NOT NULL,
  n_90d     integer NOT NULL,
  mean_amt  numeric NOT NULL,
  std_amt   numeric NOT NULL,
  PRIMARY KEY (account, currency)
);

CREATE TABLE daily_stats (
  day              date NOT NULL,
  currency         text NOT NULL,
  tx_count         bigint NOT NULL,
  amount_sum       numeric(18,2) NOT NULL,
  laundering_count bigint NOT NULL DEFAULT 0,
  PRIMARY KEY (day, currency)
);

CREATE TABLE statute_chunks (
  chunk_id  text PRIMARY KEY,
  source    text NOT NULL,
  section   text,
  body      text NOT NULL,
  tsv       tsvector GENERATED ALWAYS AS (
              setweight(to_tsvector('english', coalesce(section, '')), 'A')
              || setweight(to_tsvector('english', body), 'B')
            ) STORED,
  embedding vector(384) NOT NULL
);

CREATE INDEX statute_chunks_tsv ON statute_chunks USING gin (tsv);

CREATE TABLE watchlist_names (
  name_id bigserial PRIMARY KEY,
  name    text NOT NULL,
  list    text NOT NULL
);

CREATE INDEX watchlist_names_trgm
  ON watchlist_names USING gin (name gin_trgm_ops);

CREATE TABLE account_entities (
  account        text PRIMARY KEY,
  bank_id        text NOT NULL,
  bank_name      text NOT NULL,
  account_number text NOT NULL,
  entity_id      text NOT NULL,
  entity_name    text NOT NULL
);

CREATE INDEX account_entities_name_trgm
  ON account_entities USING gin (entity_name gin_trgm_ops);

CREATE TABLE alerts (
  alert_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  account     text NOT NULL,
  currency    text NOT NULL,
  status      text NOT NULL DEFAULT 'OPEN',
  score       integer,
  hard_signal text,
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX alerts_status_created ON alerts (status, created_at DESC);

CREATE TABLE investigations (
  investigation_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  alert_id         uuid NOT NULL REFERENCES alerts (alert_id),
  status           text NOT NULL DEFAULT 'open',
  created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE investigation_events (
  event_id         bigserial PRIMARY KEY,
  investigation_id uuid NOT NULL REFERENCES investigations (investigation_id),
  ts               timestamptz NOT NULL DEFAULT now(),
  kind             text NOT NULL,
  payload          jsonb NOT NULL
);

CREATE INDEX investigation_events_inv_ts
  ON investigation_events (investigation_id, ts);

CREATE TABLE token_maps (
  investigation_id uuid NOT NULL REFERENCES investigations (investigation_id),
  token            text NOT NULL,
  value            text NOT NULL,
  PRIMARY KEY (investigation_id, token)
);

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aml_migrate') THEN
    CREATE ROLE aml_migrate LOGIN PASSWORD 'aml_migrate_dev';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aml_api') THEN
    CREATE ROLE aml_api LOGIN PASSWORD 'aml_api_dev';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aml_audit') THEN
    CREATE ROLE aml_audit LOGIN PASSWORD 'aml_audit_dev';
  END IF;
END
$$;

GRANT CONNECT ON DATABASE aml TO aml_migrate, aml_api, aml_audit;
GRANT USAGE, CREATE ON SCHEMA public TO aml_migrate;
GRANT USAGE ON SCHEMA public TO aml_api, aml_audit;

ALTER TABLE transactions OWNER TO aml_migrate;
ALTER TABLE eval_labels OWNER TO aml_migrate;
ALTER TABLE account_baselines OWNER TO aml_migrate;
ALTER TABLE daily_stats OWNER TO aml_migrate;
ALTER TABLE statute_chunks OWNER TO aml_migrate;
ALTER TABLE watchlist_names OWNER TO aml_migrate;
ALTER TABLE account_entities OWNER TO aml_migrate;
ALTER TABLE alerts OWNER TO aml_migrate;
ALTER TABLE investigations OWNER TO aml_migrate;
ALTER TABLE investigation_events OWNER TO aml_migrate;
ALTER TABLE token_maps OWNER TO aml_migrate;
ALTER SEQUENCE watchlist_names_name_id_seq OWNER TO aml_migrate;
ALTER SEQUENCE investigation_events_event_id_seq OWNER TO aml_migrate;

GRANT SELECT ON transactions, account_baselines, daily_stats, statute_chunks,
  watchlist_names, account_entities, alerts, investigations TO aml_api;
GRANT SELECT, INSERT ON investigation_events, token_maps TO aml_api;
GRANT UPDATE (status, score, hard_signal) ON alerts TO aml_api;
GRANT INSERT, UPDATE (status) ON investigations TO aml_api;
GRANT USAGE, SELECT ON SEQUENCE investigation_events_event_id_seq TO aml_api;

REVOKE ALL ON eval_labels FROM aml_api;
REVOKE UPDATE, DELETE ON investigation_events FROM aml_api;

GRANT SELECT ON investigation_events TO aml_audit;

ALTER ROLE aml_api SET statement_timeout = '5s';
ALTER ROLE aml_api SET idle_in_transaction_session_timeout = '15s';
