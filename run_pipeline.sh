#!/usr/bin/env bash
# PodPulse end-to-end run: Bronze -> Silver -> Gold -> MySQL staging -> star schema + SCD2
# -> analytical queries -> Neo4j graph -> graph queries. Every result lands in ./output.
set -euo pipefail
cd "$(dirname "$0")/pipeline"

WORK="${PODPULSE_WORKDIR:-../output}"
mkdir -p "$WORK/bronze" "$WORK/reports"

echo "== 1/7 Bronze: Podcast Index data"
if [ "${RUN_INGEST:-false}" = "true" ]; then
    echo "   RUN_INGEST=true: pulling live data from the Podcast Index API"
    python 01_ingest_api.py
else
    echo "   using the committed snapshot in data/snapshot (set RUN_INGEST=true to pull live data)"
    cp ../data/snapshot/api_*.jsonl "$WORK/bronze/"
fi

echo "== 2/7 Quality checks, PII masking, Silver and Gold"
python 02_build_medallion.py > "$WORK/reports/02_medallion.txt"
tail -n 25 "$WORK/reports/02_medallion.txt"

echo "== 3/7 Load Bronze / Silver / Gold into MySQL"
python 03_load_staging.py

echo "== 4/7 Star schema, SCD Type 2 merge and checks"
python run_sql.py 04_star_schema.sql --report "$WORK/reports/04_star_schema.txt"

echo "== 5/7 Analytical queries W1-W5, EXPLAIN ANALYZE optimisation, R1-R3"
python run_sql.py 05_queries.sql --report "$WORK/reports/05_queries.txt"

echo "== 6/7 Neo4j graph: load, then run the Cypher queries"
python 06_neo4j_load.py
python run_graph_queries.py --report "$WORK/reports/06_graph_queries.txt"

echo "== 7/7 Export warehouse + graph results to DuckDB for the dashboard"
python 07_export_duckdb.py

echo
echo "Done. Reports are in output/reports/; dashboard data in dashboard/data/podpulse.duckdb"
echo "MySQL on localhost:3306, Neo4j Browser on http://localhost:7474, dashboard on http://localhost:8501"
