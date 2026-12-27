#!/bin/bash
# Runs once, on first start of the sandbox volume.
# qp_ddl owns benchmark tables (CREATE INDEX requires ownership).
# qp_runner only reads, and every statement it runs is capped at 30 s.
set -euo pipefail

psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
    -v runner_pw="$QP_RUNNER_PASSWORD" -v ddl_pw="$QP_DDL_PASSWORD" <<'SQL'
CREATE EXTENSION IF NOT EXISTS hypopg;
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

CREATE ROLE qp_ddl LOGIN PASSWORD :'ddl_pw';
GRANT CREATE ON SCHEMA public TO qp_ddl;
GRANT CREATE ON DATABASE sandbox TO qp_ddl;  -- one schema per benchmark dataset

CREATE ROLE qp_runner LOGIN PASSWORD :'runner_pw';
GRANT pg_read_all_data TO qp_runner;
ALTER ROLE qp_runner SET statement_timeout = '30s';
ALTER ROLE qp_runner SET default_transaction_read_only = on;

-- Benchmarks build an index inside a transaction as qp_ddl, then SET LOCAL ROLE
-- qp_runner to time the query. Rolling back (or crashing) drops the index.
GRANT qp_runner TO qp_ddl;
SQL
