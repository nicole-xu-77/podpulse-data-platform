-- =====================================================================================
-- PodPulse - dimensional star schema (with SCD Type 2) in podpulse_dw
-- Run in MySQL Workbench after 03_load_staging.py, top to bottom (Ctrl/Cmd + Shift + Enter).
-- Sources: podpulse_silver (cleaned, PII-masked) and podpulse_gold (live API enrichment).
--
-- Grain of the fact table: ONE ROW PER LISTENING SESSION
--   (one user playing one episode, starting at one moment, on one device).
--
--   dim_date  ─┐
--   dim_user  ─┤   (SCD2: one row per user per plan period)
--   dim_episode┼── fact_listening_session
--   dim_device ┘
--   dim_episode ── bridge_episode_category ── dim_category  (a show has 1-3 categories)
-- =====================================================================================

DROP DATABASE IF EXISTS podpulse_dw;
CREATE DATABASE podpulse_dw CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE podpulse_dw;

-- -------------------------------------------------------------------------------------
-- 1. DDL
-- -------------------------------------------------------------------------------------
CREATE TABLE dim_date (
    date_key      INT          NOT NULL,           -- surrogate key in YYYYMMDD form
    full_date     DATE         NOT NULL,
    year_num      SMALLINT     NOT NULL,
    quarter_num   TINYINT      NOT NULL,
    month_num     TINYINT      NOT NULL,
    month_name    VARCHAR(9)   NOT NULL,
    month_label   CHAR(7)      NOT NULL,           -- e.g. 2026-09
    iso_week      CHAR(8)      NOT NULL,           -- e.g. 2026-W37
    day_of_week   TINYINT      NOT NULL,           -- 1 = Monday ... 7 = Sunday
    day_name      VARCHAR(9)   NOT NULL,
    is_weekend    CHAR(1)      NOT NULL,           -- Y / N
    PRIMARY KEY (date_key),
    UNIQUE KEY uq_dim_date_full (full_date)
);

CREATE TABLE dim_device (
    device_key    TINYINT      NOT NULL AUTO_INCREMENT,
    device_type   VARCHAR(20)  NOT NULL,           -- business key
    device_class  VARCHAR(20)  NOT NULL,           -- On the go / At home
    PRIMARY KEY (device_key),
    UNIQUE KEY uq_dim_device_type (device_type)
);

CREATE TABLE dim_episode (
    episode_key           INT           NOT NULL AUTO_INCREMENT,
    episode_id            INT           NOT NULL,  -- business key
    episode_title         VARCHAR(150)  NOT NULL,
    episode_duration_sec  INT           NOT NULL,
    duration_band         VARCHAR(12)   NOT NULL,  -- <20 min / 20-40 min / 40-60 min / 60+ min
    show_id               INT           NOT NULL,
    show_title            VARCHAR(100)  NOT NULL,
    show_language         VARCHAR(20)   NOT NULL,
    publisher_name        VARCHAR(60)   NOT NULL,
    publisher_country     VARCHAR(30)   NOT NULL,
    PRIMARY KEY (episode_key),
    UNIQUE KEY uq_dim_episode_id (episode_id)
);

-- Category dimension enriched with the live Podcast Index snapshot (Gold layer)
CREATE TABLE dim_category (
    category_key            TINYINT       NOT NULL AUTO_INCREMENT,
    top_category            VARCHAR(40)   NOT NULL,   -- business key
    live_api_episodes       INT           NOT NULL,
    live_api_new_releases   INT           NOT NULL,
    live_api_supply_share   DECIMAL(5,3)  NULL,
    live_snapshot_utc       DATETIME      NULL,
    PRIMARY KEY (category_key),
    UNIQUE KEY uq_dim_category_name (top_category)
);

