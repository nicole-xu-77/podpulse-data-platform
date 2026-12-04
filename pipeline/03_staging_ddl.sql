-- =====================================================================================
-- PodPulse - Medallion staging tables (Bronze / Silver / Gold)
-- Run automatically by 03_load_staging.py (it executes this file, then loads the data).
-- Engine: Amazon RDS for MySQL 8.4
--
-- One MySQL database (schema) per layer, so access can be granted per layer:
--   podpulse_bronze  raw data exactly as received + audit columns (restricted: contains raw PII)
--   podpulse_silver  cleaned, typed, de-duplicated, PII-masked; quarantine table for rejected rows
--   podpulse_gold    curated analytics tables (domain listening + live API enrichment)
-- The star schema lives in a fourth database, podpulse_dw (see 04_star_schema.sql).
-- =====================================================================================

CREATE DATABASE IF NOT EXISTS podpulse_bronze CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS podpulse_silver CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS podpulse_gold   CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;

-- -------------------------------------------------------------------------------------
-- BRONZE
-- -------------------------------------------------------------------------------------
-- Every Podcast Index response is stored untouched as JSON (one row per API call).
DROP TABLE IF EXISTS podpulse_bronze.api_responses;
CREATE TABLE podpulse_bronze.api_responses (
    response_id     INT          NOT NULL AUTO_INCREMENT,
    source_name     VARCHAR(60)  NOT NULL,          -- e.g. podcastindex:/recent/episodes
    ingested_at     DATETIME     NOT NULL,          -- UTC
    request_params  JSON         NULL,
    payload         JSON         NOT NULL,          -- raw response body, never modified
    PRIMARY KEY (response_id),
    KEY idx_bronze_api_source (source_name)
);

-- Domain records landed unchanged (+ audit columns). Raw PII stays in this layer only.
DROP TABLE IF EXISTS podpulse_bronze.domain_subscription_plans;
CREATE TABLE podpulse_bronze.domain_subscription_plans (
    plan_id INT, plan_name VARCHAR(20), plan_price_usd DECIMAL(5,2),
    ingested_at DATETIME NOT NULL, source_name VARCHAR(60) NOT NULL);

DROP TABLE IF EXISTS podpulse_bronze.domain_publishers;
CREATE TABLE podpulse_bronze.domain_publishers (
    publisher_id INT, publisher_name VARCHAR(60), publisher_country VARCHAR(30),
    ingested_at DATETIME NOT NULL, source_name VARCHAR(60) NOT NULL);

DROP TABLE IF EXISTS podpulse_bronze.domain_categories;
CREATE TABLE podpulse_bronze.domain_categories (
    category_id INT, category_name VARCHAR(40), parent_category_id INT,
    ingested_at DATETIME NOT NULL, source_name VARCHAR(60) NOT NULL);

DROP TABLE IF EXISTS podpulse_bronze.domain_shows;
CREATE TABLE podpulse_bronze.domain_shows (
    show_id INT, show_title VARCHAR(100), show_language VARCHAR(20), publisher_id INT,
    ingested_at DATETIME NOT NULL, source_name VARCHAR(60) NOT NULL);

DROP TABLE IF EXISTS podpulse_bronze.domain_show_categories;
CREATE TABLE podpulse_bronze.domain_show_categories (
    show_id INT, category_id INT,
    ingested_at DATETIME NOT NULL, source_name VARCHAR(60) NOT NULL);

DROP TABLE IF EXISTS podpulse_bronze.domain_episodes;
CREATE TABLE podpulse_bronze.domain_episodes (
    episode_id INT, show_id INT, episode_title VARCHAR(150), episode_duration_sec INT,
    ingested_at DATETIME NOT NULL, source_name VARCHAR(60) NOT NULL);

DROP TABLE IF EXISTS podpulse_bronze.domain_users;
CREATE TABLE podpulse_bronze.domain_users (
    user_id INT, plan_id INT, user_name VARCHAR(60), user_email VARCHAR(100),
    user_country VARCHAR(30), signup_date DATE,
    ingested_at DATETIME NOT NULL, source_name VARCHAR(60) NOT NULL);

DROP TABLE IF EXISTS podpulse_bronze.domain_listening_sessions;
CREATE TABLE podpulse_bronze.domain_listening_sessions (
    session_id INT, user_id INT, episode_id INT, session_start_ts DATETIME,
    listened_seconds INT, completed CHAR(1), device_type VARCHAR(20),
    ingested_at DATETIME NOT NULL, source_name VARCHAR(60) NOT NULL);

