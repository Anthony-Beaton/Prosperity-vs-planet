"""
Prosperity vs. Planet — ETL pipeline
====================================

Extract  : World Bank Indicators API (countries, GDP, population, life
           expectancy) and Our World in Data CSVs (CO2, energy mix).
Transform: drop aggregates ("World", "High income"...), reconcile country
           codes across sources, standardize units and names, validate
           ranges, remove duplicates, reshape wide CSVs into long facts.
Load     : one transaction. Dimensions are upserted; facts go to a
           staging table, then are upserted into `observation` and stale
           rows are removed. Running it twice changes nothing the second
           time (idempotent), and a failure rolls everything back.

Usage
-----
    python etl.py              # download fresh data and load
    python etl.py --offline    # reuse files cached in data/raw/
    python etl.py --dry-run    # extract + transform only, print summary
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parent
RAW_DIR = ROOT / "data" / "raw"
SQL_DIR = ROOT / "sql"

START_YEAR = 1990
END_YEAR = 2024

log = logging.getLogger("etl")

# ---------------------------------------------------------------------------
# Configuration: what we load and how each source names it
# ---------------------------------------------------------------------------

SOURCES = [
    # source_id, code, name, url
    (1, "WB", "World Bank World Development Indicators", "https://data.worldbank.org/"),
    (2, "OWID", "Our World in Data (CO2 and Energy datasets)", "https://ourworldindata.org/"),
]

WB_INDICATORS = {
    # our code : (World Bank series, name, unit)
    "gdp_pc":   ("NY.GDP.PCAP.KD", "GDP per capita", "constant 2015 US$"),
    "pop":      ("SP.POP.TOTL",    "Population", "people"),
    "life_exp": ("SP.DYN.LE00.IN", "Life expectancy at birth", "years"),
}

OWID_FILES = {
    "co2": [
        "https://owid-public.owid.io/data/co2/owid-co2-data.csv",
        "https://raw.githubusercontent.com/owid/co2-data/master/owid-co2-data.csv",
    ],
    "energy": [
        "https://owid-public.owid.io/data/energy/owid-energy-data.csv",
        "https://raw.githubusercontent.com/owid/energy-data/master/owid-energy-data.csv",
    ],
}

OWID_INDICATORS = {
    # our code : (file, OWID column, name, unit, (min, max))
    "co2_mt":       ("co2",    "co2",                     "CO2 emissions (fossil + industry)", "million tonnes", (0, 20_000)),
    "renew_share":  ("energy", "renewables_share_energy", "Renewables share of primary energy", "%", (0, 100)),
    "fossil_share": ("energy", "fossil_share_energy",     "Fossil fuels share of primary energy", "%", (0, 100)),
}

# OWID uses its own codes where no ISO code exists. Only real countries
# that the World Bank also covers are mapped; historical states
# (OWID_USS = USSR) and aggregates (OWID_WRL = World) are dropped.
OWID_CODE_FIXES = {"OWID_KOS": "XKX"}  # Kosovo

# World Bank income-group order (poorest first). INX = "Not classified".
INCOME_ORDER = {"LIC": 1, "LMC": 2, "UMC": 3, "HIC": 4}


# ---------------------------------------------------------------------------
# Extract
# ---------------------------------------------------------------------------

def http_session() -> requests.Session:
    s = requests.Session()
    retry = Retry(total=5, backoff_factor=1.5, status_forcelist=(429, 500, 502, 503, 504))
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.headers["User-Agent"] = "prosperity-vs-planet student project (ETL)"
    return s


def fetch_worldbank(session: requests.Session, path: str, params: dict) -> list[dict]:
    """Fetch every page of a World Bank API v2 endpoint."""
    url = f"https://api.worldbank.org/v2/{path}"
    params = {"format": "json", "per_page": 20000, **params}
    rows, page, pages = [], 1, 1
    while page <= pages:
        resp = session.get(url, params={**params, "page": page}, timeout=60)
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, list) or len(payload) < 2 or payload[1] is None:
            raise RuntimeError(f"Unexpected World Bank response for {path}: {str(payload)[:300]}")
        pages = int(payload[0]["pages"])
        rows.extend(payload[1])
        page += 1
    return rows


def extract(offline: bool) -> dict:
    """Download raw data (or read the cache). Raw files are kept untouched
    in data/raw so a run can be reproduced and transformations re-tested."""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    session = http_session()
    raw: dict = {}

    # World Bank: country metadata
    path = RAW_DIR / "wb_countries.json"
    if not offline:
        log.info("Downloading World Bank country list")
        path.write_text(json.dumps(fetch_worldbank(session, "country", {})))
    raw["wb_countries"] = json.loads(path.read_text())

    # World Bank: indicators
    raw["wb_indicators"] = {}
    for code, (series, *_rest) in WB_INDICATORS.items():
        path = RAW_DIR / f"wb_{series}.json"
        if not offline:
            log.info("Downloading World Bank %s", series)
            data = fetch_worldbank(session, f"country/all/indicator/{series}",
                                   {"date": f"{START_YEAR}:{END_YEAR}"})
            path.write_text(json.dumps(data))
        raw["wb_indicators"][code] = json.loads(path.read_text())

    # Our World in Data: CSV files (try mirrors in order)
    raw["owid"] = {}
    for name, urls in OWID_FILES.items():
        path = RAW_DIR / f"owid_{name}.csv"
        if not offline:
            for url in urls:
                try:
                    log.info("Downloading OWID %s from %s", name, url)
                    resp = session.get(url, timeout=120)
                    resp.raise_for_status()
                    path.write_bytes(resp.content)
                    break
                except requests.RequestException as exc:
                    log.warning("  failed (%s); trying next mirror", exc)
            else:
                raise RuntimeError(f"Could not download OWID {name} data")
        raw["owid"][name] = pd.read_csv(path, low_memory=False)

    return raw


# ---------------------------------------------------------------------------
# Transform
# ---------------------------------------------------------------------------

@dataclass
class Report:
    """Counts of what the transform kept and dropped, saved to etl_run."""
    items: dict = field(default_factory=dict)

    def add(self, key: str, n: int) -> None:
        self.items[key] = self.items.get(key, 0) + int(n)


def clean_text(s) -> str | None:
    if s is None:
        return None
    s = " ".join(str(s).split())  # trims and collapses repeated spaces
    return s or None


def to_float(s) -> float | None:
    try:
        return float(s) if s not in (None, "") else None
    except (TypeError, ValueError):
        return None


def transform_countries(wb_countries: list[dict], rep: Report):
    """Split the World Bank country list into region, income group and
    country tables, keeping only real economies (not aggregates)."""
    regions, incomes, countries = {}, {}, []
    for c in wb_countries:
        region_id = (c.get("region") or {}).get("id", "").strip()
        if region_id in ("", "NA") or clean_text((c.get("region") or {}).get("value")) == "Aggregates":
            rep.add("wb_aggregates_dropped", 1)
            continue
        iso3 = clean_text(c.get("id"))
        if not iso3 or len(iso3) != 3 or not iso3.isalpha():
            rep.add("wb_bad_country_code_dropped", 1)
            continue
        regions[region_id] = clean_text(c["region"]["value"])

        inc = c.get("incomeLevel") or {}
        inc_id = clean_text(inc.get("id"))
        if inc_id in INCOME_ORDER:
            incomes[inc_id] = clean_text(inc.get("value"))
        else:
            inc_id = None  # "Not classified" is stored as NULL, not as a fake group

        lat, lon = to_float(c.get("latitude")), to_float(c.get("longitude"))
        countries.append({
            "iso3": iso3.upper(),
            "country_name": clean_text(c.get("name")),
            "region_code": region_id,
            "income_code": inc_id,
            "capital_city": clean_text(c.get("capitalCity")),
            "latitude": lat if lat is not None and -90 <= lat <= 90 else None,
            "longitude": lon if lon is not None and -180 <= lon <= 180 else None,
        })

    region_df = pd.DataFrame(sorted(regions.items()), columns=["region_code", "region_name"])
    income_df = pd.DataFrame(
        [(k, v, INCOME_ORDER[k]) for k, v in incomes.items()],
        columns=["income_code", "income_name", "sort_order"],
    ).sort_values("sort_order")
    country_df = pd.DataFrame(countries).drop_duplicates("iso3", keep="last")
    rep.add("countries_kept", len(country_df))
    return region_df, income_df, country_df


def transform_wb_observations(wb_indicators: dict, valid_iso3: set[str], rep: Report) -> pd.DataFrame:
    frames = []
    for code, rows in wb_indicators.items():
        df = pd.DataFrame({
            "iso3": [(r.get("countryiso3code") or (r.get("country") or {}).get("id") or "").strip().upper()
                     for r in rows],
            "year": [r.get("date") for r in rows],
            "value": [r.get("value") for r in rows],
        })
        df["indicator_code"] = code
        df["year"] = pd.to_numeric(df["year"], errors="coerce")
        df["value"] = pd.to_numeric(df["value"], errors="coerce")

        not_country = ~df["iso3"].isin(valid_iso3)
        rep.add(f"wb_{code}_aggregate_rows_dropped", not_country.sum())
        df = df[~not_country]
        missing = df["value"].isna() | df["year"].isna()
        rep.add(f"wb_{code}_missing_values_dropped", missing.sum())
        df = df[~missing]
        bad = df["value"] < 0
        rep.add(f"wb_{code}_negative_values_dropped", bad.sum())
        frames.append(df[~bad])
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def build_owid_alias(owid: dict, valid_iso3: set[str], rep: Report) -> dict[str, str]:
    """Map every OWID country code to a World Bank iso3, or leave it out."""
    codes = set()
    for df in owid.values():
        codes |= set(df["iso_code"].dropna().astype(str).str.strip().str.upper())
    alias = {}
    for code in sorted(codes):
        target = OWID_CODE_FIXES.get(code, code)
        if target in valid_iso3:
            alias[code] = target
        else:
            rep.add("owid_codes_without_wb_match", 1)
            log.debug("OWID code %s has no World Bank country; dropped", code)
    return alias


def transform_owid_observations(owid: dict, alias: dict[str, str], rep: Report) -> pd.DataFrame:
    frames = []
    for code, (file, column, _name, _unit, (lo, hi)) in OWID_INDICATORS.items():
        src = owid[file]
        if column not in src.columns:
            raise RuntimeError(f"OWID file '{file}' no longer has column '{column}'")
        df = src[["iso_code", "year", column]].rename(columns={column: "value"}).copy()
        df["source_code"] = df["iso_code"].astype("string").str.strip().str.upper()

        no_code = df["source_code"].isna()          # regions such as "Africa" have no code
        rep.add(f"owid_{code}_rows_without_code_dropped", no_code.sum())
        df = df[~no_code]
        df["iso3"] = df["source_code"].map(alias)
        unmatched = df["iso3"].isna()
        rep.add(f"owid_{code}_unmatched_rows_dropped", unmatched.sum())
        df = df[~unmatched]

        df["year"] = pd.to_numeric(df["year"], errors="coerce")
        df = df[df["year"].between(START_YEAR, END_YEAR)]
        df["value"] = pd.to_numeric(df["value"], errors="coerce")
        missing = df["value"].isna()
        rep.add(f"owid_{code}_missing_values_dropped", missing.sum())
        df = df[~missing]
        out_of_range = ~df["value"].between(lo, hi)
        rep.add(f"owid_{code}_out_of_range_dropped", out_of_range.sum())
        df = df[~out_of_range]

        df["indicator_code"] = code
        frames.append(df[["iso3", "year", "value", "indicator_code"]])
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def transform(raw: dict):
    rep = Report()
    region_df, income_df, country_df = transform_countries(raw["wb_countries"], rep)
    valid = set(country_df["iso3"])

    wb_obs = transform_wb_observations(raw["wb_indicators"], valid, rep)
    alias = build_owid_alias(raw["owid"], valid, rep)
    owid_obs = transform_owid_observations(raw["owid"], alias, rep)

    obs = pd.concat([wb_obs, owid_obs], ignore_index=True)
    obs["year"] = obs["year"].astype(int)
    before = len(obs)
    obs = obs.drop_duplicates(["iso3", "indicator_code", "year"], keep="last")
    rep.add("duplicate_observations_dropped", before - len(obs))
    rep.add("observations_final", len(obs))

    alias_rows = [(1, iso3, iso3) for iso3 in sorted(valid)] + \
                 [(2, src, iso3) for src, iso3 in sorted(alias.items())]
    alias_df = pd.DataFrame(alias_rows, columns=["source_id", "source_country_code", "iso3"])

    indicator_rows = [(code, name, unit, 1, series) for code, (series, name, unit) in WB_INDICATORS.items()] + \
                     [(code, name, unit, 2, col) for code, (_f, col, name, unit, _r) in OWID_INDICATORS.items()]
    indicator_df = pd.DataFrame(indicator_rows, columns=[
        "indicator_code", "indicator_name", "unit", "source_id", "source_series_code"])

    return {
        "data_source": pd.DataFrame(SOURCES, columns=["source_id", "source_code", "source_name", "source_url"]),
        "region": region_df,
        "income_group": income_df,
        "country": country_df,
        "country_alias": alias_df,
        "indicator": indicator_df,
        "observation": obs[["iso3", "indicator_code", "year", "value"]],
    }, rep


# ---------------------------------------------------------------------------
# Load
# ---------------------------------------------------------------------------

UPSERT_SQL = {
    "data_source": """
        INSERT INTO data_source (source_id, source_code, source_name, source_url) VALUES %s
        ON CONFLICT (source_id) DO UPDATE SET source_code = EXCLUDED.source_code,
            source_name = EXCLUDED.source_name, source_url = EXCLUDED.source_url""",
    "region": """
        INSERT INTO region (region_code, region_name) VALUES %s
        ON CONFLICT (region_code) DO UPDATE SET region_name = EXCLUDED.region_name""",
    "income_group": """
        INSERT INTO income_group (income_code, income_name, sort_order) VALUES %s
        ON CONFLICT (income_code) DO UPDATE SET income_name = EXCLUDED.income_name,
            sort_order = EXCLUDED.sort_order""",
    "country": """
        INSERT INTO country (iso3, country_name, region_code, income_code, capital_city, latitude, longitude)
        VALUES %s
        ON CONFLICT (iso3) DO UPDATE SET country_name = EXCLUDED.country_name,
            region_code = EXCLUDED.region_code, income_code = EXCLUDED.income_code,
            capital_city = EXCLUDED.capital_city, latitude = EXCLUDED.latitude,
            longitude = EXCLUDED.longitude""",
    "country_alias": """
        INSERT INTO country_alias (source_id, source_country_code, iso3) VALUES %s
        ON CONFLICT (source_id, source_country_code) DO UPDATE SET iso3 = EXCLUDED.iso3""",
    "indicator": """
        INSERT INTO indicator (indicator_code, indicator_name, unit, source_id, source_series_code) VALUES %s
        ON CONFLICT (indicator_code) DO UPDATE SET indicator_name = EXCLUDED.indicator_name,
            unit = EXCLUDED.unit, source_id = EXCLUDED.source_id,
            source_series_code = EXCLUDED.source_series_code""",
}

STAGE_SQL = """
    CREATE TEMP TABLE stg_observation (
        iso3 CHAR(3), indicator_code TEXT, year SMALLINT, value DOUBLE PRECISION
    ) ON COMMIT DROP"""

# Insert new facts, update changed ones, leave identical ones alone.
# RETURNING (xmax = 0) is true for inserted rows, false for updated rows.
MERGE_SQL = """
    INSERT INTO observation (iso3, indicator_code, year, value)
    SELECT iso3, indicator_code, year, value FROM stg_observation
    ON CONFLICT (iso3, indicator_code, year) DO UPDATE
        SET value = EXCLUDED.value, loaded_at = now()
        WHERE observation.value IS DISTINCT FROM EXCLUDED.value
    RETURNING (xmax = 0) AS inserted"""

# Remove facts the source no longer publishes, but only for indicators
# that were actually delivered in this run (a failed source deletes nothing).
DELETE_STALE_SQL = """
    DELETE FROM observation o
    WHERE o.indicator_code IN (SELECT DISTINCT indicator_code FROM stg_observation)
      AND NOT EXISTS (SELECT 1 FROM stg_observation s
                      WHERE s.iso3 = o.iso3 AND s.indicator_code = o.indicator_code AND s.year = o.year)"""


def records(df: pd.DataFrame) -> list[tuple]:
    """DataFrame -> list of tuples with NaN turned into None (SQL NULL)."""
    clean = df.astype(object).where(pd.notna(df), None)
    return [tuple(r) for r in clean.itertuples(index=False, name=None)]


def get_database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    secrets = ROOT / ".streamlit" / "secrets.toml"
    if not url and secrets.exists():
        url = tomllib.loads(secrets.read_text()).get("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL is not set. Put it in .streamlit/secrets.toml (see README).")
    return url


def load(tables: dict, rep: Report) -> None:
    import psycopg2
    from psycopg2.extras import execute_values

    conn = psycopg2.connect(get_database_url())
    try:
        with conn, conn.cursor() as cur:  # one transaction: all or nothing
            for f in ("01_schema.sql", "02_analytics.sql"):
                cur.execute((SQL_DIR / f).read_text())
            cur.execute("INSERT INTO etl_run DEFAULT VALUES RETURNING run_id")
            run_id = cur.fetchone()[0]

        with conn, conn.cursor() as cur:
            for name in ("data_source", "region", "income_group", "country", "country_alias", "indicator"):
                execute_values(cur, UPSERT_SQL[name], records(tables[name]))
                log.info("Upserted %-14s %6d rows", name, len(tables[name]))

            cur.execute(STAGE_SQL)
            execute_values(cur, "INSERT INTO stg_observation VALUES %s",
                           records(tables["observation"]), page_size=10_000)
            cur.execute(MERGE_SQL)
            flags = [r[0] for r in cur.fetchall()]
            inserted, updated = sum(flags), len(flags) - sum(flags)
            unchanged = len(tables["observation"]) - len(flags)
            cur.execute(DELETE_STALE_SQL)
            rep.add("stale_observations_deleted", cur.rowcount)
            log.info("Observations: %d inserted, %d updated, %d unchanged, %d stale deleted",
                     inserted, updated, unchanged, cur.rowcount)

            cur.execute("""UPDATE etl_run SET finished_at = now(), status = 'succeeded',
                           rows_inserted = %s, rows_updated = %s, rows_unchanged = %s, notes = %s
                           WHERE run_id = %s""",
                        (inserted, updated, unchanged, json.dumps(rep.items), run_id))

        # Refresh outside the load transaction; CONCURRENTLY keeps the app readable.
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY mv_country_year")
            cur.execute("ANALYZE observation; ANALYZE mv_country_year;")
        log.info("Refreshed mv_country_year")
    except Exception as exc:
        conn.rollback()
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("""UPDATE etl_run SET finished_at = now(), status = 'failed', notes = %s
                           WHERE status = 'running'""", (str(exc)[:2000],))
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="use cached files in data/raw")
    ap.add_argument("--dry-run", action="store_true", help="do not touch the database")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    t0 = time.time()
    raw = extract(offline=args.offline)
    tables, rep = transform(raw)
    log.info("Transform report:\n%s", json.dumps(rep.items, indent=2))
    if args.dry_run:
        for name, df in tables.items():
            log.info("%-14s %7d rows", name, len(df))
        return
    load(tables, rep)
    log.info("Done in %.1fs", time.time() - t0)


if __name__ == "__main__":
    main()
