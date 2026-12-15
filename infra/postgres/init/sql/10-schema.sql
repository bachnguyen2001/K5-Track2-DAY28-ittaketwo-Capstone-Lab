-- db capstone: nguồn CRM/ERP + serving. Ràng buộc theo docs/DATA-SPEC.md.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE SCHEMA crm;
CREATE SCHEMA erp;
CREATE SCHEMA serving;

CREATE TABLE crm.accounts (
  id           text PRIMARY KEY CHECK (id ~ '^C-[0-9]+$'),
  display_name text NOT NULL,
  region       text NOT NULL,
  segment      text NOT NULL CHECK (segment IN ('sme','mid','enterprise')),
  status       text NOT NULL CHECK (status IN ('active','paused','pending')),
  credit_vnd   bigint NOT NULL CHECK (credit_vnd >= 0),
  updated_at   timestamptz NOT NULL DEFAULT now()
);
-- Không ràng buộc trần hạn mức ở nguồn: contract trên Silver phải bắt được dòng vượt trần.

CREATE TABLE erp.orders (
  id          text PRIMARY KEY CHECK (id ~ '^O-[0-9]+$'),
  account_id  text NOT NULL REFERENCES crm.accounts(id) ON DELETE CASCADE,
  amount_vnd  bigint NOT NULL CHECK (amount_vnd >= 0),
  status      text NOT NULL CHECK (status IN ('draft','confirmed','paid')),
  updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE erp.credit_requests (
  id              text PRIMARY KEY CHECK (id ~ '^R-[0-9]+$'),
  account_id      text NOT NULL REFERENCES crm.accounts(id) ON DELETE CASCADE,
  requested_vnd   bigint NOT NULL CHECK (requested_vnd > 0),
  reason          text NOT NULL,
  status          text NOT NULL CHECK (status IN ('submitted','approved','rejected')),
  idempotency_key text NOT NULL UNIQUE,
  updated_at      timestamptz NOT NULL DEFAULT now()
);

-- Debezium cần before-image đầy đủ cho delete.
ALTER TABLE crm.accounts REPLICA IDENTITY FULL;
ALTER TABLE erp.orders REPLICA IDENTITY FULL;
ALTER TABLE erp.credit_requests REPLICA IDENTITY FULL;

CREATE TABLE serving.account_features (
  account_id          text PRIMARY KEY,
  display_name        text,
  region              text,
  segment             text,
  credit_vnd          bigint,
  confirmed_orders    integer,
  confirmed_total_vnd bigint,
  open_requests       integer,
  gold_version        bigint NOT NULL,
  published_at        timestamptz NOT NULL DEFAULT now()
);

CREATE PUBLICATION day28_publication FOR TABLE crm.accounts, erp.orders, erp.credit_requests;

-- Quyền tối thiểu
GRANT USAGE ON SCHEMA crm, erp TO cdc;
GRANT SELECT ON ALL TABLES IN SCHEMA crm, erp TO cdc;

GRANT USAGE ON SCHEMA serving TO ingest;
GRANT SELECT, INSERT, UPDATE, DELETE ON serving.account_features TO ingest;

GRANT USAGE ON SCHEMA crm, erp, serving TO agent_app;
GRANT SELECT ON ALL TABLES IN SCHEMA crm, erp, serving TO agent_app;
GRANT INSERT ON erp.credit_requests TO agent_app;   -- chỉ INSERT, không UPDATE/DELETE