-- An episode belongs to every top-level category of its show; weight splits a session across them
CREATE TABLE bridge_episode_category (
    episode_key        INT           NOT NULL,
    category_key       TINYINT       NOT NULL,
    allocation_weight  DECIMAL(5,4)  NOT NULL,     -- 1 / number of top-level categories of the show
    PRIMARY KEY (episode_key, category_key),
    CONSTRAINT fk_bridge_episode  FOREIGN KEY (episode_key)  REFERENCES dim_episode (episode_key),
    CONSTRAINT fk_bridge_category FOREIGN KEY (category_key) REFERENCES dim_category (category_key)
);

-- SCD Type 2: a new row every time a user's subscription plan changes
CREATE TABLE dim_user (
    user_key        INT           NOT NULL AUTO_INCREMENT,   -- surrogate key (one per version)
    user_id         INT           NOT NULL,                  -- business key (same for all versions)
    plan_name       VARCHAR(20)   NOT NULL,                  -- tracked attribute (Type 2)
    plan_price_usd  DECIMAL(5,2)  NOT NULL,
    user_country    VARCHAR(30)   NULL,
    name_masked     VARCHAR(10)   NULL,                      -- PII already masked in Silver
    email_masked    VARCHAR(100)  NULL,
    signup_date     DATE          NOT NULL,
    valid_from      DATETIME      NOT NULL,                  -- version starts (inclusive)
    valid_to        DATETIME      NOT NULL,                  -- version ends (exclusive); 9999-12-31 if open
    is_current      TINYINT(1)    NOT NULL,                  -- 1 = current version
    PRIMARY KEY (user_key),
    UNIQUE KEY uq_dim_user_version (user_id, valid_from),
    KEY idx_dim_user_current (user_id, is_current)
);

CREATE TABLE fact_listening_session (
    session_id            INT           NOT NULL,     -- degenerate dimension (source session id)
    date_key              INT           NOT NULL,
    user_key              INT           NOT NULL,     -- the user VERSION valid when the session started
    episode_key           INT           NOT NULL,
    device_key            TINYINT       NOT NULL,
    start_hour            TINYINT       NOT NULL,
    session_start_ts      DATETIME      NOT NULL,
    listened_seconds      INT           NOT NULL,     -- measure
    episode_duration_sec  INT           NOT NULL,     -- measure (copied for ratio calculations)
    completed_flag        TINYINT(1)    NOT NULL,     -- measure: 1 if the user heard >= 90%
    listen_ratio          DECIMAL(5,3)  NOT NULL,     -- measure: listened / duration, capped at 1
    PRIMARY KEY (session_id),
    CONSTRAINT fk_fact_date    FOREIGN KEY (date_key)    REFERENCES dim_date (date_key),
    CONSTRAINT fk_fact_user    FOREIGN KEY (user_key)    REFERENCES dim_user (user_key),
    CONSTRAINT fk_fact_episode FOREIGN KEY (episode_key) REFERENCES dim_episode (episode_key),
    CONSTRAINT fk_fact_device  FOREIGN KEY (device_key)  REFERENCES dim_device (device_key)
);

-- -------------------------------------------------------------------------------------
-- 2. LOAD DIMENSIONS (ELT: SQL INSERT ... SELECT from Silver / Gold)
-- -------------------------------------------------------------------------------------
-- dim_date: every day from 2026-07-01 to 2026-12-31 (recursive CTE)
INSERT INTO dim_date
WITH RECURSIVE days AS (
    SELECT DATE('2026-07-01') AS d
    UNION ALL
    SELECT d + INTERVAL 1 DAY FROM days WHERE d < '2026-12-31'
)
SELECT CAST(DATE_FORMAT(d, '%Y%m%d') AS UNSIGNED), d, YEAR(d), QUARTER(d), MONTH(d), MONTHNAME(d),
       DATE_FORMAT(d, '%Y-%m'), CONCAT(YEARWEEK(d, 3) DIV 100, '-W', LPAD(YEARWEEK(d, 3) MOD 100, 2, '0')),
       WEEKDAY(d) + 1, DAYNAME(d), IF(WEEKDAY(d) >= 5, 'Y', 'N')
FROM days;

