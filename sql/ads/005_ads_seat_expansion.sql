-- ADS：席位扩张。ToB 产品的核心增长杠杆不是拉新，是让已有客户多拉人进来。
--
-- 假设：同一账号里邀请的人越多，切换成本越高、留存越好。
-- 这张表是验证该假设的证据表，也是「该不该优先做邀请功能」的决策依据。
DROP TABLE IF EXISTS ads.ads_seat_expansion;

CREATE TABLE ads.ads_seat_expansion AS
WITH acc AS (
    SELECT
        account_id,
        count(DISTINCT user_id)                                     AS member_cnt,
        count(*) FILTER (WHERE event_name = 'invite_sent')           AS invite_cnt,
        coalesce(sum(amount) FILTER (WHERE event_name = 'purchase'), 0)
          - coalesce(sum(amount) FILTER (WHERE event_name = 'refund'), 0) AS net_revenue
    FROM dwd.dwd_event_detail
    WHERE account_id IS NOT NULL
    GROUP BY account_id
),
joined AS (
    SELECT
        a.account_id,
        a.member_cnt,
        a.invite_cnt,
        a.net_revenue,
        h.plan,
        h.health_band,
        h.health_score
    FROM acc a
    JOIN ads.ads_account_health h USING (account_id)
    WHERE h.is_paid
),
bucketed AS (
    SELECT
        CASE
            WHEN invite_cnt = 0  THEN '0'
            WHEN invite_cnt <= 2 THEN '1-2'
            WHEN invite_cnt <= 5 THEN '3-5'
            ELSE '6+'
        END AS invite_bucket,
        member_cnt, health_score, health_band, net_revenue
    FROM joined
)
SELECT
    invite_bucket,
    count(*)                                                       AS accounts,
    round(avg(member_cnt), 1)                                      AS avg_members,
    round(avg(health_score))                                       AS avg_health,
    round(100.0 * count(*) FILTER (WHERE health_band = 'churned')
          / nullif(count(*), 0), 1)                                AS churn_rate_pct,
    round(avg(net_revenue))                                        AS avg_revenue,
    round(sum(net_revenue))                                        AS total_revenue,
    round(100.0 * sum(net_revenue)
          / nullif(sum(sum(net_revenue)) OVER (), 0), 1)            AS revenue_share_pct
FROM bucketed
GROUP BY invite_bucket
ORDER BY invite_bucket;

COMMENT ON TABLE ads.ads_seat_expansion IS
    '席位扩张：按邀请人数分桶，验证「邀请越多留存越好」，用于定价与产品优先级决策';