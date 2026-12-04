#!/usr/bin/env python3
"""
PodPulse - load the PodPulse graph into Neo4j.

Reads the Silver CSVs (PII already masked), shapes them into nodes and relationships, and runs the
`// @load` sections of 06_neo4j_graph.cypher with UNWIND batches. Finally prints node and
relationship counts.

Credentials are never stored in this file. Either
    python 06_neo4j_load.py --env-file ~/Downloads/Neo4j-xxxxxxxx-Created-....txt
(the credentials file Aura lets you download when the instance is created), or set
    NEO4J_URI (neo4j+s://xxxxxxxx.databases.neo4j.io) and NEO4J_USERNAME; the password is asked for.

Requires:  pip install neo4j
"""
import argparse
import getpass
import os
import re
from pathlib import Path

import pandas as pd
from neo4j import GraphDatabase

HERE = Path(__file__).resolve().parent
WORK = Path(os.environ.get("PODPULSE_WORKDIR", Path(__file__).resolve().parent.parent / "output"))
SILVER = WORK / "silver"
GOLD = WORK / "gold"
CYPHER_FILE = HERE / "06_neo4j_graph.cypher"
BATCH = 1000

# Same CDC batch of plan changes as in 04_star_schema.sql. The warehouse keeps the history (SCD2);
# the graph keeps only each user's CURRENT plan.
PLAN_CHANGES = {10100: "Plus", 10540: "Plus", 10391: "Premium", 10528: "Premium",
                10701: "Premium", 10220: "Plus", 10643: "Plus", 10014: "Free"}


def read_env_file(path):
    values = {}
    for line in Path(path).expanduser().read_text().splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()
    return values


def load_sections(text):
    """Return {name: [statement, ...]} for every '// @load <name>' section."""
    sections, name, buf = {}, None, []
    for line in text.splitlines():
        m = re.match(r"//\s*@(load|query)\s+(\S+)", line)
        if m:
            if name:
                sections[name] = buf
            name, buf = (m.group(2) if m.group(1) == "load" else None), []
            continue
        if name and not line.strip().startswith("//"):
            buf.append(line)
    if name:
        sections[name] = buf
    return {k: [s.strip() for s in "\n".join(v).split(";") if s.strip()] for k, v in sections.items()}


def records(df):
    return [{k: (None if pd.isna(v) else (v.item() if hasattr(v, "item") else v)) for k, v in row.items()}
            for row in df.to_dict("records")]


def build_rows():
    rd = lambda name: pd.read_csv(SILVER / f"{name}.csv", keep_default_na=False, na_values=[""])
    pubs, cats, shows, sc = rd("publishers"), rd("categories"), rd("shows"), rd("show_categories")
    eps, users, plans, sess = rd("episodes"), rd("users"), rd("subscription_plans"), rd("listening_sessions")
    gold = pd.read_csv(GOLD / "gold_category_demand_vs_supply.csv")

    cats["level"] = cats["parent_category_id"].isna().map({True: "top", False: "sub"})
    cats = cats.merge(gold[["top_category", "api_supply_share"]], how="left",
                      left_on="category_name", right_on="top_category")
    cats["live_supply_share"] = cats["api_supply_share"].where(cats["level"] == "top")
    hierarchy = (cats[cats["level"] == "sub"]
                 .merge(cats[["category_id", "category_name"]], left_on="parent_category_id",
                        right_on="category_id", suffixes=("", "_parent"))
                 .rename(columns={"category_name": "child", "category_name_parent": "parent"}))

    users = users.merge(plans, on="plan_id")
    users["plan_name"] = [PLAN_CHANGES.get(uid, p) for uid, p in zip(users["user_id"], users["plan_name"])]

    sess["ts"] = pd.to_datetime(sess["session_start_ts"])
    listened = (sess.groupby(["user_id", "episode_id"])
                .agg(plays=("session_id", "count"), total_seconds=("listened_seconds", "sum"),
                     completed=("completed", lambda s: bool((s == "Y").any())),
                     first_listened=("ts", "min"), last_listened=("ts", "max"))
                .reset_index())
    for c in ("first_listened", "last_listened"):
        listened[c] = listened[c].dt.strftime("%Y-%m-%dT%H:%M:%S")

    return {
        "publishers": records(pubs[["publisher_name", "publisher_country"]]),
        "categories": records(cats[["category_name", "level", "live_supply_share"]]),
        "category_hierarchy": records(hierarchy[["child", "parent"]]),
        "shows": records(shows.merge(pubs, on="publisher_id")[["show_id", "show_title", "show_language", "publisher_name"]]),
        "show_categories": records(sc.merge(cats[["category_id", "category_name"]], on="category_id")[["show_id", "category_name"]]),
        "episodes": records(eps[["episode_id", "show_id", "episode_title", "episode_duration_sec"]]),
        "users": records(users[["user_id", "plan_name", "user_country", "email_masked"]]),
        "listened": records(listened),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env-file", help="Aura credentials .txt file")
    args = ap.parse_args()
    env = read_env_file(args.env_file) if args.env_file else {}
    uri = env.get("NEO4J_URI") or os.environ.get("NEO4J_URI") or input("NEO4J_URI: ").strip()
    user = env.get("NEO4J_USERNAME") or os.environ.get("NEO4J_USERNAME", "neo4j")
    password = env.get("NEO4J_PASSWORD") or os.environ.get("NEO4J_PASSWORD") or getpass.getpass("Neo4j password: ")
    database = env.get("NEO4J_DATABASE") or os.environ.get("NEO4J_DATABASE", "neo4j")

    sections = load_sections(CYPHER_FILE.read_text(encoding="utf-8"))
    rows = build_rows()

    with GraphDatabase.driver(uri, auth=(user, password)) as driver:
        driver.verify_connectivity()
        print("connected")
        for stmt in sections["constraints"]:
            driver.execute_query(stmt, database_=database)
        for name in ["publishers", "categories", "category_hierarchy", "shows", "show_categories",
                     "episodes", "users", "listened"]:
            data = rows[name]
            for i in range(0, len(data), BATCH):
                for stmt in sections[name]:
                    driver.execute_query(stmt, rows=data[i:i + BATCH], database_=database)
            print(f"loaded {name:20s} {len(data):>6,} input rows")

        nodes, _, _ = driver.execute_query(
            "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS n ORDER BY label", database_=database)
        rels, _, _ = driver.execute_query(
            "MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS n ORDER BY t", database_=database)
    print("\nnodes:")
    for r in nodes:
        print(f"  {r['label']:12s} {r['n']:>6,}")
    print("relationships:")
    for r in rels:
        print(f"  {r['t']:16s} {r['n']:>6,}")
    print(f"total: {sum(r['n'] for r in nodes):,} nodes, {sum(r['n'] for r in rels):,} relationships")


if __name__ == "__main__":
    main()
