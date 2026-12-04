"""
PodPulse - data-quality checks + Medallion pipeline (Bronze -> Silver -> Gold).

Inputs
  bronze/api_*.jsonl                       raw Podcast Index responses written by 01_ingest_api.py
  data/domain/*.csv                        the 8 PodPulse domain tables (app database export, synthetic)

Outputs (CSV, later loaded into the warehouse)
  bronze/domain_*.csv      domain records landed unchanged + audit columns (ingested_at, source_name)
  silver/*.csv             cleaned, typed, de-duplicated, PII-masked tables
  quarantine/*.csv         rows that failed a critical quality check, with the reason
  gold/*.csv               analytics tables combining PodPulse listening with live API data
  logs/qc_report_<run>.csv row-level pass/fail counts of every quality check

PII protection (before anything is written to Silver)
  * user_email  -> email_token  = HMAC-SHA256(PII_SALT, lower(email))   (tokenization; still joinable)
                   email_masked = first letter + *** + @domain            (partial redaction)
  * user_name   -> name_token   = HMAC-SHA256(PII_SALT, name);  name_masked = first letter + ***
  * API show author / owner names -> tokens (they are public bylines, but often personal names)
  The salt is read from the environment variable PII_SALT and is never stored in a file.

Run:  python 02_build_medallion.py
"""
import hashlib
import hmac
import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(os.environ.get("PODPULSE_WORKDIR", Path(__file__).resolve().parent.parent / "output"))           # working directory (Docker: /app/output)
DOMAIN = Path(os.environ.get("DOMAIN_DIR", Path(__file__).resolve().parent.parent / "data" / "domain"))   # the 8 domain tables
BRONZE, SILVER, GOLD, QUAR, LOGS = (ROOT / d for d in ["bronze", "silver", "gold", "quarantine", "logs"])
for d in (SILVER, GOLD, QUAR, LOGS):
    d.mkdir(parents=True, exist_ok=True)

NEW_RELEASE_DAYS = 7          # an episode counts as a "new release" if crawled within 7 days of publishing
EARLIEST_VALID = pd.Timestamp("2005-01-01", tz="UTC")   # podcasts did not exist in feeds before this

run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
run_ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                    handlers=[logging.FileHandler(LOGS / f"medallion_{run_id}.log", encoding="utf-8"),
                              logging.StreamHandler()])
log = logging.getLogger("medallion")

SALT = os.environ.get("PII_SALT")
if not SALT:
    sys.exit("Set PII_SALT first (any long random string), e.g.  read -s 'PII_SALT?Salt: '; export PII_SALT")


def token(value):
    """Keyed SHA-256 (HMAC) of a value; None stays None."""
    if pd.isna(value) or value == "":
        return None
    return hmac.new(SALT.encode(), str(value).strip().lower().encode(), hashlib.sha256).hexdigest()


def mask_email(email):
    if pd.isna(email) or "@" not in str(email):
        return None
    local, domain = str(email).lower().split("@", 1)
    return f"{local[0]}***@{domain}"


def mask_name(name):
    return None if pd.isna(name) or not str(name).strip() else str(name).strip()[0].upper() + "***"


# ---------------------------------------------------------------------------------------------
# BRONZE: read raw API responses, flatten them, keep audit metadata
# ---------------------------------------------------------------------------------------------
def read_jsonl(name):
    with open(BRONZE / name, encoding="utf-8") as f:
        return [json.loads(line) for line in f]

ep_rows = []
for env in read_jsonl("api_recent_episodes.jsonl"):
    for it in env["payload"].get("items") or []:
        ep_rows.append({**it, "ingested_at": env["ingested_at"], "source_name": env["source_name"]})
bronze_eps = pd.DataFrame(ep_rows)

feed_rows = []
for env in read_jsonl("api_feeds.jsonl"):
    feed = env["payload"].get("feed")
    if isinstance(feed, dict) and feed:
        feed_rows.append({**feed, "ingested_at": env["ingested_at"], "source_name": env["source_name"]})
bronze_feeds = pd.DataFrame(feed_rows)

pi_categories = read_jsonl("api_categories.jsonl")[-1]["payload"]["feeds"]
log.info("bronze: %d episode rows, %d show rows, %d categories", len(bronze_eps), len(bronze_feeds), len(pi_categories))

