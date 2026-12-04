#!/usr/bin/env python3
"""
PodPulse - step 7: export the warehouse and the graph results into one small DuckDB file for the dashboard.

Why: the online dashboard should not need a running MySQL server or Neo4j instance. This step copies
  * the star schema from MySQL podpulse_dw (facts, dimensions, bridge; masked PII columns left out),
  * the two Gold tables from MySQL podpulse_gold,
  * graph results computed in Neo4j for every user and show (collaborative-filtering recommendations,
    show audience overlap, category audience overlap)
into dashboard/data/podpulse.duckdb, which the Streamlit app (and the agent) query with plain SQL.

Connection settings: DB_HOST / DB_PORT / DB_USER / DB_PASSWORD and NEO4J_URI / NEO4J_USERNAME / NEO4J_PASSWORD.
Run:  python 07_export_duckdb.py            (--skip-graph exports the MySQL part only)
"""
import argparse
import decimal
import os
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pandas as pd
import pymysql

HERE = Path(__file__).resolve().parent
OUT = Path(os.environ.get("DUCKDB_PATH", HERE.parent / "dashboard" / "data" / "podpulse.duckdb"))

# (DuckDB table name, MySQL query). dim_user leaves out name_masked / email_masked: the dashboard
# never needs personal fields, so they are not exported at all.
MYSQL_TABLES = [
    ("dim_date", "SELECT * FROM podpulse_dw.dim_date"),
    ("dim_device", "SELECT * FROM podpulse_dw.dim_device"),
    ("dim_episode", "SELECT * FROM podpulse_dw.dim_episode"),
    ("dim_category", "SELECT * FROM podpulse_dw.dim_category"),
    ("bridge_episode_category", "SELECT * FROM podpulse_dw.bridge_episode_category"),
    ("dim_user", """SELECT user_key, user_id, plan_name, plan_price_usd, user_country, signup_date,
                           valid_from, valid_to, is_current
                    FROM podpulse_dw.dim_user"""),
    ("fact_listening_session", "SELECT * FROM podpulse_dw.fact_listening_session"),
    ("gold_category_demand_vs_supply", "SELECT * FROM podpulse_gold.category_demand_vs_supply"),
    ("gold_language_engagement_vs_supply", "SELECT * FROM podpulse_gold.language_engagement_vs_supply"),
]

# G1 from 06_neo4j_graph.cypher with the user as a parameter: top 10 episodes for one user.
CYPHER_RECOMMEND = """
MATCH (me:User {user_id: $uid})-[:LISTENED]->(e:Episode)<-[:LISTENED]-(peer:User)
WITH me, peer, count(DISTINCT e) AS shared_episodes
ORDER BY shared_episodes DESC, peer.user_id          // tie-break so the 25 peers are reproducible
LIMIT 25
MATCH (peer)-[:LISTENED]->(rec:Episode)-[:EPISODE_OF]->(s:Show)
WHERE NOT EXISTS { (me)-[:LISTENED]->(rec) }
RETURN rec.episode_id AS episode_id, rec.title AS episode_title, s.title AS show_title,
       count(DISTINCT peer) AS similar_listeners, sum(shared_episodes) AS similarity_score
ORDER BY similar_listeners DESC, similarity_score DESC, episode_id
LIMIT 10
"""

# G2 with the show as a parameter: the 10 shows that share most of its audience.
CYPHER_SHOW_OVERLAP = """
MATCH (s:Show {show_id: $sid})<-[:EPISODE_OF]-(:Episode)<-[:LISTENED]-(u:User)
WITH s, collect(DISTINCT u) AS audience
UNWIND audience AS u
MATCH (u)-[:LISTENED]->(:Episode)-[:EPISODE_OF]->(other:Show)
WHERE other <> s
WITH s, size(audience) AS audience_size, other, count(DISTINCT u) AS shared_listeners
RETURN other.show_id AS other_show_id, other.title AS other_show_title, audience_size, shared_listeners,
       round(100.0 * shared_listeners / audience_size, 1) AS pct_of_audience
ORDER BY shared_listeners DESC, other_show_id
LIMIT 10
"""

