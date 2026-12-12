-- ADS：客户健康分与流失风险。分数必须可解释，不做黑箱。
--
-- 关键细节：基准时间用「数据里最晚的事件时间」，不能用 now()。
-- 造数与回放场景下，数据截止日往往早于今天，用 now() 会让近 7 天活跃恒为 0，
-- 所有客户被判成 risk——这是流批链路里最典型的「及时性 vs 正确性」坑。
DROP TABLE IF EXISTS ads.ads_account_health;

CREATE TABLE ads.ads_account_health AS
WITH anchor AS (
    SELECT max(ts) AS ref_ts FROM dwd.dwd_event_detail
),
base AS (
    SELECT
        e.account_id,
        max(e.plan)                                        AS plan,
        max(e.channel)                                     AS channel,
        max(e.ts)                                          AS last_active,
        (a.ref_ts::date - max(e.ts)::date)                  AS days_silent,
        a.ref_ts,
        count(DISTINCT e.ts::date)
          FILTER (WHERE e.ts > a.ref_ts - interval '7 days')  AS active_days_7d,
        count(DISTINCT e.feature_key)
          FILTER (WHERE e.ts > a.ref_ts - interval '30 days') AS feature_cnt_30d,
        max(e.quota_pct)                                   AS max_quota_pct,
        count(*) FILTER (WHERE e.event_name = 'quota_hit')  AS quota_hit_cnt,
        count(*) FILTER (WHERE e.event_name = 'cancel')     AS cancel_cnt,
        count(*) FILTER (WHERE e.event_name = 'purchase')   AS pay_cnt,
        count(*) FILTER (WHERE e.event_name = 'invite_sent') AS invite_cnt
    FROM dwd.dwd_event_detail e
    CROSS JOIN anchor a
    GROUP BY e.account_id, a.ref_ts
),
scored AS (
    SELECT *,
        least(40, active_days_7d * 6)                AS s_active,
        least(20, feature_cnt_30d * 5)               AS s_feature,
        least(15, round(max_quota_pct * 15))         AS s_quota,
        least(15, quota_hit_cnt * 2)                 AS s_pressure,
        case when cancel_cnt > 0 then 0 else 10 end  AS s_alive
    FROM base
)
SELECT
    account_id, plan, channel, last_active, ref_ts,
    days_silent,
    -- 沉默流失：超过 30 天没有任何行为，且从未 cancel。
    -- 这类账号在 health_band 里仍是 risk（分数 25），但它们已经走了，
    -- 打电话过去只会听到「我们早就不用了」。所以单独标出来，
    -- 让「可挽回名单」用它做筛选，而不是靠重新定义 health_band
    -- （改 band 会让 006 阈值回测的流失标签变成「用沉默预测沉默」）。
    days_silent > 30 AS is_silent,
    pay_cnt > 0 AS is_paid,
    active_days_7d, feature_cnt_30d, max_quota_pct, quota_hit_cnt,
    invite_cnt, cancel_cnt,
    s_active, s_feature, s_quota, s_pressure, s_alive,
    s_active + s_feature + s_quota + s_pressure + s_alive AS health_score,
    case
        when cancel_cnt > 0 then 'churned'
        when s_active + s_feature + s_quota + s_pressure + s_alive >= 70 then 'healthy'
        when s_active + s_feature + s_quota + s_pressure + s_alive >= 40 then 'watch'
        else 'risk'
    end AS health_band
FROM scored;

COMMENT ON TABLE ads.ads_account_health IS '客户健康分 0-100，五项加权，可解释；ref_ts 为数据基准日，不是 now()';