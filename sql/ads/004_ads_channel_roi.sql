-- ADS：渠道 ROI。把「转化率」翻译成「钱」——老板只听得懂这个。
--
-- 成本口径：每注册成本（cost_per_signup），与样本规模无关。
-- 换真实投放数据时只需改 cost CTE 里的数字，下游全部自动重算。
-- 商业假设：毛利率 80%（对应 Growth 档），月流失 5%。
-- LTV = ARPPU × 毛利率 ÷ 月流失率。这三条假设写进 baseline.md，改口径必须同步改这里。
DROP TABLE IF EXISTS ads.ads_channel_roi;

CREATE TABLE ads.ads_channel_roi AS
WITH cost AS (
    SELECT * FROM (VALUES
        ('ads',         60.0),
        ('content',      8.0),
        ('community',   12.0),
        ('referral',    40.0),
        ('organic',      0.0)
    ) AS t(channel, cost_per_signup)
),
rev AS (
    SELECT
        channel,
        coalesce(sum(amount) FILTER (WHERE event_name = 'purchase'), 0) AS gross_revenue,
        coalesce(sum(amount) FILTER (WHERE event_name = 'refund'), 0)   AS refund_amount
    FROM dwd.dwd_event_detail
    GROUP BY channel
),
base AS (
    SELECT
        f.channel,
        f.signup_users,
        f.trial_users,
        f.paid_users,
        coalesce(r.gross_revenue, 0) - coalesce(r.refund_amount, 0) AS net_revenue,
        f.signup_users * coalesce(c.cost_per_signup, 0)             AS spend
    FROM ads.ads_funnel f
    LEFT JOIN rev  r USING (channel)
    LEFT JOIN cost c USING (channel)
),
m AS (
    SELECT
        *,
        net_revenue / nullif(paid_users, 0)     AS arppu,
        spend       / nullif(paid_users, 0)     AS cac,
        (net_revenue / nullif(paid_users, 0)) * 0.8 / 0.05 AS ltv
    FROM base
)
SELECT
    channel,
    signup_users,
    paid_users,
    round(spend)                                        AS spend,
    round(net_revenue)                                  AS net_revenue,
    round(arppu)                                        AS arppu,
    round(cac)                                          AS cac,
    round(ltv)                                          AS ltv,
    round(ltv / nullif(cac, 0), 2)                      AS ltv_cac,
    round(cac / nullif(arppu * 0.8, 0), 1)              AS payback_months,
    round(100.0 * net_revenue / nullif(spend, 0), 1)    AS roi_pct
FROM m
ORDER BY ltv_cac DESC NULLS LAST;

COMMENT ON TABLE ads.ads_channel_roi IS
    '渠道 ROI：LTV/CAC 与回收期。假设毛利率 80%、月流失 5%，见 baseline.md';