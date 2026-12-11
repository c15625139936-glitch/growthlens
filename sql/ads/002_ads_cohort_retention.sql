-- ADS：同期群留存。按注册月分群，看第 N 个月还有多少人活跃。
DROP TABLE IF EXISTS ads.ads_cohort_retention;

CREATE TABLE ads.ads_cohort_retention AS
WITH base AS (
    SELECT
        user_id,
        date_trunc('month', min(ts) FILTER (WHERE event_name = 'signup')) AS cohort_month
    FROM dwd.dwd_event_detail
    GROUP BY 1
),
act AS (
    SELECT
        e.user_id,
        b.cohort_month,
        date_trunc('month', e.ts) AS active_month
    FROM dwd.dwd_event_detail e
    JOIN base b USING (user_id)
    WHERE e.event_name IN ('feature_use', 'purchase')
),
agg AS (
    SELECT
        cohort_month,
        (extract(year FROM active_month) - extract(year FROM cohort_month)) * 12
          + (extract(month FROM active_month) - extract(month FROM cohort_month)) AS month_no,
        count(DISTINCT user_id) AS users
    FROM act
    GROUP BY 1, 2
),
size AS (
    SELECT cohort_month, count(*) AS cohort_size FROM base GROUP BY 1
)
SELECT
    a.cohort_month,
    a.month_no,
    a.users,
    s.cohort_size,
    round(a.users::numeric / nullif(s.cohort_size, 0), 4) AS retention
FROM agg a
JOIN size s USING (cohort_month)
WHERE a.month_no >= 0
ORDER BY 1, 2;

COMMENT ON TABLE ads.ads_cohort_retention IS '注册月同期群留存；对角线应单调递减，否则口径有问题';