-- -------------------------------------------------------------------------------------
-- SILVER
-- -------------------------------------------------------------------------------------
DROP TABLE IF EXISTS podpulse_silver.api_episodes;
CREATE TABLE podpulse_silver.api_episodes (
    episode_id               BIGINT        NOT NULL,
    feed_id                  BIGINT        NOT NULL,
    episode_title            VARCHAR(300)  NOT NULL,
    published_at_utc         DATETIME      NOT NULL,
    crawled_at_utc           DATETIME      NOT NULL,
    days_published_to_crawl  DECIMAL(9,2)  NOT NULL,
    is_new_release           CHAR(1)       NOT NULL,     -- Y if crawled within 7 days of publishing
    language_code            VARCHAR(10)   NOT NULL,
    language_name            VARCHAR(20)   NOT NULL,
    explicit                 TINYINT       NOT NULL,
    enclosure_type           VARCHAR(40)   NULL,
    ingested_at              DATETIME      NOT NULL,
    source_name              VARCHAR(60)   NOT NULL,
    PRIMARY KEY (episode_id),
    KEY idx_silver_api_ep_feed (feed_id)
);

DROP TABLE IF EXISTS podpulse_silver.api_shows;
CREATE TABLE podpulse_silver.api_shows (
    feed_id          BIGINT        NOT NULL,
    show_title       VARCHAR(300)  NOT NULL,
    language_code    VARCHAR(10)   NOT NULL,
    language_name    VARCHAR(20)   NOT NULL,
    episode_count    INT           NULL,
    explicit         TINYINT       NOT NULL,
    is_dead          TINYINT       NOT NULL,
    itunes_id        BIGINT        NULL,
    author_token     CHAR(64)      NULL,     -- HMAC-SHA256 of the author byline (PII masked)
    owner_token      CHAR(64)      NULL,     -- HMAC-SHA256 of the owner name   (PII masked)
    last_update_utc  DATETIME      NULL,
    ingested_at      DATETIME      NOT NULL,
    source_name      VARCHAR(60)   NOT NULL,
    PRIMARY KEY (feed_id)
);

DROP TABLE IF EXISTS podpulse_silver.api_show_categories;
CREATE TABLE podpulse_silver.api_show_categories (
    feed_id                BIGINT       NOT NULL,
    pi_category_id         INT          NOT NULL,
    pi_category_name       VARCHAR(40)  NOT NULL,
    podpulse_top_category  VARCHAR(40)  NOT NULL,     -- mapped to the PodPulse taxonomy, or 'Other'
    PRIMARY KEY (feed_id, pi_category_id)
);

DROP TABLE IF EXISTS podpulse_silver.category_mapping;
CREATE TABLE podpulse_silver.category_mapping (
    pi_category_name       VARCHAR(40)  NOT NULL,
    podpulse_top_category  VARCHAR(40)  NOT NULL,
    PRIMARY KEY (pi_category_name)
);

-- Rows that failed a critical quality check (kept for audit, never used downstream)
DROP TABLE IF EXISTS podpulse_silver.quarantine_api_episodes;
CREATE TABLE podpulse_silver.quarantine_api_episodes (
    quarantine_id   INT           NOT NULL AUTO_INCREMENT,
    id              BIGINT        NULL,
    title           VARCHAR(500)  NULL,
    feedId          BIGINT        NULL,
    feedTitle       VARCHAR(300)  NULL,
    feedLanguage    VARCHAR(20)   NULL,
    datePublished   BIGINT        NULL,
    dateCrawled     BIGINT        NULL,
    reject_reason   VARCHAR(40)   NOT NULL,           -- failed check ids, e.g. C5
    ingested_at     DATETIME      NOT NULL,
    source_name     VARCHAR(60)   NOT NULL,
    quarantined_at  DATETIME      NOT NULL,
    PRIMARY KEY (quarantine_id)
);

-- Domain tables - users are PII-masked, the others pass through unchanged
DROP TABLE IF EXISTS podpulse_silver.subscription_plans;
CREATE TABLE podpulse_silver.subscription_plans (
    plan_id INT NOT NULL, plan_name VARCHAR(20) NOT NULL, plan_price_usd DECIMAL(5,2) NOT NULL,
    PRIMARY KEY (plan_id), UNIQUE KEY uq_silver_plan_name (plan_name));