INSERT INTO dim_device (device_type, device_class)
SELECT DISTINCT device_type,
       CASE WHEN device_type IN ('mobile', 'tablet') THEN 'On the go' ELSE 'At home' END
FROM podpulse_silver.listening_sessions
ORDER BY device_type;

INSERT INTO dim_episode (episode_id, episode_title, episode_duration_sec, duration_band,
                         show_id, show_title, show_language, publisher_name, publisher_country)
SELECT e.episode_id, e.episode_title, e.episode_duration_sec,
       CASE WHEN e.episode_duration_sec < 1200 THEN '<20 min'
            WHEN e.episode_duration_sec < 2400 THEN '20-40 min'
            WHEN e.episode_duration_sec < 3600 THEN '40-60 min'
            ELSE '60+ min' END,
       s.show_id, s.show_title, s.show_language, p.publisher_name, p.publisher_country
FROM podpulse_silver.episodes e
JOIN podpulse_silver.shows s       ON s.show_id = e.show_id
JOIN podpulse_silver.publishers p  ON p.publisher_id = s.publisher_id;

INSERT INTO dim_category (top_category, live_api_episodes, live_api_new_releases, live_api_supply_share, live_snapshot_utc)
SELECT top_category, api_episodes, api_new_releases, api_supply_share, snapshot_utc
FROM podpulse_gold.category_demand_vs_supply
WHERE top_category <> 'Other';            -- 'Other' = Podcast Index topics outside the PodPulse catalog

INSERT INTO bridge_episode_category (episode_key, category_key, allocation_weight)
WITH show_top AS (                        -- top-level category of every show (child -> parent)
    SELECT DISTINCT sc.show_id, COALESCE(parent.category_name, c.category_name) AS top_category
    FROM podpulse_silver.show_categories sc
    JOIN podpulse_silver.categories c           ON c.category_id = sc.category_id
    LEFT JOIN podpulse_silver.categories parent ON parent.category_id = c.parent_category_id
)
SELECT de.episode_key, dc.category_key,
       ROUND(1 / COUNT(*) OVER (PARTITION BY de.episode_key), 4)
FROM dim_episode de
JOIN show_top st     ON st.show_id = de.show_id
JOIN dim_category dc ON dc.top_category = st.top_category;

-- dim_user, initial load: one open version per user, valid from the signup date
INSERT INTO dim_user (user_id, plan_name, plan_price_usd, user_country, name_masked, email_masked,
                      signup_date, valid_from, valid_to, is_current)
SELECT u.user_id, p.plan_name, p.plan_price_usd, u.user_country, u.name_masked, u.email_masked,
       u.signup_date, u.signup_date, '9999-12-31 00:00:00', 1
FROM podpulse_silver.users u
JOIN podpulse_silver.subscription_plans p ON p.plan_id = u.plan_id;

-- -------------------------------------------------------------------------------------
-- 3. SCD TYPE 2: apply a batch of plan changes (simulated CDC events from the OLTP database)
-- -------------------------------------------------------------------------------------
-- In production these events arrive from RDS through AWS DMS. Here they are
-- simulated: 5 upgrades from Free, 2 upgrades from Plus to Premium and 1 downgrade.
CREATE TABLE stg_user_plan_changes (
    user_id        INT          NOT NULL,
    new_plan_name  VARCHAR(20)  NOT NULL,
    changed_at     DATETIME     NOT NULL,
    PRIMARY KEY (user_id, changed_at)
);
INSERT INTO stg_user_plan_changes VALUES
    (10100, 'Plus',    '2026-09-01 00:00:00'),
    (10540, 'Plus',    '2026-09-08 00:00:00'),
    (10391, 'Premium', '2026-09-10 00:00:00'),
    (10528, 'Premium', '2026-09-15 00:00:00'),
    (10701, 'Premium', '2026-09-20 00:00:00'),
    (10220, 'Plus',    '2026-09-22 00:00:00'),
    (10643, 'Plus',    '2026-10-01 00:00:00'),
    (10014, 'Free',    '2026-10-05 00:00:00');

