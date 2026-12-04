# PodPulse Data Platform

[![CI](https://github.com/nicole-xu-77/podpulse-data-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/nicole-xu-77/podpulse-data-platform/actions/workflows/ci.yml)

An end-to-end data engineering project for a podcast analytics product. It covers the full path from a live
REST API to a dimensional warehouse and a recommendation graph:

- **Ingestion**: a robust client for the [Podcast Index](https://podcastindex.org) API with request signing, throttling, retries with exponential backoff and cursor pagination.
- **Medallion pipeline**: Bronze, Silver and Gold layers, 12 automated data-quality checks with row-level logging and quarantine, and HMAC-SHA256 tokenization of personal data with a leak check.
- **Star-schema warehouse (MySQL 8.4)**: one row per listening session, a weighted bridge for many-to-many categories, and an **SCD Type 2** user dimension with point-in-time fact loading.
- **Query optimization**: profiled with `EXPLAIN ANALYZE`; a covering index cut the slowest query's join step by 63% and its runtime by 38%.
- **Graph database (Neo4j 5)**: a property graph for collaborative-filtering recommendations, audience overlap and shortest-path queries.
- **Dashboard (Streamlit)**: five pages plus an AI agent page on top of a DuckDB export of the warehouse and the graph results, so it runs without database servers.

Originally built on Amazon RDS for MySQL and Neo4j AuraDB. This repository packages the whole platform with Docker
so it runs locally, with no cloud account.

## Architecture

```text
 Podcast Index API ──► Bronze (raw JSON + audit columns)
                          │  12 quality checks ──► quarantine (rejected rows + reason)
                          ▼
 App DB tables ──────► Silver (typed, de-duplicated, PII tokenized) ──► Gold (demand vs. supply)
   (8 tables, 3NF)        │
                          ├──► MySQL: podpulse_bronze / _silver / _gold  ──► podpulse_dw star schema + SCD2
                          └──► Neo4j: User, Episode, Show, Publisher, Category graph
                                          │
             warehouse tables + graph results ──► DuckDB file ──► Streamlit dashboard
```

## Quick start

Requirements: [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```bash
git clone https://github.com/nicole-xu-77/podpulse-data-platform.git
cd podpulse-data-platform
cp .env.example .env          # then open .env and fill in the passwords and PII_SALT
docker compose up --build     # runs the whole pipeline once (a few minutes the first time)
```

When the `pipeline` container prints `Done.`:

| What | Where |
| --- | --- |
| Query results (warehouse checks, W1–W5, EXPLAIN ANALYZE, R1–R3) | `output/reports/04_star_schema.txt`, `output/reports/05_queries.txt` |
| Graph query results (P3-1..P3-3, G1–G3) | `output/reports/06_graph_queries.txt` |
| Quality-check report and quarantined rows | `output/logs/qc_report_*.csv`, `output/quarantine/` |
| MySQL (connect with MySQL Workbench) | `localhost:3306`, user `root`, password from `.env` |
| Neo4j Browser | <http://localhost:7474>, user `neo4j`, password from `.env` |
| **Dashboard** | <http://localhost:8501> (starts automatically after the pipeline finishes) |

Stop with `docker compose down` (add `-v` to delete the database volumes).

By default the pipeline uses the API snapshot committed in `data/snapshot/` (607 episodes pulled on 2026-11-09),
so no API key is needed. To pull fresh data, get a free key at <https://api.podcastindex.org>, put it in `.env`
and set `RUN_INGEST=true`.

## Dashboard

| Page | What it shows | Built on |
| --- | --- | --- |
| Overview | Sessions, listeners, hours, completion; monthly listening by plan; top shows | star schema (W1) |
| Demand vs. supply | Each category's share of listening vs. its share of newly published episodes | bridge weights + live API supply (W2) |
| Plan changes (SCD2) | Completion before and after each plan change; one user's `dim_user` versions | SCD Type 2 point-in-time join (W3) |
| Listening patterns | Weekly trend by language with a 3-week moving average; hour-by-day heatmap; device and episode length | window functions (W4, W5) |
| Recommendations (graph) | Top 10 episodes for any listener; audience overlap between shows and between categories | Neo4j collaborative filtering (G1–G3) |
| Ask the data (AI agent) | Questions in plain English; a Claude agent writes and runs SQL on the warehouse and shows every query it used | Claude API tool use + read-only DuckDB (10 questions per visitor) |

The interface is available in English, Chinese and Spanish (sidebar switch, or open the app with `?lang=zh` / `?lang=es`).

The agent page needs an Anthropic API key: put `ANTHROPIC_API_KEY = "..."` in `dashboard/.streamlit/secrets.toml` locally
(ignored by git) or in the app's Secrets on Streamlit Community Cloud. Without a key the other pages still work.

Run only the dashboard, using the committed data file:

```bash
pip install -r dashboard/requirements.txt
streamlit run dashboard/app.py
```

## CI/CD

- **CI** (GitHub Actions, `.github/workflows/ci.yml`): on every push and pull request it compiles all Python files and runs
  `pytest tests`: every dashboard page must render on the committed DuckDB file in all three languages, and the AI agent's SQL guardrails must
  block writes, multiple statements, settings changes, and file or network access.
- **CD**: Streamlit Community Cloud redeploys the dashboard automatically from `master`.

Run the tests locally: `pip install -r dashboard/requirements.txt pytest && pytest tests`

## Repository layout

```text
pipeline/
  pi_client.py              API client: HMAC auth headers, throttle, retries, error handling
  00_probe_api.py           first-contact probe of the API (fields, categories, cursor overlap)
  01_ingest_api.py          paged ingestion into Bronze (JSON lines + audit metadata)
  02_build_medallion.py     quality checks, quarantine, PII tokenization, Silver and Gold
  03_staging_ddl.sql        Bronze / Silver / Gold schemas in MySQL
  03_load_staging.py        batch loader with type cleaning and row-count reconciliation
  04_star_schema.sql        star schema, bridge table, SCD Type 2 merge, point-in-time fact load
  05_queries.sql            W1–W5 analytics, EXPLAIN ANALYZE + covering index, R1–R3
  06_neo4j_graph.cypher     constraints, UNWIND/MERGE load statements, graph queries
  06_neo4j_load.py          builds nodes and relationships from Silver and loads them in batches
  run_sql.py                runs a .sql file and saves every result set
  run_graph_queries.py      runs the Cypher queries and saves the results
  07_export_duckdb.py       exports warehouse tables + graph results (all users and shows) to DuckDB
dashboard/
  sql_tool.py               the agent's SQL tool and its guardrails
  i18n.py                   interface language (English / 中文 / Español)
  app.py, views/            Streamlit app: five data pages plus the AI agent page, all querying the DuckDB file
tests/                      pytest suite run by CI (page smoke tests, agent SQL guardrails)
.github/workflows/ci.yml    GitHub Actions CI
  data/podpulse.duckdb      the exported data the dashboard reads
data/
  domain/                   the 8 normalized tables of the PodPulse app database (synthetic data)
  snapshot/                 raw Podcast Index responses used as the default Bronze input
docs/
  w2_before.txt, w2_after.txt        execution plans before and after the covering index
```

## Selected results

| Question | Answer |
| --- | --- |
| Which category is most under-supplied by the market? | True Crime: 15.2% of PodPulse listening, but 1.2% of newly published episodes |
| Does a plan change show up in behaviour? (SCD2) | After user 10014 downgraded from Plus to Free, completion fell from 35.7% to 19.2% |
| How much did the covering index help? | Join step 53.3 → 19.6 ms (−63%), whole query 90.2 → 55.8 ms (−38%) |
| What should we recommend to user 10100? (graph) | "Ep. 16: The Money Episode", played by 6 of their 25 most similar listeners |
| Which show is the best cross-promotion partner? | 58.8% of The Curious Chronicles' audience also listens to The Hidden Files |

The listening data is synthetic (776 users, 11,820 sessions), so the numbers illustrate the method, not real
market conclusions.

## Security notes

- No credential is stored in the code or the repository. Passwords, the API key and the PII salt come from `.env`, which is git-ignored.
- Raw names and e-mails exist only in Bronze; Silver and everything downstream hold HMAC tokens and masked values.
- The app database tables are synthetic; no real person's data is included.

## Author

Nicole (Yiqin) Xu, M.S. in Applied Data Science, University of Chicago ·
[LinkedIn](https://www.linkedin.com/in/nicole-yiqin-xu) · [GitHub](https://github.com/nicole-xu-77)