# Land the domain records in Bronze unchanged, plus audit columns
domain = {}
for csv in sorted(DOMAIN.glob("*.csv")):
    df = pd.read_csv(csv)
    domain[csv.stem] = df
    landed = df.copy()
    landed["ingested_at"] = run_ts
    landed["source_name"] = f"podpulse_app_db:{csv.stem}"
    landed.to_csv(BRONZE / f"domain_{csv.stem}.csv", index=False)
log.info("bronze: landed %d domain tables (%d rows)", len(domain), sum(len(d) for d in domain.values()))

# ---------------------------------------------------------------------------------------------
# QUALITY CHECKS (run before any transformation); every check logs row-level pass/fail counts
# ---------------------------------------------------------------------------------------------
qc = []

def record(dataset, check, severity, passed_mask, action):
    n_fail = int((~passed_mask).sum())
    qc.append({"run_id": run_id, "dataset": dataset, "check": check, "severity": severity,
               "rows_checked": int(len(passed_mask)), "passed": int(passed_mask.sum()),
               "failed": n_fail, "action": action})
    log.info("QC %-14s %-34s checked=%d passed=%d failed=%d", dataset, check, len(passed_mask), passed_mask.sum(), n_fail)

e = bronze_eps
fail_reason = pd.Series([[] for _ in range(len(e))], index=e.index)

# C1 not-null: fields every downstream table needs
c1 = e[["id", "feedId", "title", "datePublished", "enclosureUrl"]].notna().all(axis=1) & (e["title"].astype(str).str.strip() != "")
record("api_episodes", "C1 not_null(id,feedId,title,date,url)", "critical", c1, "quarantine")

# C2 duplicates: one row per episode id (pages of the `before` cursor can overlap)
c2 = ~e["id"].duplicated(keep="first")
record("api_episodes", "C2 unique(episode id)", "critical", c2, "quarantine (keep first)")

# C3 range / format: publish date between 2005 and the crawl time, audio URL is http(s)
pub = pd.to_datetime(e["datePublished"], unit="s", utc=True, errors="coerce")
crawl = pd.to_datetime(e["dateCrawled"], unit="s", utc=True, errors="coerce")
c3 = pub.between(EARLIEST_VALID, crawl + pd.Timedelta(days=1)) & e["enclosureUrl"].astype(str).str.match(r"^https?://")
record("api_episodes", "C3 range(date 2005..crawl) + url format", "critical", c3, "quarantine")

# C4 format: language code looks like a BCP-47 tag (en, en-us, zh-TW); bad codes become 'unknown'
lang_raw = e["feedLanguage"].astype(str).str.strip().str.lower()
c4 = lang_raw.str.match(r"^[a-z]{2,3}(-[a-z0-9]{2,4})?$")
record("api_episodes", "C4 format(language code)", "warning", c4, "set language to 'unknown'")

# C5 referential: the episode's show was fetched and has at least one category (needed for enrichment)
shows_with_cat = set(bronze_feeds.loc[bronze_feeds["categories"].apply(lambda c: isinstance(c, dict) and len(c) > 0), "id"])
c5 = e["feedId"].isin(shows_with_cat)
record("api_episodes", "C5 referential(show has category)", "critical", c5, "quarantine")

# Duration is documented here as a profiling finding, not a reject rule: /recent/episodes leaves it empty
n_dur = int(e["duration"].notna().sum()) if "duration" in e.columns else 0
log.info("profiling: duration present in %d of %d episode rows (not returned by /recent/episodes)", n_dur, len(e))

for name, mask in [("C1", c1), ("C2", c2), ("C3", c3), ("C5", c5)]:
    for idx in e.index[~mask]:
        fail_reason[idx].append(name)

# Domain checks: primary keys unique and not null, required user fields present
for tname, key in [("users", "user_id"), ("episodes", "episode_id"), ("shows", "show_id"), ("listening_sessions", "session_id")]:
    d = domain[tname]
    record(f"domain_{tname}", f"unique+not_null({key})", "critical", d[key].notna() & ~d[key].duplicated(), "stop if any fail")
