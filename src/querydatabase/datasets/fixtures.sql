-- Small purpose-built tables for plan fixtures, integration tests and the A/A test.
DROP SCHEMA IF EXISTS fixtures CASCADE;
CREATE SCHEMA fixtures;
SET search_path = fixtures;

-- 200k orders over 20k customers (10 each), uniform status 0-4, 1,000 dates.
CREATE TABLE orders AS
SELECT g AS id, 1 + (g * 7919) % 20000 AS customer_id, g % 5 AS status,
       DATE '2020-01-01' + g % 1000 AS created_at, (g % 1000) + 0.5 AS amount,
       md5(g::text) AS note
FROM generate_series(1, 200000) AS g;
ALTER TABLE orders ADD PRIMARY KEY (id);

CREATE TABLE customers AS
SELECT g AS id, g % 10 AS region, md5('c' || g) AS name FROM generate_series(1, 20000) AS g;
ALTER TABLE customers ADD PRIMARY KEY (id);

CREATE TABLE small AS SELECT g AS id, g % 10 AS v FROM generate_series(1, 100) AS g;

-- 20 accounts of 10k events; kind is independent of account (100 values).
CREATE TABLE events AS
SELECT g AS id, g % 20 AS account_id, (g / 20) % 100 AS kind FROM generate_series(1, 200000) AS g;
ALTER TABLE events ADD PRIMARY KEY (id);
CREATE INDEX events_account_idx ON events (account_id);

-- c1 and c2 are identical, so the planner's independence assumption fails.
CREATE TABLE corr AS
SELECT g AS id, g % 100 AS c1, g % 100 AS c2 FROM generate_series(1, 200000) AS g;

CREATE TABLE lookup AS SELECT g AS id, g * 4 AS k FROM generate_series(1, 5000) AS g;

ANALYZE orders, customers, small, events, corr, lookup;
