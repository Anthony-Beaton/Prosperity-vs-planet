-- =====================================================================
-- Prosperity vs. Planet — relational schema (PostgreSQL 15+, Supabase)
-- Third normal form: every non-key column depends on the key, the whole
-- key, and nothing but the key. Measurements are stored in a long
-- "observation" table so new indicators need no schema change.
-- Safe to run more than once (IF NOT EXISTS everywhere).
-- =====================================================================

-- Where each number came from.
CREATE TABLE IF NOT EXISTS data_source (
    source_id    SMALLINT PRIMARY KEY,
    source_code  TEXT NOT NULL UNIQUE,          -- 'WB', 'OWID'
    source_name  TEXT NOT NULL,
    source_url   TEXT NOT NULL
);

-- World Bank geographic regions (7 of them).
CREATE TABLE IF NOT EXISTS region (
    region_code  TEXT PRIMARY KEY,              -- e.g. 'ECS'
    region_name  TEXT NOT NULL UNIQUE
);

-- World Bank income groups (Low, Lower-middle, Upper-middle, High).
CREATE TABLE IF NOT EXISTS income_group (
    income_code  TEXT PRIMARY KEY,              -- e.g. 'HIC'
    income_name  TEXT NOT NULL UNIQUE,
    sort_order   SMALLINT NOT NULL UNIQUE       -- poorest = 1
);

-- One row per real country/economy. Aggregates such as "World" or
-- "High income" are deliberately excluded by the ETL so they can never
-- be double-counted in a SUM.
CREATE TABLE IF NOT EXISTS country (
    iso3          CHAR(3) PRIMARY KEY CHECK (iso3 ~ '^[A-Z]{3}$'),
    country_name  TEXT NOT NULL,
    region_code   TEXT NOT NULL REFERENCES region (region_code),
    income_code   TEXT REFERENCES income_group (income_code),  -- NULL = not classified
    capital_city  TEXT,
    latitude      NUMERIC(8,4) CHECK (latitude  BETWEEN -90  AND 90),
    longitude     NUMERIC(9,4) CHECK (longitude BETWEEN -180 AND 180)
);

-- How each source spells a country. This is the reconciliation table:
-- OWID uses 'OWID_KOS' for Kosovo while the World Bank uses 'XKX', etc.
CREATE TABLE IF NOT EXISTS country_alias (
    source_id            SMALLINT NOT NULL REFERENCES data_source (source_id),
    source_country_code  TEXT     NOT NULL,
    iso3                 CHAR(3)  NOT NULL REFERENCES country (iso3) ON DELETE CASCADE,
    PRIMARY KEY (source_id, source_country_code)
);

-- What is being measured, in what unit, from which source.
CREATE TABLE IF NOT EXISTS indicator (
    indicator_code      TEXT PRIMARY KEY,       -- our short name, e.g. 'gdp_pc'
    indicator_name      TEXT NOT NULL,
    unit                TEXT NOT NULL,
    source_id           SMALLINT NOT NULL REFERENCES data_source (source_id),
    source_series_code  TEXT NOT NULL,          -- e.g. 'NY.GDP.PCAP.KD' or 'co2'
    UNIQUE (source_id, source_series_code)
);

-- The facts: one value per country, indicator and year.
CREATE TABLE IF NOT EXISTS observation (
    iso3            CHAR(3)  NOT NULL REFERENCES country (iso3) ON DELETE CASCADE,
    indicator_code  TEXT     NOT NULL REFERENCES indicator (indicator_code),
    year            SMALLINT NOT NULL CHECK (year BETWEEN 1960 AND 2100),
    value           DOUBLE PRECISION NOT NULL,
    loaded_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (iso3, indicator_code, year)
);

-- The primary key already serves lookups by country; this index serves
-- "all countries for one indicator in one year" (the map and scatter).
CREATE INDEX IF NOT EXISTS ix_observation_indicator_year
    ON observation (indicator_code, year) INCLUDE (iso3, value);

-- Audit log: one row per ETL run.
CREATE TABLE IF NOT EXISTS etl_run (
    run_id          SERIAL PRIMARY KEY,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at     TIMESTAMPTZ,
    status          TEXT NOT NULL DEFAULT 'running'
                    CHECK (status IN ('running', 'succeeded', 'failed')),
    rows_inserted   INTEGER,
    rows_updated    INTEGER,
    rows_unchanged  INTEGER,
    notes           TEXT
);

-- Supabase exposes the public schema through its REST API. Turning on
-- row-level security with no policies closes that door; the app and the
-- ETL connect as the table owner, which RLS does not restrict.
ALTER TABLE data_source   ENABLE ROW LEVEL SECURITY;
ALTER TABLE region        ENABLE ROW LEVEL SECURITY;
ALTER TABLE income_group  ENABLE ROW LEVEL SECURITY;
ALTER TABLE country       ENABLE ROW LEVEL SECURITY;
ALTER TABLE country_alias ENABLE ROW LEVEL SECURITY;
ALTER TABLE indicator     ENABLE ROW LEVEL SECURITY;
ALTER TABLE observation   ENABLE ROW LEVEL SECURITY;
ALTER TABLE etl_run       ENABLE ROW LEVEL SECURITY;
