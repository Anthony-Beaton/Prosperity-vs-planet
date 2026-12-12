"""
Offline test of the ETL transform + load SQL against a real PostgreSQL.

Builds small fake raw files in the exact shapes the World Bank API and
OWID CSVs use, runs the transform, then writes a psql script that runs
the same schema, upsert, merge and delete SQL as etl.py. Running the
script twice proves the load is idempotent.

    python tests/test_pipeline.py > /tmp/load.sql
    psql "$DATABASE_URL" -f /tmp/load.sql
"""
import math
import random
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import etl  # noqa: E402

random.seed(7)
YEARS = range(1990, 2024)

COUNTRIES = [  # iso3, name, region id, region value, income id
    ("USA", "United States", "NAC", "North America", "HIC"),
    ("CHN", "China", "EAS", "East Asia & Pacific ", "UMC"),     # trailing space as in the real API
    ("IND", "India", "SAS", "South Asia", "LMC"),
    ("DEU", "Germany", "ECS", "Europe & Central Asia", "HIC"),
    ("GBR", "United Kingdom", "ECS", "Europe & Central Asia", "HIC"),
    ("XKX", "Kosovo", "ECS", "Europe & Central Asia", "UMC"),
    ("NGA", "Nigeria", "SSF", "Sub-Saharan Africa ", "LMC"),
    ("VEN", "Venezuela, RB", "LCN", "Latin America & Caribbean ", "INX"),
]
AGGREGATES = [("WLD", "World"), ("HIC", "High income")]

def wb_country(iso3, name, rid, rval, inc):
    return {"id": iso3, "iso2Code": iso3[:2], "name": name,
            "region": {"id": rid, "iso2code": "Z0", "value": rval},
            "adminregion": {"id": "", "iso2code": "", "value": ""},
            "incomeLevel": {"id": inc, "iso2code": "XD", "value": {
                "HIC": "High income", "UMC": "Upper middle income",
                "LMC": "Lower middle income", "INX": "Not classified"}[inc]},
            "lendingType": {"id": "IBD", "iso2code": "XF", "value": "IBRD"},
            "capitalCity": "Capital", "longitude": "10.5", "latitude": "45.2"}

def fake_raw():
    wb_countries = [wb_country(*c) for c in COUNTRIES] + [
        {"id": code, "iso2Code": "1W", "name": name,
         "region": {"id": "NA", "iso2code": "NA", "value": "Aggregates"},
         "adminregion": {"id": "", "iso2code": "", "value": ""},
         "incomeLevel": {"id": "NA", "iso2code": "NA", "value": "Aggregates"},
         "lendingType": {"id": "", "iso2code": "", "value": "Aggregates"},
         "capitalCity": "", "longitude": "", "latitude": ""} for code, name in AGGREGATES]

    base = {"USA": (330e6, 55000, 78, 5000), "CHN": (1400e6, 9000, 76, 11000),
            "IND": (1400e6, 2000, 70, 2700), "DEU": (83e6, 42000, 81, 650),
            "GBR": (67e6, 41000, 81, 320), "XKX": (1.8e6, 4000, 76, 8),
            "NGA": (200e6, 2400, 54, 120), "VEN": (28e6, 12000, 72, 100), "WLD": (8e9, 11000, 72, 37000)}

    def wb_rows(series, idx, growth):
        rows = []
        for code, vals in base.items():
            for y in YEARS:
                v = vals[idx] * (1 + growth) ** (y - 2023)
                if code == "NGA" and series == "SP.DYN.LE00.IN" and y == 2023:
                    v = None  # missing value
                rows.append({"indicator": {"id": series, "value": "x"},
                             "country": {"id": code[:2], "value": code},
                             "countryiso3code": code, "date": str(y),
                             "value": v, "unit": "", "obs_status": "", "decimal": 0})
        return rows

    wb_ind = {"pop": wb_rows("SP.POP.TOTL", 0, 0.01),
              "gdp_pc": wb_rows("NY.GDP.PCAP.KD", 1, 0.02),
              "life_exp": wb_rows("SP.DYN.LE00.IN", 2, 0.002)}

    owid_codes = {"USA": "United States", "CHN": "China", "IND": "India", "DEU": "Germany",
                  "GBR": "United Kingdom", "OWID_KOS": "Kosovo", "NGA": "Nigeria",
                  "VEN": "Venezuela", "OWID_WRL": "World", "OWID_USS": "USSR", None: "Africa"}
    co2_growth = {"USA": -0.01, "DEU": -0.02, "GBR": -0.03, "CHN": 0.05, "IND": 0.05}
    co2_rows, energy_rows = [], []
    for code, name in owid_codes.items():
        key = "XKX" if code == "OWID_KOS" else (code or "WLD")
        b = base.get(key, base["WLD"])
        for y in range(1980, 2025):
            co2 = b[3] * (1 + co2_growth.get(key, 0.01)) ** (y - 2023)
            co2_rows.append({"country": name, "year": y, "iso_code": code, "population": b[0],
                             "gdp": None, "co2": co2 if y != 2000 else float("nan"),
                             "co2_per_capita": co2 * 1e6 / b[0]})
            energy_rows.append({"country": name, "year": y, "iso_code": code,
                                "renewables_share_energy": 10 + (y - 1990) * 0.5,
                                "fossil_share_energy": 85 - (y - 1990) * 0.5 if code != "IND" or y != 2010 else 140})
    # one duplicate row, as happens when sources overlap
    co2_rows.append(dict(co2_rows[-50]))
    return {"wb_countries": wb_countries, "wb_indicators": wb_ind,
            "owid": {"co2": pd.DataFrame(co2_rows), "energy": pd.DataFrame(energy_rows)}}


def lit(v):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "NULL"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return repr(v)
    return "'" + str(v).replace("'", "''") + "'"


def values(df):
    recs = etl.records(df)
    for r in recs[:1]:
        for v in r:  # psycopg2 cannot adapt numpy scalars: make sure we pass plain Python
            assert v is None or type(v) in (int, float, str), (type(v), v)
    return ",\n".join("(" + ", ".join(lit(v) for v in r) + ")" for r in recs)


def main():
    tables, rep = etl.transform(fake_raw())
    print("-- report:", rep.items, file=sys.stderr)
    out = ["\\set ON_ERROR_STOP on", "BEGIN;"]
    for f in ("01_schema.sql", "02_analytics.sql"):
        out.append((etl.SQL_DIR / f).read_text())
    out.append("COMMIT; BEGIN;")
    for name in ("data_source", "region", "income_group", "country", "country_alias", "indicator"):
        out.append(etl.UPSERT_SQL[name].replace("%s", values(tables[name])) + ";")
    out.append(etl.STAGE_SQL + ";")
    out.append("INSERT INTO stg_observation VALUES " + values(tables["observation"]) + ";")
    out.append("WITH m AS (" + etl.MERGE_SQL + ") SELECT count(*) FILTER (WHERE inserted) AS inserted, "
               "count(*) FILTER (WHERE NOT inserted) AS updated FROM m;")
    out.append(etl.DELETE_STALE_SQL + ";")
    out.append("COMMIT;")
    out.append("REFRESH MATERIALIZED VIEW CONCURRENTLY mv_country_year;")
    print("\n".join(out))


if __name__ == "__main__":
    main()
