-- =====================================================================================
-- PodPulse - analytical queries on the star schema (podpulse_dw)
--   W1-W5 : analytical queries (W1 and W4 use WITH ROLLUP)
--   OPT   : query profiling and optimization (section OPT)
--   R1-R3 : queries that play to the relational model's strengths
-- Data window: 2026-07-31 to 2026-10-28, so dates are fixed rather than NOW().
-- Run one statement at a time in MySQL Workbench (cursor in the query, Ctrl/Cmd + Enter).
-- =====================================================================================
USE podpulse_dw;

-- -------------------------------------------------------------------------------------
-- W1  Business question: How much listening and subscription revenue does each plan bring
--     in per month, with subtotals per month and a grand total?            [WITH ROLLUP]
--     Revenue = distinct paying users in that month x their plan price (point-in-time plan,
--     thanks to SCD2: an upgraded user counts under Free before the upgrade, Plus after).
-- -------------------------------------------------------------------------------------
SELECT
    IF(GROUPING(d.month_label), 'ALL MONTHS', d.month_label)  AS month,
    IF(GROUPING(u.plan_name),   'ALL PLANS',  u.plan_name)    AS plan,
    COUNT(*)                                                  AS sessions,
    COUNT(DISTINCT u.user_id)                                 AS listeners,
    ROUND(SUM(f.listened_seconds) / 3600, 1)                  AS listening_hours,
    ROUND(AVG(f.completed_flag) * 100, 1)                     AS completion_pct
FROM fact_listening_session f
JOIN dim_date d ON d.date_key = f.date_key
JOIN dim_user u ON u.user_key = f.user_key
GROUP BY d.month_label, u.plan_name WITH ROLLUP
ORDER BY GROUPING(d.month_label), d.month_label, GROUPING(u.plan_name), u.plan_name;

-- -------------------------------------------------------------------------------------
-- W2  Business question: Which categories do PodPulse listeners spend their time on, and
--     how does that compare with what the podcast market is publishing right now?
--     (warehouse listening joined with the live Podcast Index snapshot in dim_category)
-- -------------------------------------------------------------------------------------
SELECT
    c.top_category,
    ROUND(SUM(f.listened_seconds * b.allocation_weight) / 3600, 1)          AS listening_hours,
    ROUND(SUM(f.listened_seconds * b.allocation_weight)
          / (SELECT SUM(listened_seconds) FROM fact_listening_session), 3)    AS share_of_listening,
    c.live_api_supply_share                                                  AS share_of_new_episodes,
    ROUND(SUM(f.listened_seconds * b.allocation_weight)
          / (SELECT SUM(listened_seconds) FROM fact_listening_session)
          - c.live_api_supply_share, 3)                                      AS demand_minus_supply
FROM fact_listening_session f
JOIN bridge_episode_category b ON b.episode_key = f.episode_key
JOIN dim_category c            ON c.category_key = b.category_key
GROUP BY c.top_category, c.live_api_supply_share
ORDER BY demand_minus_supply DESC;

-- -------------------------------------------------------------------------------------
-- W3  Business question: Did users who changed plan listen differently after the change?
--     (only possible because dim_user keeps the old and the new version - SCD2)
-- -------------------------------------------------------------------------------------
SELECT
    u.user_id,
    MAX(CASE WHEN u.is_current = 0 THEN u.plan_name END)                           AS old_plan,
    MAX(CASE WHEN u.is_current = 1 THEN u.plan_name END)                           AS new_plan,
    ROUND(SUM(CASE WHEN u.is_current = 0 THEN f.listened_seconds END)
          / NULLIF(SUM(CASE WHEN u.is_current = 0 THEN 1 END), 0) / 60, 1)         AS avg_min_per_session_before,
    ROUND(SUM(CASE WHEN u.is_current = 1 THEN f.listened_seconds END)
          / NULLIF(SUM(CASE WHEN u.is_current = 1 THEN 1 END), 0) / 60, 1)         AS avg_min_per_session_after,
    ROUND(AVG(CASE WHEN u.is_current = 0 THEN f.completed_flag END) * 100, 1)      AS completion_pct_before,
    ROUND(AVG(CASE WHEN u.is_current = 1 THEN f.completed_flag END) * 100, 1)      AS completion_pct_after
FROM fact_listening_session f
JOIN dim_user u ON u.user_key = f.user_key
WHERE u.user_id IN (SELECT user_id FROM dim_user GROUP BY user_id HAVING COUNT(*) > 1)
GROUP BY u.user_id
ORDER BY u.user_id;

-- -------------------------------------------------------------------------------------
-- W4  Business question: How does engagement differ between weekdays and weekends on each
--     device, with subtotals per device and overall?                        [WITH ROLLUP]
-- -------------------------------------------------------------------------------------
SELECT
    IF(GROUPING(v.device_type), 'ALL DEVICES', v.device_type)                     AS device,
    IF(GROUPING(d.is_weekend), 'ALL DAYS', IF(d.is_weekend = 'Y', 'Weekend', 'Weekday')) AS day_type,
    COUNT(*)                                                                      AS sessions,
    ROUND(AVG(f.listened_seconds) / 60, 1)                                        AS avg_minutes,
    ROUND(AVG(f.listen_ratio) * 100, 1)                                           AS avg_pct_heard,
    ROUND(AVG(f.completed_flag) * 100, 1)                                         AS completion_pct