u = domain["users"]
record("domain_users", "not_null(user_email) + format", "warning",
       u["user_email"].astype(str).str.match(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$"), "keep, email_masked = NULL")
ls = domain["listening_sessions"]
record("domain_listening_sessions", "range(listened_seconds >= 0)", "critical", ls["listened_seconds"] >= 0, "stop if any fail")

# Show-level check: a show needs a title to be shown in reports
show_title_ok = bronze_feeds["title"].fillna("").astype(str).str.strip() != ""
record("api_shows", "not_null(show title)", "warning", show_title_ok, "set title to '(untitled feed <id>)'")

pd.DataFrame(qc).to_csv(LOGS / f"qc_report_{run_id}.csv", index=False)

# ---------------------------------------------------------------------------------------------
# SILVER: quarantine failures, clean and type, mask PII, map categories, enrich
# ---------------------------------------------------------------------------------------------
bad = fail_reason.apply(len) > 0
quarantine = e[bad].copy()
quarantine["reject_reason"] = fail_reason[bad].apply(lambda r: ",".join(r))
quarantine["quarantined_at"] = run_ts
quarantine.to_csv(QUAR / "api_episodes_rejected.csv", index=False)
log.info("silver: %d episode rows quarantined, %d pass", bad.sum(), (~bad).sum())
log.info("quarantine reasons: %s", quarantine["reject_reason"].value_counts().to_dict())

LANG_NAMES = {"en": "English", "es": "Spanish", "fr": "French", "de": "German", "zh": "Chinese"}

def base_lang(code_series):
    base = code_series.where(code_series.str.match(r"^[a-z]{2,3}(-[a-z0-9]{2,4})?$"), "unknown")
    return base.str.split("-").str[0]

good = e[~bad].copy()
good_pub, good_crawl = pub[~bad], crawl[~bad]
silver_eps = pd.DataFrame({
    "episode_id": good["id"].astype("int64"),
    "feed_id": good["feedId"].astype("int64"),
    "episode_title": good["title"].astype(str).str.strip(),
    "published_at_utc": good_pub.dt.strftime("%Y-%m-%d %H:%M:%S"),
    "crawled_at_utc": good_crawl.dt.strftime("%Y-%m-%d %H:%M:%S"),
    "days_published_to_crawl": ((good_crawl - good_pub).dt.total_seconds() / 86400).round(2),
    "is_new_release": ((good_crawl - good_pub) <= pd.Timedelta(days=NEW_RELEASE_DAYS)).map({True: "Y", False: "N"}),
    "language_code": base_lang(lang_raw[~bad]),
    "explicit": good["explicit"].fillna(0).astype(int),
    "enclosure_type": good["enclosureType"],
    "ingested_at": good["ingested_at"],
    "source_name": good["source_name"],
})
silver_eps["language_name"] = silver_eps["language_code"].map(LANG_NAMES).fillna("Other")
silver_eps.to_csv(SILVER / "api_episodes.csv", index=False)

f = bronze_feeds[bronze_feeds["id"].isin(silver_eps["feed_id"])].drop_duplicates("id").copy()
silver_shows = pd.DataFrame({
    "feed_id": f["id"].astype("int64"),
    "show_title": [t.strip() if isinstance(t, str) and t.strip() else f"(untitled feed {i})"
                   for t, i in zip(f["title"], f["id"])],
    "language_code": base_lang(f["language"].astype(str).str.strip().str.lower()),
    "episode_count": f["episodeCount"],
    "explicit": f["explicit"].astype(bool).astype(int),
    "is_dead": f["dead"].fillna(0).astype(int),
    "itunes_id": f["itunesId"],
    "author_token": f["author"].apply(token),           # PII: author / owner names tokenised
    "owner_token": f["ownerName"].apply(token),
    "last_update_utc": pd.to_datetime(f["lastUpdateTime"], unit="s", utc=True).dt.strftime("%Y-%m-%d %H:%M:%S"),
    "ingested_at": f["ingested_at"],
    "source_name": f["source_name"],
})
silver_shows["language_name"] = silver_shows["language_code"].map(LANG_NAMES).fillna("Other")
silver_shows.to_csv(SILVER / "api_shows.csv", index=False)

# Category mapping: Podcast Index names -> PodPulse top-level categories (PodPulse taxonomy).
# 1) exact name match to any PodPulse category (parent or child) -> its top-level parent
# 2) manual aliases for names Podcast Index splits into words ("Health & Fitness" -> Health, Fitness)
pp_cat = domain["categories"]
parent_of = {}
for _, r in pp_cat.iterrows():
    top = r["category_name"] if pd.isna(r["parent_category_id"]) else \
        pp_cat.loc[pp_cat["category_id"] == r["parent_category_id"], "category_name"].iloc[0]
    parent_of[re.sub(r"[-_]", " ", r["category_name"]).lower()] = top
ALIASES = {
    "health": "Health & Fitness", "fitness": "Health & Fitness", "mental": "Health & Fitness",
    "medicine": "Health & Fitness", "alternative": "Health & Fitness", "sexuality": "Health & Fitness",
    "society": "Society & Culture", "culture": "Society & Culture", "documentary": "Society & Culture",
    "personal": "Society & Culture", "journals": "Society & Culture", "places": "Society & Culture",
    "travel": "Society & Culture",
    "careers": "Business", "management": "Business", "non profit": "Business",
    "how to": "Education", "courses": "Education", "language": "Education", "learning": "Education",
    "self improvement": "Education",
    "daily": "News",
    "baseball": "Sports", "cricket": "Sports", "fantasy": "Sports", "golf": "Sports", "hockey": "Sports",
    "rugby": "Sports", "soccer": "Sports", "swimming": "Sports", "tennis": "Sports", "volleyball": "Sports",
    "wilderness": "Sports", "wrestling": "Sports",
}

def to_podpulse(pi_name):
    key = re.sub(r"[-_]", " ", str(pi_name)).strip().lower()
    return parent_of.get(key) or ALIASES.get(key) or "Other"

cat_rows = []
for _, r in f.iterrows():
    for cid, cname in (r["categories"] or {}).items():
        cat_rows.append({"feed_id": int(r["id"]), "pi_category_id": int(cid), "pi_category_name": cname,
                         "podpulse_top_category": to_podpulse(cname)})
silver_show_cats = pd.DataFrame(cat_rows)
silver_show_cats.to_csv(SILVER / "api_show_categories.csv", index=False)
cat_map = (silver_show_cats[["pi_category_name", "podpulse_top_category"]].drop_duplicates()
           .sort_values(["podpulse_top_category", "pi_category_name"]))
cat_map.to_csv(SILVER / "category_mapping.csv", index=False)
log.info("silver: %d show-category pairs, %d distinct Podcast Index names mapped (%d to 'Other')",
         len(silver_show_cats), len(cat_map), (cat_map["podpulse_top_category"] == "Other").sum())

# Domain Silver: users get PII masked; other tables are already clean and pass through
silver_users = pd.DataFrame({
    "user_id": u["user_id"], "plan_id": u["plan_id"],
    "name_masked": u["user_name"].apply(mask_name), "name_token": u["user_name"].apply(token),
    "email_masked": u["user_email"].apply(mask_email), "email_token": u["user_email"].apply(token),
    "user_country": u["user_country"], "signup_date": u["signup_date"],
})
silver_users.to_csv(SILVER / "users.csv", index=False)
for tname in ["subscription_plans", "publishers", "categories", "shows", "show_categories", "episodes", "listening_sessions"]:
    domain[tname].to_csv(SILVER / f"{tname}.csv", index=False)
# leak check: no raw name or e-mail value may appear anywhere in the Silver users table
raw_pii = set(u["user_name"].dropna().str.lower()) | set(u["user_email"].dropna().str.lower())
assert not silver_users.astype(str).apply(lambda c: c.str.lower().isin(raw_pii)).any().any(), "raw PII leaked into Silver"
log.info("silver: users masked (%d rows); raw user_name and user_email are not written to Silver", len(silver_users))

# ---------------------------------------------------------------------------------------------
# GOLD: combine PodPulse listening (domain) with live Podcast Index supply (API)
# ---------------------------------------------------------------------------------------------
# PodPulse demand per top-level category (a session is counted once per top-level category)
sess = domain["listening_sessions"].merge(domain["episodes"][["episode_id", "show_id"]], on="episode_id")
sc = domain["show_categories"].merge(pp_cat, on="category_id")
sc["top_category"] = sc["category_name"].str.replace(r"[-_]", " ", regex=True).str.lower().map(parent_of)
show_top = sc[["show_id", "top_category"]].drop_duplicates()
demand = (sess.merge(show_top, on="show_id")
          .groupby("top_category")
          .agg(pp_sessions=("session_id", "count"), pp_listeners=("user_id", "nunique"),
               pp_listening_hours=("listened_seconds", lambda s: round(s.sum() / 3600, 1)),
               pp_completion_rate=("completed", lambda s: round((s == "Y").mean(), 3)))
          .reset_index())

# Live supply per top-level category (an episode is counted once per top-level category of its show)
ep_top = (silver_eps[["episode_id", "feed_id", "is_new_release"]]
          .merge(silver_show_cats[["feed_id", "podpulse_top_category"]].drop_duplicates(), on="feed_id")
          .rename(columns={"podpulse_top_category": "top_category"}))
supply = (ep_top.groupby("top_category")
          .agg(api_episodes=("episode_id", "nunique"), api_shows=("feed_id", "nunique"),
               api_new_releases=("is_new_release", lambda s: int((s == "Y").sum())))
          .reset_index())

g1 = demand.merge(supply, on="top_category", how="outer")
for c in ["pp_sessions", "pp_listeners", "api_episodes", "api_shows", "api_new_releases"]:
    g1[c] = g1[c].fillna(0).astype(int)
g1["pp_listening_hours"] = g1["pp_listening_hours"].fillna(0)
g1["pp_hours_share"] = (g1["pp_listening_hours"] / g1["pp_listening_hours"].sum()).round(3)
pod = g1["top_category"] != "Other"
g1["api_supply_share"] = (g1["api_episodes"] / g1.loc[pod, "api_episodes"].sum()).where(pod).round(3)
g1["demand_minus_supply"] = (g1["pp_hours_share"] - g1["api_supply_share"]).round(3)
g1["snapshot_utc"] = run_ts
g1 = g1.sort_values("demand_minus_supply", ascending=False, na_position="last")
g1.to_csv(GOLD / "gold_category_demand_vs_supply.csv", index=False)

# PodPulse engagement vs live supply by language
pp_lang = (sess.merge(domain["shows"][["show_id", "show_language"]], on="show_id")
           .groupby("show_language")
           .agg(pp_shows=("show_id", "nunique"), pp_sessions=("session_id", "count"),
                pp_listening_hours=("listened_seconds", lambda s: round(s.sum() / 3600, 1)),
                pp_completion_rate=("completed", lambda s: round((s == "Y").mean(), 3)))
           .reset_index().rename(columns={"show_language": "language_name"}))
api_lang = (silver_eps.groupby("language_name")
            .agg(api_episodes=("episode_id", "count"), api_shows=("feed_id", "nunique"),
                 api_new_releases=("is_new_release", lambda s: int((s == "Y").sum())))
            .reset_index())
g2 = pp_lang.merge(api_lang, on="language_name", how="outer").fillna(0)
for c in ["pp_shows", "pp_sessions", "api_episodes", "api_shows", "api_new_releases"]:
    g2[c] = g2[c].astype(int)
g2["pp_session_share"] = (g2["pp_sessions"] / g2["pp_sessions"].sum()).round(3)
g2["api_episode_share"] = (g2["api_episodes"] / g2["api_episodes"].sum()).round(3)
g2["snapshot_utc"] = run_ts
g2 = g2.sort_values("pp_sessions", ascending=False)
g2.to_csv(GOLD / "gold_language_engagement_vs_supply.csv", index=False)

log.info("gold: %d category rows, %d language rows", len(g1), len(g2))
print("\n=== QC summary ===")
print(pd.DataFrame(qc)[["dataset", "check", "severity", "rows_checked", "passed", "failed"]].to_string(index=False))
print("\n=== gold_category_demand_vs_supply ===")
print(g1.drop(columns=["snapshot_utc"]).to_string(index=False))
print("\n=== gold_language_engagement_vs_supply ===")
print(g2.drop(columns=["snapshot_utc"]).to_string(index=False))
