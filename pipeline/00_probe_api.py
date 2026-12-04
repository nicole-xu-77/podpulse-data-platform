"""
PodPulse - step 0: first contact with the Podcast Index API.

Checks four things before we write the real ingestion script:
  1. the key and secret work (authentication)
  2. which Podcast Index categories match the 40 PodPulse categories
  3. which fields an episode record contains
  4. whether /recent/episodes can be filtered by category and paged with `before`

Run:  python 00_probe_api.py
"""
import csv
import os
import logging
from pathlib import Path

import pi_client

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

# 1 + 2: categories ---------------------------------------------------------
cats = pi_client.get("/categories/list")["feeds"]
pi_names = {c["name"].lower(): c["id"] for c in cats}
print(f"\n[1] Authentication OK. Podcast Index has {len(cats)} categories.")

podpulse_csv = Path(os.environ.get("DOMAIN_DIR", Path(__file__).resolve().parent.parent / "data" / "domain")) / "categories.csv"
with open(podpulse_csv, newline="", encoding="utf-8") as f:
    ours = [row["category_name"] for row in csv.DictReader(f)]
matched = [c for c in ours if c.lower() in pi_names]
unmatched = [c for c in ours if c.lower() not in pi_names]
print(f"[2] PodPulse categories matched exactly: {len(matched)} of {len(ours)}")
print("    not matched:", unmatched)

# 3: one recent episode -----------------------------------------------------
page1 = pi_client.get("/recent/episodes", {"max": 3})
ep = page1["items"][0]
print("\n[3] Fields in an episode record:")
print("   ", sorted(ep.keys()))
print("    example:", {k: ep.get(k) for k in ["id", "title", "datePublished", "duration", "feedId", "feedTitle", "feedLanguage", "categories"]})

# 4: category filter and `before` cursor -------------------------------------
tech = pi_client.get("/recent/episodes", {"max": 3, "cat": "Technology"})
print("\n[4a] cat=Technology returned", tech.get("count"), "items")
for it in tech["items"]:
    print("     ", it["id"], "|", it.get("feedTitle"), "| categories:", it.get("categories"))

oldest_id = page1["items"][-1]["id"]
page2 = pi_client.get("/recent/episodes", {"max": 3, "before": oldest_id})
ids1 = [it["id"] for it in page1["items"]]
ids2 = [it["id"] for it in page2["items"]]
print(f"\n[4b] page 1 ids: {ids1}")
print(f"     page 2 ids (before={oldest_id}): {ids2}")
print("     overlap between pages:", set(ids1) & set(ids2) or "none")

print("\nAPI calls:", pi_client.stats)
