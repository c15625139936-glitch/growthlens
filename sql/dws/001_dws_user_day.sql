-- DWS：用户日粒度宽表。下游看板、健康分、流失预警都从这里取数。
DROP TABLE IF EXISTS dws.dws_user_day;

CREATE TABLE dws.dws_user_day AS
SELECT
    user_id,
    account_id,
    product_id,
    channel,
    plan,
    ts::date                                     AS d,
    count(*) FILTER (WHERE event_name = 'feature_use')  AS use_cnt,
    count(DISTINCT feature_key)                  AS feature_cnt,
    count(*) FILTER (WHERE event_name = 'quota_hit')    AS quota_hit_cnt,
    max(quota_pct)                               AS max_quota_pct,
    max(amount) FILTER (WHERE event_name = 'purchase')  AS pay_amount
FROM dwd.dwd_event_detail
GROUP BY 1, 2, 3, 4, 5, 6;

CREATE INDEX IF NOT EXISTS idx_dws_user_day ON dws.dws_user_day (d, user_id);

COMMENT ON TABLE dws.dws_user_day IS '用户日粒度：使用次数、功能覆盖、配额命中、当日付费额';