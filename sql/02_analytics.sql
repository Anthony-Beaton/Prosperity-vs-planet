-- =====================================================================
-- Prosperity vs. Planet — derived information
-- Materialized view, views and a parameterized function that turn the
-- normalized facts into the measures the app shows.
-- Safe to run more than once.
-- =====================================================================

-- ---------------------------------------------------------------------
-- 1. mv_country_year: one wide row per country-year, with derived
--    measures that combine BOTH sources (OWID emissions divided by
--    World Bank population and GDP). Materialized because the pivot runs
--    over every observation and the app reads it on every interaction;
--    the ETL refreshes it CONCURRENTLY so readers are never blocked.
-- ---------------------------------------------------------------------
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_country_year AS
WITH wide AS (
    SELECT iso3,
           year,
           MAX(value) FILTER (WHERE indicator_code = 'pop')          AS population,
           MAX(value) FILTER (WHERE indicator_code = 'gdp_pc')       AS gdp_pc,
           MAX(value) FILTER (WHERE indicator_code = 'life_exp')     AS life_exp,
           MAX(value) FILTER (WHERE indicator_code = 'co2_mt')       AS co2_mt,
           MAX(value) FILTER (WHERE indicator_code = 'renew_share')  AS renew_share,
           MAX(value) FILTER (WHERE indicator_code = 'fossil_share') AS fossil_share
    FROM observation
    GROUP BY iso3, year
)
SELECT c.iso3,
       c.country_name,
       r.region_name,
       ig.income_name,
       ig.sort_order                                         AS income_order,
       w.year,
       w.population,
       w.gdp_pc,                                             -- constant 2015 US$
       w.life_exp,                                           -- years
       w.co2_mt,                                             -- million tonnes
       w.renew_share,                                        -- % of primary energy
       w.fossil_share,                                       -- % of primary energy
       w.gdp_pc * w.population                               AS gdp_total_usd,
       w.co2_mt * 1e6 / NULLIF(w.population, 0)              AS co2_t_pc,        -- tonnes per person
       w.co2_mt * 1e9 / NULLIF(w.gdp_pc * w.population, 0)   AS kg_co2_per_usd   -- carbon intensity
FROM wide w
JOIN country c        USING (iso3)
JOIN region r         USING (region_code)
LEFT JOIN income_group ig USING (income_code);

-- Required for REFRESH ... CONCURRENTLY, and serves country lookups.
CREATE UNIQUE INDEX IF NOT EXISTS ux_mv_country_year ON mv_country_year (iso3, year);
CREATE INDEX IF NOT EXISTS ix_mv_country_year_year   ON mv_country_year (year);


-- ---------------------------------------------------------------------
-- 2. v_region_year: regional and world totals per year.
--    Ratios are computed from SUMS (total CO2 / total people), never as
--    an average of country ratios, so Tuvalu does not weigh as much as
--    China. Each ratio only uses countries that report BOTH parts, and
--    population coverage is reported so gaps are visible.
--    GROUPING SETS produces the region rows and the World row in one pass.
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_region_year AS
SELECT COALESCE(region_name, 'World')                                    AS region_name,
       year,
       COUNT(*)                                                          AS countries,
       SUM(population)                                                   AS population,
       SUM(co2_mt)                                                       AS co2_mt,
       SUM(co2_mt * 1e6) FILTER (WHERE co2_mt IS NOT NULL AND population IS NOT NULL)
         / NULLIF(SUM(population) FILTER (WHERE co2_mt IS NOT NULL AND population IS NOT NULL), 0)
                                                                         AS co2_t_pc,
       SUM(gdp_total_usd) FILTER (WHERE gdp_total_usd IS NOT NULL)
         / NULLIF(SUM(population) FILTER (WHERE gdp_total_usd IS NOT NULL), 0)
                                                                         AS gdp_pc,
       SUM(life_exp * population) FILTER (WHERE life_exp IS NOT NULL AND population IS NOT NULL)
         / NULLIF(SUM(population) FILTER (WHERE life_exp IS NOT NULL AND population IS NOT NULL), 0)
                                                                         AS life_exp,
       100.0 * SUM(population) FILTER (WHERE co2_mt IS NOT NULL AND gdp_total_usd IS NOT NULL)
         / NULLIF(SUM(population), 0)                                    AS pop_coverage_pct
FROM mv_country_year
GROUP BY GROUPING SETS ((region_name, year), (year));


