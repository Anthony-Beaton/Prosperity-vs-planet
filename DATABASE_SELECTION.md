# Database research and selection

Content for the Excel comparison template (five databases, last three columns),
plus the justification of the choice. Rewrite it in your own words before submitting.

| Name | Type | Good choice when… | Less suitable when… | Commonly used for… |
|---|---|---|---|---|
| **PostgreSQL / Supabase** (chosen) | Relational database with JSONB support | Data has clear entities and relationships that must be joined and kept consistent (keys, constraints, transactions); you need rich SQL (window functions, CTEs, grouping sets, materialized views); a free hosted instance is needed for a live app | Data has no stable structure; write volume or data size needs horizontal scaling across many machines; workloads are petabyte-scale analytics | Web and business applications, analytics on moderate data, geospatial apps (PostGIS), backends for dashboards |
| **MongoDB / Atlas** | Document database | Records are self-contained documents with varying fields; the app reads one whole object at a time (e.g. a user profile); schema changes often | Many-to-many relationships and cross-entity joins dominate; strict referential integrity is required; heavy ad hoc aggregation across collections | Content management, product catalogs, mobile/web app backends, event and log storage |
| **Google BigQuery** | Serverless cloud data warehouse | Very large tables scanned with analytical SQL; no servers to manage; data already in Google Cloud or public datasets | Small data with frequent row-level updates (upserts); low-latency app queries on every click; the free sandbox's 60-day table expiry is a problem | Enterprise BI, log analytics, ad-hoc analysis of billions of rows, ML feature preparation |
| **Snowflake** | Cloud data warehouse and data platform | Many teams share large analytical data; compute must scale separately from storage; ELT pipelines with dbt | Small projects on a budget (the trial ends after 30 days or credits); transactional apps; enforced foreign keys needed (Snowflake does not enforce them) | Corporate data warehouses, data sharing between companies, ELT pipelines |
| **Amazon DynamoDB** | Key-value and document database | Access patterns are known in advance and served by key lookups at any scale with single-digit-millisecond latency | Ad hoc queries, joins, grouping and analytics; access patterns change; relational integrity needed | Shopping carts, session stores, gaming leaderboards, IoT and high-traffic serverless apps |

## Justification of the choice

My project joins two sources (World Bank and Our World in Data) by country
and year. The core of the work is **relationships and integrity**: every
measurement must belong to one real country and one indicator, country codes
from two publishers must be reconciled, and aggregates such as "World" must
never be double-counted. PostgreSQL enforces this with primary keys, foreign
keys and CHECK constraints, and it loads data inside transactions, so a failed
run changes nothing.

The app's questions are **analytical SQL**: growth rates, rankings within
regions, population-weighted averages and regional totals. PostgreSQL supports
window functions, `GROUPING SETS`, `FILTER` and materialized views, so these
calculations live in the database rather than in Python.

The data is small (under 100k rows), so a warehouse (BigQuery, Snowflake)
would add cost, trial limits and query latency without a benefit, and neither
enforces foreign keys. MongoDB would suit a one-document-per-country page but
makes cross-country aggregation and integrity harder. DynamoDB requires
access patterns to be fixed in advance and cannot do the ad hoc grouping the
app needs. Supabase provides a free hosted PostgreSQL that the deployed
Streamlit app can query live.