START TRANSACTION;
-- Step A: expire the current version (close its validity window, no longer current)
UPDATE dim_user d
JOIN stg_user_plan_changes c ON c.user_id = d.user_id AND d.is_current = 1
SET d.valid_to = c.changed_at,
    d.is_current = 0
WHERE d.plan_name <> c.new_plan_name;

-- Step B: insert the new current version, copying the unchanged attributes
INSERT INTO dim_user (user_id, plan_name, plan_price_usd, user_country, name_masked, email_masked,
                      signup_date, valid_from, valid_to, is_current)
SELECT d.user_id, c.new_plan_name, p.plan_price_usd, d.user_country, d.name_masked, d.email_masked,
       d.signup_date, c.changed_at, '9999-12-31 00:00:00', 1
FROM stg_user_plan_changes c
JOIN dim_user d ON d.user_id = c.user_id AND d.valid_to = c.changed_at AND d.is_current = 0
JOIN podpulse_silver.subscription_plans p ON p.plan_name = c.new_plan_name;
COMMIT;

-- -------------------------------------------------------------------------------------
-- 4. LOAD THE FACT TABLE (point-in-time lookup of the user version)
-- -------------------------------------------------------------------------------------
INSERT INTO fact_listening_session
SELECT s.session_id,
       CAST(DATE_FORMAT(s.session_start_ts, '%Y%m%d') AS UNSIGNED),
       du.user_key,
       de.episode_key,
       dv.device_key,
       HOUR(s.session_start_ts),
       s.session_start_ts,
       s.listened_seconds,
       de.episode_duration_sec,
       IF(s.completed = 'Y', 1, 0),
       LEAST(ROUND(s.listened_seconds / de.episode_duration_sec, 3), 1)
FROM podpulse_silver.listening_sessions s
JOIN dim_user du    ON du.user_id = s.user_id
                   AND s.session_start_ts >= du.valid_from
                   AND s.session_start_ts <  du.valid_to       -- the version valid at that moment
JOIN dim_episode de ON de.episode_id = s.episode_id
JOIN dim_device dv  ON dv.device_type = s.device_type;

-- -------------------------------------------------------------------------------------
-- 5. CHECKS (screenshot these)
-- -------------------------------------------------------------------------------------
-- 5a. row counts: the fact table must have exactly as many rows as Silver sessions (11,820)
SELECT 'dim_date' AS table_name, COUNT(*) AS row_count FROM dim_date
UNION ALL SELECT 'dim_device', COUNT(*) FROM dim_device
UNION ALL SELECT 'dim_episode', COUNT(*) FROM dim_episode
UNION ALL SELECT 'dim_category', COUNT(*) FROM dim_category
UNION ALL SELECT 'bridge_episode_category', COUNT(*) FROM bridge_episode_category
UNION ALL SELECT 'dim_user (all versions)', COUNT(*) FROM dim_user
UNION ALL SELECT 'dim_user (current)', SUM(is_current) FROM dim_user
UNION ALL SELECT 'fact_listening_session', COUNT(*) FROM fact_listening_session
UNION ALL SELECT 'silver.listening_sessions', COUNT(*) FROM podpulse_silver.listening_sessions;

-- 5b. SCD2 proof: expired and current rows of every user whose plan changed
SELECT user_key, user_id, plan_name, plan_price_usd, valid_from, valid_to, is_current
FROM dim_user
WHERE user_id IN (SELECT user_id FROM stg_user_plan_changes)
ORDER BY user_id, valid_from;

-- 5c. SCD2 at work in the fact table: sessions of user 10100 before and after the upgrade
--     point to different user_key values
SELECT du.user_id, du.user_key, du.plan_name, MIN(f.session_start_ts) AS first_session,
       MAX(f.session_start_ts) AS last_session, COUNT(*) AS sessions
FROM fact_listening_session f
JOIN dim_user du ON du.user_key = f.user_key
WHERE du.user_id = 10100
GROUP BY du.user_id, du.user_key, du.plan_name
ORDER BY first_session;