FROM fact_listening_session f
JOIN dim_device v ON v.device_key = f.device_key
JOIN dim_date d   ON d.date_key = f.date_key
GROUP BY v.device_type, d.is_weekend WITH ROLLUP
ORDER BY GROUPING(v.device_type), v.device_type, GROUPING(d.is_weekend), d.is_weekend;

-- -------------------------------------------------------------------------------------
-- W5  Business question: Is weekly listening growing for each show language, once week-to-
--     week noise is smoothed with a 3-week moving average?  (full ISO weeks only)
-- -------------------------------------------------------------------------------------
WITH weekly AS (
    SELECT e.show_language, d.iso_week,
           ROUND(SUM(f.listened_seconds) / 3600, 1) AS listening_hours
    FROM fact_listening_session f
    JOIN dim_date d    ON d.date_key = f.date_key
    JOIN dim_episode e ON e.episode_key = f.episode_key
    WHERE d.full_date BETWEEN '2026-08-03' AND '2026-10-25'      -- Monday..Sunday, 12 full weeks
    GROUP BY e.show_language, d.iso_week
)
SELECT show_language, iso_week, listening_hours,
       ROUND(AVG(listening_hours) OVER (PARTITION BY show_language ORDER BY iso_week
                                        ROWS BETWEEN 2 PRECEDING AND CURRENT ROW), 1) AS moving_avg_3wk,
       ROUND(listening_hours - LAG(listening_hours) OVER (PARTITION BY show_language ORDER BY iso_week), 1)
                                                                                      AS change_vs_prev_week
FROM weekly
ORDER BY show_language, iso_week;

-- =====================================================================================
-- OPT  Query profiling and optimization
--      Profile every query with EXPLAIN ANALYZE (run each twice, keep the second run);
--      the most expensive one is optimized below with an index and profiled again.
-- =====================================================================================
-- OPT-0  Check which indexes already exist on the fact table
SELECT index_name, GROUP_CONCAT(column_name ORDER BY seq_in_index) AS columns_in_index
FROM information_schema.statistics
WHERE table_schema = 'podpulse_dw' AND table_name = 'fact_listening_session'
GROUP BY index_name;

-- OPT-1  Baseline. Profiling W1-W5 with EXPLAIN ANALYZE showed W2 is the most expensive: about
--        21,800 fact-bridge rows are joined and grouped in a temporary table, and the fact table is
--        read in full two more times for the overall total. Run this TWICE, keep the second output.
EXPLAIN ANALYZE
SELECT
    c.top_category,
    ROUND(SUM(f.listened_seconds * b.allocation_weight) / 3600, 1)          AS listening_hours,
    ROUND(SUM(f.listened_seconds * b.allocation_weight)
          / (SELECT SUM(listened_seconds) FROM fact_listening_session), 3)    AS share_of_listening,
    c.live_api_supply_share                                                  AS share_of_new_episodes,
    ROUND(SUM(f.listened_seconds * b.allocation_weight)
          / (SELECT SUM(listened_seconds) FROM fact_listening_session)
          - c.live_api_supply_share, 3)                                      AS demand_minus_supply
FROM fact_listening_session f
JOIN bridge_episode_category b ON b.episode_key = f.episode_key
JOIN dim_category c            ON c.category_key = b.category_key
GROUP BY c.top_category, c.live_api_supply_share
ORDER BY demand_minus_supply DESC;

-- OPT-2  Hypothesis: W2 needs only two columns of the fact table (episode_key to join the bridge,
--        listened_seconds to sum), but without a suitable index MySQL reads every full fact row
--        (a table scan, or fk_fact_episode lookups followed by row reads). A composite index on
--        (episode_key, listened_seconds) contains both columns, so the join can be answered from the
--        index alone ("covering index") and the two SUM() sub-queries can scan this narrower index.
CREATE INDEX idx_fact_episode_listened ON fact_listening_session (episode_key, listened_seconds);

-- OPT-3  Confirm the index exists (re-run OPT-0): idx_fact_episode_listened should now be listed.

