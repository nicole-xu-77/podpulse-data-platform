#!/usr/bin/env python3
"""
PodPulse - load the Medallion layers into the warehouse (Amazon RDS for MySQL).

  1. runs 03_staging_ddl.sql (creates podpulse_bronze / podpulse_silver / podpulse_gold and their tables)
  2. Bronze: every raw API response (bronze/api_*.jsonl) as one JSON row, plus the 8 domain tables
  3. Silver: cleaned + PII-masked tables, and the quarantine table
  4. Gold:   the two analytics tables
  5. prints the row count of every table

Connection settings come from the environment; the password is
asked for at run time and never printed or stored:
    DB_HOST  RDS endpoint      DB_USER  default admin      DB_PORT  default 3306
Optional: --ssl-ca global-bundle.pem  for an encrypted connection.

Run:  python 03_load_staging.py
"""
import argparse
import getpass
import json
import os
import re
from datetime import datetime
from pathlib import Path

import pandas as pd
import pymysql

HERE = Path(__file__).resolve().parent
DDL_FILE = HERE / "03_staging_ddl.sql"
WORK = Path(os.environ.get("PODPULSE_WORKDIR", Path(__file__).resolve().parent.parent / "output"))
BATCH = 1000

# (target table, csv file) - column names in the CSV match the table columns
CSV_TABLES = [
    ("podpulse_bronze.domain_subscription_plans", "bronze/domain_subscription_plans.csv"),
    ("podpulse_bronze.domain_publishers", "bronze/domain_publishers.csv"),
    ("podpulse_bronze.domain_categories", "bronze/domain_categories.csv"),
    ("podpulse_bronze.domain_shows", "bronze/domain_shows.csv"),
    ("podpulse_bronze.domain_show_categories", "bronze/domain_show_categories.csv"),
    ("podpulse_bronze.domain_episodes", "bronze/domain_episodes.csv"),
    ("podpulse_bronze.domain_users", "bronze/domain_users.csv"),
    ("podpulse_bronze.domain_listening_sessions", "bronze/domain_listening_sessions.csv"),
    ("podpulse_silver.api_episodes", "silver/api_episodes.csv"),
    ("podpulse_silver.api_shows", "silver/api_shows.csv"),
    ("podpulse_silver.api_show_categories", "silver/api_show_categories.csv"),
    ("podpulse_silver.category_mapping", "silver/category_mapping.csv"),
    ("podpulse_silver.quarantine_api_episodes", "quarantine/api_episodes_rejected.csv"),
    ("podpulse_silver.subscription_plans", "silver/subscription_plans.csv"),
    ("podpulse_silver.publishers", "silver/publishers.csv"),
    ("podpulse_silver.categories", "silver/categories.csv"),
    ("podpulse_silver.shows", "silver/shows.csv"),
    ("podpulse_silver.show_categories", "silver/show_categories.csv"),
    ("podpulse_silver.episodes", "silver/episodes.csv"),
    ("podpulse_silver.users", "silver/users.csv"),
    ("podpulse_silver.listening_sessions", "silver/listening_sessions.csv"),
    ("podpulse_gold.category_demand_vs_supply", "gold/gold_category_demand_vs_supply.csv"),
    ("podpulse_gold.language_engagement_vs_supply", "gold/gold_language_engagement_vs_supply.csv"),
]

ISO_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


def split_statements(sql_text):
    """Drop '--' comments and split on ';' (the DDL has no ';' inside strings)."""
    no_comments = "\n".join(re.sub(r"--.*$", "", line) for line in sql_text.splitlines())
    return [s.strip() for s in no_comments.split(";") if s.strip()]


def clean(value):
    """NaN -> NULL, numpy -> python, ISO-8601 '2026-11-09T22:38:26+00:00' -> MySQL DATETIME text."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if hasattr(value, "item"):
        value = value.item()
        if isinstance(value, float) and pd.isna(value):
            return None
    if isinstance(value, str) and ISO_TS.match(value):
        return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M:%S")
    return value


def table_columns(cur, table):
    schema, name = table.split(".")
    cur.execute("""SELECT column_name FROM information_schema.columns
                   WHERE table_schema = %s AND table_name = %s AND extra NOT LIKE '%%auto_increment%%'
                   ORDER BY ordinal_position""", (schema, name))
    return [r[0] for r in cur.fetchall()]


def insert_rows(cur, table, cols, rows):
    sql = f"INSERT INTO {table} ({', '.join('`'+c+'`' for c in cols)}) VALUES ({', '.join(['%s'] * len(cols))})"
    for i in range(0, len(rows), BATCH):
        cur.executemany(sql, rows[i:i + BATCH])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ssl-ca", default=None, help="path to the RDS CA bundle (optional)")
    args = ap.parse_args()

    host = os.environ.get("DB_HOST") or input("DB host (RDS endpoint): ").strip()
    user = os.environ.get("DB_USER", "admin")
    port = int(os.environ.get("DB_PORT", "3306"))
    password = os.environ.get("DB_PASSWORD") or getpass.getpass(f"Password for {user}: ")
    ssl = {"ca": args.ssl_ca} if args.ssl_ca else None
    conn = pymysql.connect(host=host, user=user, password=password, port=port, ssl=ssl,
                           charset="utf8mb4", autocommit=False, connect_timeout=15)
    print("connected" + (" (TLS)" if ssl else ""))
    cur = conn.cursor()

    for stmt in split_statements(DDL_FILE.read_text(encoding="utf-8")):
        cur.execute(stmt)
    conn.commit()
    print("schemas and tables created: podpulse_bronze, podpulse_silver, podpulse_gold")

    # Bronze: raw API responses, one row per call, payload kept as JSON
    rows = []
    for jf in sorted((WORK / "bronze").glob("api_*.jsonl")):
        with open(jf, encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                rows.append((rec["source_name"], clean(rec["ingested_at"]),
                             json.dumps(rec["request_params"]), json.dumps(rec["payload"], ensure_ascii=False)))
    insert_rows(cur, "podpulse_bronze.api_responses",
                ["source_name", "ingested_at", "request_params", "payload"], rows)
    conn.commit()

    for table, csv in CSV_TABLES:
        df = pd.read_csv(WORK / csv, keep_default_na=False, na_values=[""])
        cols = table_columns(cur, table)
        missing = [c for c in cols if c not in df.columns]
        if missing:
            raise SystemExit(f"{csv} is missing columns {missing} needed by {table}")
        data = [tuple(clean(v) for v in row) for row in df[cols].itertuples(index=False, name=None)]
        insert_rows(cur, table, cols, data)
        conn.commit()

    print(f"\n{'table':52s} rows")
    total = 0
    for table in ["podpulse_bronze.api_responses"] + [t for t, _ in CSV_TABLES]:
        cur.execute(f"SELECT COUNT(*) FROM {table}")
        n = cur.fetchone()[0]
        total += n
        print(f"{table:52s} {n:>6,}")
    print(f"{'TOTAL':52s} {total:>6,}")
    conn.close()


if __name__ == "__main__":
    main()
