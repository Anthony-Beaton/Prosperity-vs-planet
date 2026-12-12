"""
Every SQL statement the app runs, in one place.
Parameters use psycopg2's %s placeholders, so values are never pasted
into the SQL text (no SQL injection). Lists are passed as Postgres arrays.
"""

# Years where the World row has emissions AND GDP for >= 90% of people.
YEAR_BOUNDS = """
    SELECT MIN(year) AS first_year, MAX(year) AS last_year
    FROM v_region_year
    WHERE region_name = 'World' AND pop_coverage_pct >= 90
"""

REGIONS = "SELECT region_name FROM region ORDER BY region_name"

COUNTRIES = """
    SELECT DISTINCT iso3, country_name
    FROM mv_country_year
    WHERE co2_mt IS NOT NULL AND gdp_pc IS NOT NULL
    ORDER BY country_name
"""

WORLD_KPIS = """
    SELECT year, co2_mt, co2_t_pc, gdp_pc, life_exp, population, pop_coverage_pct
    FROM v_region_year
    WHERE region_name = 'World' AND year IN (%s, %s)
    ORDER BY year
"""

SNAPSHOT = """
    SELECT iso3, country_name, region_name, income_name, population,
           gdp_pc, life_exp, co2_t_pc, kg_co2_per_usd, renew_share
    FROM mv_country_year
    WHERE year = %s
      AND region_name = ANY(%s)
      AND COALESCE(population, 0) >= %s
"""

REGION_TREND = """
    SELECT region_name, year, co2_t_pc, gdp_pc, life_exp, pop_coverage_pct
    FROM v_region_year
    WHERE year BETWEEN %s AND %s
    ORDER BY region_name, year
"""

DECOUPLING = """
    SELECT *
    FROM f_decoupling(%s, %s)
    WHERE region_name = ANY(%s)
      AND population >= %s
    ORDER BY decoupling_gap DESC
"""

# Share of people (all countries with data, before filters) by category.
DECOUPLING_POP_SHARE = """
    SELECT category,
           COUNT(*)                                       AS countries,
           SUM(population)                                AS population,
           100.0 * SUM(population) / SUM(SUM(population)) OVER () AS pop_share_pct
    FROM f_decoupling(%s, %s)
    GROUP BY category
"""

COUNTRY_LATEST = """
    SELECT *
    FROM mv_country_year
    WHERE iso3 = %s AND gdp_pc IS NOT NULL AND co2_mt IS NOT NULL
    ORDER BY year DESC
    LIMIT 1
"""

COUNTRY_PEAK = "SELECT * FROM v_country_peak WHERE iso3 = %s"

# Index GDP, CO2 and population to 100 in the first year with all three.
COUNTRY_INDEXED = """
    SELECT year,
           100 * gdp_total_usd / FIRST_VALUE(gdp_total_usd) OVER w AS "Economy (GDP)",
           100 * co2_mt        / FIRST_VALUE(co2_mt)        OVER w AS "CO₂ emissions",
           100 * population    / FIRST_VALUE(population)    OVER w AS "Population"
    FROM mv_country_year
    WHERE iso3 = %s AND year >= %s
      AND gdp_total_usd > 0 AND co2_mt > 0 AND population > 0
    WINDOW w AS (ORDER BY year)
    ORDER BY year
"""

COUNTRY_VS_PEERS = """
    SELECT c.year,
           c.co2_t_pc  AS country,
           r.co2_t_pc  AS region,
           w.co2_t_pc  AS world
    FROM mv_country_year c
    JOIN v_region_year r ON r.region_name = c.region_name AND r.year = c.year
    JOIN v_region_year w ON w.region_name = 'World'       AND w.year = c.year
    WHERE c.iso3 = %s AND c.co2_t_pc IS NOT NULL
    ORDER BY c.year
"""

COUNTRY_ENERGY = """
    SELECT year, renew_share AS "Renewables", fossil_share AS "Fossil fuels"
    FROM mv_country_year
    WHERE iso3 = %s AND (renew_share IS NOT NULL OR fossil_share IS NOT NULL)
    ORDER BY year
"""

COUNTRY_GROWTH = """
    SELECT year, gdp_pc_growth_pct, co2_growth_pct
    FROM v_country_growth
    WHERE iso3 = %s AND year >= %s
    ORDER BY year
"""

HEALTH = """
    SELECT iso3, country_name, region_name,
           COALESCE(income_name, 'Not classified') AS income_name,
           COALESCE(income_order, 9)               AS income_order,
           year, population, co2_t_pc, life_exp
    FROM mv_country_year
    WHERE co2_t_pc > 0 AND life_exp IS NOT NULL AND population >= %s
      AND region_name = ANY(%s)
      AND year BETWEEN %s AND %s
    ORDER BY year, income_order
"""

HEALTH_STATS = """
    WITH w AS (SELECT co2_t_pc FROM v_region_year WHERE region_name = 'World' AND year = %s)
    SELECT CORR(LN(m.co2_t_pc), m.life_exp)                          AS r_log,
           COUNT(*)                                                  AS n,
           (SELECT co2_t_pc FROM w)                                  AS world_co2_t_pc,
           COUNT(*) FILTER (WHERE m.life_exp >= 75
                              AND m.co2_t_pc < (SELECT co2_t_pc FROM w)) AS sweet_spot_n,
           STRING_AGG(m.country_name, ', ' ORDER BY m.life_exp DESC)
               FILTER (WHERE m.life_exp >= 75
                         AND m.co2_t_pc < (SELECT co2_t_pc FROM w))      AS sweet_spot_names
    FROM mv_country_year m
    WHERE m.year = %s AND m.co2_t_pc > 0 AND m.life_exp IS NOT NULL
      AND m.population >= %s AND m.region_name = ANY(%s)
"""

COVERAGE = """
    SELECT indicator_name || ' (' || source_code || ')' AS indicator, year, pct_of_countries
    FROM v_indicator_coverage
    WHERE year BETWEEN %s AND %s
    ORDER BY indicator, year
"""

DB_COUNTS = """
    SELECT (SELECT COUNT(*) FROM country)       AS countries,
           (SELECT COUNT(*) FROM indicator)     AS indicators,
           (SELECT COUNT(*) FROM observation)   AS observations,
           (SELECT COUNT(*) FROM country_alias) AS aliases
"""

ETL_RUNS = """
    SELECT run_id, started_at, finished_at, status,
           rows_inserted, rows_updated, rows_unchanged, notes
    FROM etl_run
    ORDER BY run_id DESC
    LIMIT 10
"""