-- OPT-4  After: profile the same query again (run twice, keep the second output). Compare how
--        the fact table is read ("Table scan on f" / "Index lookup on f" before, "Covering index
--        lookup/scan ... idx_fact_episode_listened" after), the time of the join step, and the total.
EXPLAIN ANALYZE
SELECT
    c.top_category,
    ROUND(SUM(f.listened_seconds * b.allocation_weight) / 3600, 1)          AS listening_hours,
    ROUND(SUM(f.listened_seconds * b.allocation_weight)
          / (SELECT SUM(listened_seconds) FROM fact_listening_session), 3)    AS share_of_listening,
    c.live_api_supply_share                                                  AS share_of_new_episodes,
    ROUND(SUM(f.listened_seconds * b.allocation_weight)
          / (SELECT SUM(listened_seconds) FROM fact_listening_session)
          - c.live_api_supply_share, 3)                                      AS demand_minus_supply
FROM fact_listening_session f
JOIN bridge_episode_category b ON b.episode_key = f.episode_key
JOIN dim_category c            ON c.category_key = b.category_key
GROUP BY c.top_category, c.live_api_supply_share
ORDER BY demand_minus_supply DESC;

-- =====================================================================================
-- R1-R3  Relational warehouse queries (multi-table JOINs, ROLLUP, time series)
-- =====================================================================================
-- R1  Business question: For every country and plan, how many users, how much monthly
--     subscription revenue and how much listening time are there - with country subtotals and
--     a grand total?  (fact + dim_user, ROLLUP; plan = the plan each user has NOW, is_current = 1;
--     countries with at least 40 users)
WITH user_hours AS (                         -- listening per user across all plan versions
    SELECT u.user_id, SUM(f.listened_seconds) / 3600 AS hours
    FROM fact_listening_session f
    JOIN dim_user u ON u.user_key = f.user_key
    GROUP BY u.user_id
)
SELECT
    IF(GROUPING(cur.user_country), 'ALL COUNTRIES', cur.user_country) AS country,
    IF(GROUPING(cur.plan_name), 'ALL PLANS', cur.plan_name)           AS plan,
    COUNT(*)                                                          AS users,
    SUM(cur.plan_price_usd)                                           AS monthly_revenue_usd,
    ROUND(SUM(COALESCE(h.hours, 0)), 1)                               AS listening_hours,
    ROUND(SUM(COALESCE(h.hours, 0)) / COUNT(*), 2)                    AS hours_per_user
FROM dim_user cur
LEFT JOIN user_hours h ON h.user_id = cur.user_id
WHERE cur.is_current = 1
  AND cur.user_country IN (SELECT user_country FROM dim_user WHERE is_current = 1
                           GROUP BY user_country HAVING COUNT(*) >= 40)
GROUP BY cur.user_country, cur.plan_name WITH ROLLUP;

-- R2  Business question: Which three publishers led listening in each month, and how did
--     their rank move from the previous month?  (fact + 2 dims, window functions RANK and LAG)
WITH monthly AS (
    SELECT d.month_label, e.publisher_name,
           ROUND(SUM(f.listened_seconds) / 3600, 1) AS listening_hours
    FROM fact_listening_session f
    JOIN dim_date d    ON d.date_key = f.date_key
    JOIN dim_episode e ON e.episode_key = f.episode_key
    WHERE d.full_date BETWEEN '2026-08-01' AND '2026-10-28'
    GROUP BY d.month_label, e.publisher_name
), ranked AS (
    SELECT month_label, publisher_name, listening_hours,
           RANK() OVER (PARTITION BY month_label ORDER BY listening_hours DESC) AS rank_in_month
    FROM monthly
), with_prev AS (
    SELECT *, LAG(rank_in_month) OVER (PARTITION BY publisher_name ORDER BY month_label) AS prev_rank
    FROM ranked
)
SELECT month_label, rank_in_month, publisher_name, listening_hours, prev_rank,
       CASE WHEN prev_rank IS NULL THEN 'n/a'
            WHEN prev_rank > rank_in_month THEN CONCAT('up ', prev_rank - rank_in_month)
            WHEN prev_rank < rank_in_month THEN CONCAT('down ', rank_in_month - prev_rank)
            ELSE 'same' END AS movement
FROM with_prev
WHERE rank_in_month <= 3
ORDER BY month_label, rank_in_month;

-- R3  Business question: For each episode length band and category, what share of an episode
--     do listeners hear - per band, per category, and overall?   [GROUPING SETS via ROLLUP x2]
SELECT
    IF(GROUPING(e.duration_band), 'ALL LENGTHS', e.duration_band)  AS duration_band,
    IF(GROUPING(c.top_category), 'ALL CATEGORIES', c.top_category) AS category,
    ROUND(SUM(b.allocation_weight), 0)                             AS weighted_sessions,
    ROUND(SUM(f.listen_ratio * b.allocation_weight) / SUM(b.allocation_weight) * 100, 1) AS avg_pct_heard,
    ROUND(SUM(f.completed_flag * b.allocation_weight) / SUM(b.allocation_weight) * 100, 1) AS completion_pct
FROM fact_listening_session f
JOIN dim_episode e             ON e.episode_key = f.episode_key
JOIN bridge_episode_category b ON b.episode_key = f.episode_key
JOIN dim_category c            ON c.category_key = b.category_key
GROUP BY e.duration_band, c.top_category WITH ROLLUP
HAVING GROUPING(c.top_category) = 1 OR c.top_category IN ('True Crime', 'Comedy', 'Technology')
ORDER BY GROUPING(e.duration_band), e.duration_band, GROUPING(c.top_category), c.top_category;