# G3 for every pair of top-level categories (not only the best match).
CYPHER_CATEGORY_OVERLAP = """
MATCH (c1:Category {level: 'top'})<-[:SUBCATEGORY_OF*0..1]-(:Category)<-[:IN_CATEGORY]-(:Show)
      <-[:EPISODE_OF]-(:Episode)<-[:LISTENED]-(u:User)
WITH c1, collect(DISTINCT u) AS listeners
UNWIND listeners AS u
MATCH (u)-[:LISTENED]->(:Episode)-[:EPISODE_OF]->(:Show)-[:IN_CATEGORY]->(:Category)
      -[:SUBCATEGORY_OF*0..1]->(c2:Category {level: 'top'})
WHERE c2 <> c1
WITH c1, size(listeners) AS listeners, c2, count(DISTINCT u) AS overlap
RETURN c1.name AS category, listeners, c2.name AS other_category, overlap AS shared_listeners,
       round(100.0 * overlap / listeners, 1) AS pct_overlap
ORDER BY category, shared_listeners DESC
"""


def mysql_frames():
    conn = pymysql.connect(host=os.environ.get("DB_HOST", "localhost"), port=int(os.environ.get("DB_PORT", "3306")),
                           user=os.environ.get("DB_USER", "root"), password=os.environ["DB_PASSWORD"],
                           charset="utf8mb4")
    frames = {}
    with conn.cursor() as cur:
        for name, sql in MYSQL_TABLES:
            cur.execute(sql)
            cols = [d[0] for d in cur.description]
            rows = [[float(v) if isinstance(v, decimal.Decimal) else v for v in r] for r in cur.fetchall()]
            frames[name] = pd.DataFrame(rows, columns=cols)
            print(f"  mysql  {name:36s} {len(rows):>7,} rows")
    conn.close()
    return frames


def graph_frames(user_ids, show_ids):
    from neo4j import GraphDatabase
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    auth = (os.environ.get("NEO4J_USERNAME", "neo4j"), os.environ["NEO4J_PASSWORD"])
    recs, overlaps = [], []
    with GraphDatabase.driver(uri, auth=auth) as driver:
        for uid in user_ids:
            records, _, _ = driver.execute_query(CYPHER_RECOMMEND, uid=int(uid))
            recs += [{"user_id": int(uid), "rank": i, **r.data()} for i, r in enumerate(records, 1)]
        for sid in show_ids:
            records, _, _ = driver.execute_query(CYPHER_SHOW_OVERLAP, sid=int(sid))
            overlaps += [{"show_id": int(sid), "rank": i, **r.data()} for i, r in enumerate(records, 1)]
        records, _, _ = driver.execute_query(CYPHER_CATEGORY_OVERLAP)
        cats = [r.data() for r in records]
    frames = {"graph_recommendations": pd.DataFrame(recs),
              "graph_show_overlap": pd.DataFrame(overlaps),
              "graph_category_overlap": pd.DataFrame(cats)}
    for name, df in frames.items():
        print(f"  neo4j  {name:36s} {len(df):>7,} rows")
    return frames


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-graph", action="store_true", help="export the MySQL tables only")
    args = ap.parse_args()

    frames = mysql_frames()
    if not args.skip_graph:
        users = frames["dim_user"]["user_id"].drop_duplicates().sort_values()
        shows = frames["dim_episode"]["show_id"].drop_duplicates().sort_values()
        frames.update(graph_frames(users, shows))

    frames["export_info"] = pd.DataFrame([{
        "built_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "source": "PodPulse pipeline: MySQL podpulse_dw + podpulse_gold, Neo4j graph",
        "includes_graph": not args.skip_graph,
    }])

    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    for name, df in frames.items():
        con.register("df_view", df)
        con.execute(f"CREATE TABLE {name} AS SELECT * FROM df_view")
        con.unregister("df_view")
    con.close()
    tmp.replace(OUT)                     # swap in the new file only once it is complete
    print(f"DuckDB written: {OUT} ({OUT.stat().st_size / 1e6:.1f} MB, {len(frames)} tables)")


if __name__ == "__main__":
    main()
