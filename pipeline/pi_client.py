"""
PodPulse - minimal Podcast Index API client.

Credentials are read from environment variables and are never stored in this file:
    PODCASTINDEX_API_KEY
    PODCASTINDEX_API_SECRET

What this module handles:
    * authentication   - Podcast Index signs every request: Authorization = sha1(key + secret + unix_time)
    * rate limiting    - at least MIN_INTERVAL seconds between calls, plus Retry-After on HTTP 429
    * retries          - exponential backoff (1, 2, 4, 8 ... s) on timeouts, network errors, 429 and 5xx
    * error handling   - 4xx errors (e.g. bad key) stop immediately with a clear message;
                         non-JSON or status != "true" payloads are treated as errors
"""
import hashlib
import logging
import os
import time

import requests

BASE_URL = "https://api.podcastindex.org/api/1.0"
USER_AGENT = "PodPulse/1.0 (portfolio data engineering project)"
MIN_INTERVAL = 1.0      # seconds between two calls (polite client)
TIMEOUT = 15            # seconds before a request is abandoned
MAX_RETRIES = 5

log = logging.getLogger("pi_client")

# simple counters so the ingestion log can report what happened
stats = {"calls": 0, "retries": 0, "failed": 0}
_last_call = 0.0


class PodcastIndexError(Exception):
    """Raised when a request cannot be completed."""


def _auth_headers():
    key = os.environ.get("PODCASTINDEX_API_KEY")
    secret = os.environ.get("PODCASTINDEX_API_SECRET")
    if not key or not secret:
        raise PodcastIndexError(
            "Missing credentials: set PODCASTINDEX_API_KEY and PODCASTINDEX_API_SECRET in this terminal first."
        )
    ts = str(int(time.time()))                     # whole seconds, no decimal point
    signature = hashlib.sha1((key + secret + ts).encode("utf-8")).hexdigest()
    return {
        "User-Agent": USER_AGENT,
        "X-Auth-Key": key,
        "X-Auth-Date": ts,
        "Authorization": signature,
    }


def _throttle():
    """Wait so that two calls are never closer than MIN_INTERVAL seconds."""
    global _last_call
    wait = MIN_INTERVAL - (time.time() - _last_call)
    if wait > 0:
        time.sleep(wait)
    _last_call = time.time()


def get(path, params=None):
    """GET BASE_URL + path and return the JSON body as a dict.

    Retries up to MAX_RETRIES times on transient problems; raises PodcastIndexError otherwise.
    """
    url = BASE_URL + path
    for attempt in range(MAX_RETRIES + 1):
        _throttle()
        stats["calls"] += 1
        backoff = 2 ** attempt                     # 1, 2, 4, 8, 16 seconds
        try:
            resp = requests.get(url, params=params, headers=_auth_headers(), timeout=TIMEOUT)
        except (requests.Timeout, requests.ConnectionError) as exc:
            log.warning("network problem on %s (%s); retry in %ss", path, type(exc).__name__, backoff)
            stats["retries"] += 1
            time.sleep(backoff)
            continue

        if resp.status_code == 429:                # rate limited by the server
            retry_after = resp.headers.get("Retry-After")
            wait = int(retry_after) if retry_after and retry_after.isdigit() else backoff
            log.warning("HTTP 429 on %s; waiting %ss", path, wait)
            stats["retries"] += 1
            time.sleep(wait)
            continue
        if resp.status_code >= 500:                # server-side problem, worth retrying
            log.warning("HTTP %s on %s; retry in %ss", resp.status_code, path, backoff)
            stats["retries"] += 1
            time.sleep(backoff)
            continue
        if resp.status_code >= 400:                # our fault (bad key, bad parameter): do not retry
            stats["failed"] += 1
            raise PodcastIndexError(f"HTTP {resp.status_code} on {path}: {resp.text[:200]}")

        try:
            body = resp.json()
        except ValueError:
            log.warning("non-JSON response on %s; retry in %ss", path, backoff)
            stats["retries"] += 1
            time.sleep(backoff)
            continue
        if str(body.get("status", "")).lower() != "true":
            stats["failed"] += 1
            raise PodcastIndexError(f"API returned status={body.get('status')!r}: {body.get('description')}")
        return body

    stats["failed"] += 1
    raise PodcastIndexError(f"gave up on {path} after {MAX_RETRIES} retries")
