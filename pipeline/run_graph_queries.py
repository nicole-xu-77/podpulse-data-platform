#!/usr/bin/env python3
"""
Run every '// @query <id>' section of 06_neo4j_graph.cypher (C0, P3-1..P3-3, G1..G3) against Neo4j
and save the results to a text report, so the graph queries can be reproduced without the Aura console.

Connection: NEO4J_URI (bolt://neo4j:7687 in Docker), NEO4J_USERNAME (neo4j), NEO4J_PASSWORD.
"""
import argparse
import os
import re
from pathlib import Path

from neo4j import GraphDatabase
from neo4j.graph import Path as GraphPath

HERE = Path(__file__).resolve().parent


def query_sections(text):
    """Return [(id, statement)] for every '// @query <id>' section (comment lines dropped)."""
    out, name, buf = [], None, []
    for line in text.splitlines() + ["// @load end"]:
        m = re.match(r"//\s*@(load|query)\s+(\S+)", line)
        if m:
            if name and "".join(buf).strip():
                out.append((name, "\n".join(buf).strip().rstrip(";")))
            name, buf = (m.group(2) if m.group(1) == "query" else None), []
        elif name and not line.strip().startswith("//"):
            buf.append(line)
    return out


def show(value):
    """Readable text for one cell; a path is printed as its chain of node labels and ids."""
    if isinstance(value, GraphPath):
        parts = []
        for node in value.nodes:
            label = next(iter(node.labels), "?")
            key = node.get("user_id") or node.get("episode_id") or node.get("show_id") or node.get("name")
            parts.append(f"({label} {key})")
        return " - ".join(parts)
    return str(value)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", required=True)
    args = ap.parse_args()
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    auth = (os.environ.get("NEO4J_USERNAME", "neo4j"), os.environ["NEO4J_PASSWORD"])
    sections = query_sections((HERE / "06_neo4j_graph.cypher").read_text(encoding="utf-8"))

    report = Path(args.report)
    report.parent.mkdir(parents=True, exist_ok=True)
    with GraphDatabase.driver(uri, auth=auth) as driver, open(report, "w", encoding="utf-8") as out:
        for qid, stmt in sections:
            records, _, keys = driver.execute_query(stmt)
            out.write(f"\n=== {qid} ({len(records)} rows)\n")
            out.write(" | ".join(keys) + "\n")
            for rec in records[:40]:
                out.write(" | ".join(show(rec[k]) for k in keys) + "\n")
    print(f"{len(sections)} graph queries executed, results in {report}")


if __name__ == "__main__":
    main()
