#!/usr/bin/env python3
"""
Run a .sql file against MySQL statement by statement and save every result set to a text report.

Used by run_pipeline.sh for 04_star_schema.sql (star schema + SCD2) and 05_queries.sql
(W1-W5, EXPLAIN ANALYZE optimisation, R1-R3), so the whole warehouse can be rebuilt without
MySQL Workbench.

Usage:  python run_sql.py 04_star_schema.sql --report output/reports/04_star_schema.txt
Connection: DB_HOST, DB_PORT (3306), DB_USER (root), DB_PASSWORD from the environment.
"""
import argparse
import os
import re
from pathlib import Path

import pymysql


def split_statements(sql_text):
    """Drop '--' comments and split on ';' (the project SQL has no ';' or '--' inside strings)."""
    no_comments = "\n".join(re.sub(r"--.*$", "", line) for line in sql_text.splitlines())
    return [s.strip() for s in no_comments.split(";") if s.strip()]


def format_rows(cols, rows, limit=60):
    """Plain-text table: one header line, one line per row (first `limit` rows)."""
    text = [list(map(str, cols))] + [["NULL" if v is None else str(v) for v in r] for r in rows[:limit]]
    widths = [min(max(len(row[i]) for row in text), 60) for i in range(len(cols))]
    lines = ["  ".join(cell[:60].ljust(w) for cell, w in zip(row, widths)).rstrip() for row in text]
    lines.insert(1, "  ".join("-" * w for w in widths))
    if len(rows) > limit:
        lines.append(f"... {len(rows) - limit} more rows")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sql_file")
    ap.add_argument("--report", required=True, help="text file for the result sets")
    args = ap.parse_args()

    conn = pymysql.connect(host=os.environ.get("DB_HOST", "localhost"),
                           port=int(os.environ.get("DB_PORT", "3306")),
                           user=os.environ.get("DB_USER", "root"),
                           password=os.environ["DB_PASSWORD"],
                           charset="utf8mb4", autocommit=True)
    cur = conn.cursor()
    report = Path(args.report)
    report.parent.mkdir(parents=True, exist_ok=True)
    statements = split_statements(Path(args.sql_file).read_text(encoding="utf-8"))

    with open(report, "w", encoding="utf-8") as out:
        for n, stmt in enumerate(statements, 1):
            cur.execute(stmt)
            if cur.description:                               # the statement returned rows
                cols = [d[0] for d in cur.description]
                rows = cur.fetchall()
                first_line = " ".join(stmt.split())[:110]
                out.write(f"\n=== statement {n}: {first_line} ...\n")
                if cols == ["EXPLAIN"]:                       # EXPLAIN ANALYZE returns one text cell
                    out.write(rows[0][0] + "\n")
                else:
                    out.write(format_rows(cols, rows) + "\n")
    conn.close()
    print(f"{args.sql_file}: {len(statements)} statements executed, results in {report}")


if __name__ == "__main__":
    main()
