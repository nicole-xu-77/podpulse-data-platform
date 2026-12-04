"""
PodPulse - live API ingestion into the Bronze layer.

Source: Podcast Index REST API (https://podcastindex.org), read-only key.

What it pulls
  1. /categories/list           - the 112 Podcast Index categories (1 call)
  2. /recent/episodes           - the newest episodes published across the whole index,
                                  paged with the `before` cursor until TARGET_EPISODES unique episodes
  3. /podcasts/byfeedid         - one call per distinct show (feed) of those episodes, because episode
                                  records carry no categories; the feed record does

Bronze rule: every API response is stored exactly as received (no field dropped or changed), one JSON
object per line, wrapped with audit metadata: ingested_at (UTC), source_name, request_params.

Re-running is safe: shows already in bronze/api_feeds.jsonl are not fetched again.

Run:  python 01_ingest_api.py
"""
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pi_client

TARGET_EPISODES = 800     # comfortably above the 500 minimum, leaves room for rows rejected by QC
PAGE_SIZE = 100           # episodes per page
MAX_PAGES = 30            # hard stop so a bad cursor can never loop forever
pi_client.MIN_INTERVAL = 0.5

ROOT = Path(os.environ.get("PODPULSE_WORKDIR", Path(__file__).resolve().parent.parent / "output"))           # working directory (Docker: /app/output)
BRONZE = ROOT / "bronze"
LOGS = ROOT / "logs"
BRONZE.mkdir(parents=True, exist_ok=True)
LOGS.mkdir(parents=True, exist_ok=True)

run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler(LOGS / f"ingest_{run_id}.log", encoding="utf-8"), logging.StreamHandler()],
)
log = logging.getLogger("ingest")


def land(filename, source_name, params, payload):
    """Append one raw API response to a Bronze JSON-lines file with audit metadata."""
    record = {
        "ingested_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_name": source_name,
        "request_params": params,
        "payload": payload,                       # untouched API body
    }
    with open(BRONZE / filename, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


# 1. categories -----------------------------------------------------------------
body = pi_client.get("/categories/list")
land("api_categories.jsonl", "podcastindex:/categories/list", {}, body)
log.info("categories: %d landed", len(body.get("feeds") or []))

# 2. recent episodes, paged with the `before` cursor -------------------------------
# The API orders episodes by publish time but `before` filters on episode id, so consecutive
# pages can repeat an episode. We de-duplicate by id and always move the cursor to the
# smallest id seen so far.
seen_ids, feed_ids = set(), set()
before, page = None, 0
while len(seen_ids) < TARGET_EPISODES and page < MAX_PAGES:
    page += 1
    params = {"max": PAGE_SIZE}
    if before is not None:
        params["before"] = before
    body = pi_client.get("/recent/episodes", params)
    land("api_recent_episodes.jsonl", "podcastindex:/recent/episodes", params, body)

    items = body.get("items") or []
    if not items:                                         # empty payload: nothing older to read
        log.warning("page %d: empty payload, stopping", page)
        break
    ids = [it.get("id") for it in items if isinstance(it.get("id"), int)]
    new = [i for i in ids if i not in seen_ids]
    seen_ids.update(ids)
    feed_ids.update(it["feedId"] for it in items if isinstance(it.get("feedId"), int))
    log.info("page %d: %d items, %d new, %d repeated from earlier pages, total unique %d",
             page, len(items), len(new), len(items) - len(new), len(seen_ids))
    if not ids:
        log.warning("page %d: no usable ids, stopping", page)
        break
    next_before = min(ids)
    if before is not None and next_before >= before:      # cursor did not move: avoid an endless loop
        log.warning("page %d: cursor did not advance, stopping", page)
        break
    before = next_before

log.info("episodes: %d unique from %d pages, %d distinct shows", len(seen_ids), page, len(feed_ids))

# 3. show (feed) details, one call per show ----------------------------------------
done = set()
feeds_file = BRONZE / "api_feeds.jsonl"
if feeds_file.exists():
    with open(feeds_file, encoding="utf-8") as f:
        for line in f:
            done.add(json.loads(line)["request_params"]["id"])
todo = sorted(feed_ids - done)
log.info("shows: %d to fetch (%d already in Bronze); about %d seconds", len(todo), len(done), int(len(todo) * pi_client.MIN_INTERVAL))

failed = 0
for n, fid in enumerate(todo, 1):
    try:
        body = pi_client.get("/podcasts/byfeedid", {"id": fid})
    except pi_client.PodcastIndexError as exc:            # one bad show must not stop the run
        failed += 1
        log.warning("show %s skipped: %s", fid, exc)
        continue
    land("api_feeds.jsonl", "podcastindex:/podcasts/byfeedid", {"id": fid}, body)
    if n % 50 == 0:
        log.info("shows: %d / %d", n, len(todo))

log.info("shows: done, %d failed", failed)
log.info("API call summary: %s", pi_client.stats)