DROP TABLE IF EXISTS podpulse_silver.publishers;
CREATE TABLE podpulse_silver.publishers (
    publisher_id INT NOT NULL, publisher_name VARCHAR(60) NOT NULL, publisher_country VARCHAR(30) NOT NULL,
    PRIMARY KEY (publisher_id));

DROP TABLE IF EXISTS podpulse_silver.categories;
CREATE TABLE podpulse_silver.categories (
    category_id INT NOT NULL, category_name VARCHAR(40) NOT NULL, parent_category_id INT NULL,
    PRIMARY KEY (category_id));

DROP TABLE IF EXISTS podpulse_silver.shows;
CREATE TABLE podpulse_silver.shows (
    show_id INT NOT NULL, show_title VARCHAR(100) NOT NULL, show_language VARCHAR(20) NOT NULL,
    publisher_id INT NOT NULL, PRIMARY KEY (show_id));

DROP TABLE IF EXISTS podpulse_silver.show_categories;
CREATE TABLE podpulse_silver.show_categories (
    show_id INT NOT NULL, category_id INT NOT NULL, PRIMARY KEY (show_id, category_id));

DROP TABLE IF EXISTS podpulse_silver.episodes;
CREATE TABLE podpulse_silver.episodes (
    episode_id INT NOT NULL, show_id INT NOT NULL, episode_title VARCHAR(150) NOT NULL,
    episode_duration_sec INT NOT NULL, PRIMARY KEY (episode_id));

DROP TABLE IF EXISTS podpulse_silver.users;
CREATE TABLE podpulse_silver.users (
    user_id       INT          NOT NULL,
    plan_id       INT          NOT NULL,
    name_masked   VARCHAR(10)  NULL,      -- partial redaction, e.g. E***
    name_token    CHAR(64)     NULL,      -- HMAC-SHA256(salt, name)
    email_masked  VARCHAR(100) NULL,      -- partial redaction, e.g. e***@icloud.com
    email_token   CHAR(64)     NULL,      -- HMAC-SHA256(salt, lower(email)), joinable token
    user_country  VARCHAR(30)  NULL,
    signup_date   DATE         NOT NULL,
    PRIMARY KEY (user_id)
);

DROP TABLE IF EXISTS podpulse_silver.listening_sessions;
CREATE TABLE podpulse_silver.listening_sessions (
    session_id INT NOT NULL, user_id INT NOT NULL, episode_id INT NOT NULL,
    session_start_ts DATETIME NOT NULL, listened_seconds INT NOT NULL,
    completed CHAR(1) NOT NULL, device_type VARCHAR(20) NOT NULL,
    PRIMARY KEY (session_id));

-- -------------------------------------------------------------------------------------
-- GOLD
-- -------------------------------------------------------------------------------------
DROP TABLE IF EXISTS podpulse_gold.category_demand_vs_supply;
CREATE TABLE podpulse_gold.category_demand_vs_supply (
    top_category         VARCHAR(40)   NOT NULL,
    pp_sessions          INT           NOT NULL,   -- PodPulse listening (domain)
    pp_listeners         INT           NOT NULL,
    pp_listening_hours   DECIMAL(10,1) NOT NULL,
    pp_completion_rate   DECIMAL(5,3)  NULL,
    api_episodes         INT           NOT NULL,   -- live Podcast Index supply (API)
    api_shows            INT           NOT NULL,
    api_new_releases     INT           NOT NULL,
    pp_hours_share       DECIMAL(5,3)  NOT NULL,
    api_supply_share     DECIMAL(5,3)  NULL,
    demand_minus_supply  DECIMAL(5,3)  NULL,       -- > 0: listeners want more than the market supplies
    snapshot_utc         DATETIME      NOT NULL,
    PRIMARY KEY (top_category)
);

DROP TABLE IF EXISTS podpulse_gold.language_engagement_vs_supply;
CREATE TABLE podpulse_gold.language_engagement_vs_supply (
    language_name        VARCHAR(20)   NOT NULL,
    pp_shows             INT           NOT NULL,
    pp_sessions          INT           NOT NULL,
    pp_listening_hours   DECIMAL(10,1) NOT NULL,
    pp_completion_rate   DECIMAL(5,3)  NOT NULL,
    api_episodes         INT           NOT NULL,
    api_shows            INT           NOT NULL,
    api_new_releases     INT           NOT NULL,
    pp_session_share     DECIMAL(5,3)  NOT NULL,
    api_episode_share    DECIMAL(5,3)  NOT NULL,
    snapshot_utc         DATETIME      NOT NULL,
    PRIMARY KEY (language_name)
);
