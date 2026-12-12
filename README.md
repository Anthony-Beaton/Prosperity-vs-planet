# Prosperity vs. Planet

Author: Anthony Beaton

Live app: https://prosperity-vs-planet-fjztcjfyilth4rc7djiv8r.streamlit.app/
## What I built

An app that shows whether countries can grow their economies and live longer while cutting CO2 emissions. It combines World Bank data with Our World in Data emissions data in a PostgreSQL database.

Questions it answers:

* Which countries grew their economy while cutting CO2?
* How do countries compare on emissions, wealth, health and clean energy?
* Do long lives require high emissions?

Users can filter by year, time period, region and country size. Every chart runs a live query on the database.

## Data sources

* World Bank (API): GDP per person, population, life expectancy, region and income group.
* Our World in Data (CSV): CO2 emissions and share of renewable and fossil energy.

## How it works

1. Load: etl.py downloads both sources and loads them into Supabase (PostgreSQL).
2. Clean: it removes region totals like "World" so nothing is counted twice, matches country codes between the two sources, and drops missing or invalid values.
3. Store: the data goes into linked tables (country, region, income\_group, indicator, observation). Every value belongs to one country, one measure and one year.
4. Calculate: SQL views compute CO2 per person, CO2 per dollar of GDP, region and world totals, yearly growth, and which countries grew while cutting CO2.
5. Show: app.py (Streamlit) queries the database live and displays maps and charts.

The load can be rerun safely. A second run adds no duplicates.

Result: 217 countries and about 35,000 data points from 1990 to today.

## Why I made these choices

* PostgreSQL: the data is relational (countries, years, measures) and needs joins and calculations. Supabase is free and online, so the app can connect to it.
* Linked tables in third normal form: each fact is stored once, and keys make sure every value belongs to a real country.
* One population source: I use World Bank population for all per-person numbers so they are consistent.
* Region totals are total CO2 divided by total people, not an average of countries, so small countries don't skew results.

## Limitations

* Emissions are counted where they are produced, not where goods are consumed.
* Growth compares two years, so a bad year at either end can affect results.
* Countries missing data for a year are left out instead of estimated.
* The health chart shows a relationship, not a cause.

## Alternatives considered

* MongoDB: good for storing one document per country, but weaker for joins and comparisons across countries.
* BigQuery or Snowflake: built for much bigger data and have trial limits.

## How to run it

1. pip install -r requirements.txt
2. Copy .streamlit/secrets.toml.example to .streamlit/secrets.toml and add your database link.
3. python etl.py
4. streamlit run app.py

## Files

* etl.py: loads and cleans the data
* sql/01\_schema.sql: tables
* sql/02\_analytics.sql: calculations
* queries.py: queries used by the app
* app.py: the app

## Use of AI

I used AI to help write the ETL script, SQL queries, and app code. I set up the database, ran and tested the pipeline, loaded the data and reviewed the results.

