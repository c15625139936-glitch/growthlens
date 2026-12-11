-- ADS：客户健康分与流失风险。分数必须可解释，不做黑箱。
-- 五个输入项各占权重，回测后再校准。
DROP TABLE IF EXISTS ads.ads_account_health;

CREATE TABLE ads.ads_account_health AS
WITH base AS (
    SELECT
        account_id,
        max(plan)                                        AS plan,
        max(channel)                                     AS channel,
        max(ts)                                          AS last_active,
        count(DISTINCT ts::date)
          FILTER (WHERE ts > now() - interval '7 days')   AS active_days_7d,
        count(DISTINCT feature_key)
          FILTER (WHERE ts > now() - interval '30 days')  AS feature_cnt_30d,
        max(quota_pct)                                   AS max_quota_pct,
        count(*) FILTER (WHERE event_name = 'quota_hit')  AS quota_hit_cnt,
        count(*) FILTER (WHERE event_name = 'cancel')     AS cancel_cnt,
        count(*) FILTER (WHERE event_name = 'purchase')   AS pay_cnt
    FROM dwd.dwd_event_detail
    GROUP BY 1
),
scored AS (
    SELECT *,
        least(40, active_days_7d * 6)                     AS s_active,
        least(20, feature_cnt_30d * 5)                    AS s_feature,
        least(15, round(max_quota_pct * 15))              AS s_quota,
        least(15, quota_hit_cnt * 2)                      AS s_pressure,
        case when cancel_cnt > 0 then 0 else 10 end       AS s_alive
    FROM base
)
SELECT
    account_id, plan, channel, last_active,
    active_days_7d, feature_cnt_30d, max_quota_pct, quota_hit_cnt,
    s_active, s_feature, s_quota, s_pressure, s_alive,
    s_active + s_feature + s_quota + s_pressure + s_alive AS health_score,
    case
        when cancel_cnt > 0 then 'churned'
        when s_active + s_feature + s_quota + s_pressure + s_alive >= 70 then 'healthy'
        when s_active + s_feature + s_quota + s_pressure + s_alive >= 40 then 'watch'
        else 'risk'
    end AS health_band
FROM scored;

COMMENT ON TABLE ads.ads_account_health IS '客户健康分 0-100，五项加权，可解释；risk 段即流失预警名单';