-- ---------------------------------------------------------------------
-- 3. v_country_growth: year-over-year growth with window functions.
--    Growth is only reported when the previous row is exactly the
--    previous year, so a gap in the data never masquerades as growth.
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_country_growth AS
SELECT iso3,
       country_name,
       year,
       gdp_pc,
       co2_mt,
       co2_t_pc,
       CASE WHEN LAG(year) OVER w = year - 1
            THEN 100.0 * (gdp_pc / NULLIF(LAG(gdp_pc) OVER w, 0) - 1) END  AS gdp_pc_growth_pct,
       CASE WHEN LAG(year) OVER w = year - 1
            THEN 100.0 * (co2_mt / NULLIF(LAG(co2_mt) OVER w, 0) - 1) END  AS co2_growth_pct,
       AVG(co2_t_pc) OVER (PARTITION BY iso3 ORDER BY year
                           RANGE BETWEEN 4 PRECEDING AND CURRENT ROW)       AS co2_t_pc_5yr_avg
FROM mv_country_year
WINDOW w AS (PARTITION BY iso3 ORDER BY year);


-- ---------------------------------------------------------------------
-- 4. v_country_peak: has each country's CO2 already peaked?
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_country_peak AS
WITH peak AS (
    SELECT DISTINCT ON (iso3) iso3, year AS peak_year, co2_mt AS peak_co2_mt
    FROM mv_country_year
    WHERE co2_mt IS NOT NULL
    ORDER BY iso3, co2_mt DESC, year DESC
),
latest AS (
    SELECT DISTINCT ON (iso3) iso3, year AS latest_year, co2_mt AS latest_co2_mt
    FROM mv_country_year
    WHERE co2_mt IS NOT NULL
    ORDER BY iso3, year DESC
)
SELECT p.iso3,
       p.peak_year,
       p.peak_co2_mt,
       l.latest_year,
       l.latest_co2_mt,
       100.0 * (l.latest_co2_mt / NULLIF(p.peak_co2_mt, 0) - 1) AS pct_vs_peak
FROM peak p
JOIN latest l USING (iso3);


-- ---------------------------------------------------------------------
-- 5. f_decoupling(start, end): the project's headline question.
--    Did the economy grow while emissions fell? Compares compound
--    annual growth of total GDP with that of total CO2, classifies each
--    country, and ranks it within its region.
--    Countries missing either endpoint are excluded (not guessed).
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION f_decoupling(p_start INT, p_end INT)
RETURNS TABLE (
    iso3             CHAR(3),
    country_name     TEXT,
    region_name      TEXT,
    income_name      TEXT,
    population       DOUBLE PRECISION,
    gdp_cagr_pct     DOUBLE PRECISION,
    co2_cagr_pct     DOUBLE PRECISION,
    gdp_change_pct   DOUBLE PRECISION,
    co2_change_pct   DOUBLE PRECISION,
    decoupling_gap   DOUBLE PRECISION,
    co2_t_pc_end     DOUBLE PRECISION,
    category         TEXT,
    region_rank      INT
)
LANGUAGE sql STABLE AS $$
    WITH paired AS (
        SELECT e.iso3, e.country_name, e.region_name, e.income_name, e.population,
               s.gdp_total_usd AS g0, e.gdp_total_usd AS g1,
               s.co2_mt        AS c0, e.co2_mt        AS c1,
               e.co2_t_pc
        FROM mv_country_year s
        JOIN mv_country_year e ON e.iso3 = s.iso3 AND e.year = p_end
        WHERE s.year = p_start
          AND p_end > p_start
          AND s.gdp_total_usd > 0 AND e.gdp_total_usd > 0
          AND s.co2_mt > 0        AND e.co2_mt > 0
    ),
    rates AS (
        SELECT *,
               100.0 * (POWER(g1 / g0, 1.0 / (p_end - p_start)) - 1) AS gdp_cagr,
               100.0 * (POWER(c1 / c0, 1.0 / (p_end - p_start)) - 1) AS co2_cagr
        FROM paired
    )
    SELECT iso3, country_name, region_name, income_name, population,
           gdp_cagr,
           co2_cagr,
           100.0 * (g1 / g0 - 1),
           100.0 * (c1 / c0 - 1),
           gdp_cagr - co2_cagr,
           co2_t_pc,
           CASE WHEN gdp_cagr <= 0       THEN 'Economy shrank'
                WHEN co2_cagr <  0       THEN 'Absolute decoupling'
                WHEN co2_cagr <  gdp_cagr THEN 'Relative decoupling'
                ELSE 'Emissions outpaced growth' END,
           (RANK() OVER (PARTITION BY region_name ORDER BY gdp_cagr - co2_cagr DESC))::INT
    FROM rates;
$$;


-- ---------------------------------------------------------------------
-- 6. v_indicator_coverage: data-quality view shown in the app.
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_indicator_coverage AS
SELECT i.indicator_code,
       i.indicator_name,
       ds.source_code,
       o.year,
       COUNT(*)                                                       AS countries_with_data,
       ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM country), 1)    AS pct_of_countries
FROM observation o
JOIN indicator i    USING (indicator_code)
JOIN data_source ds USING (source_id)
GROUP BY i.indicator_code, i.indicator_name, ds.source_code, o.year;
