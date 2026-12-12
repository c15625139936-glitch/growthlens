-- ADS：健康分阈值回测。回答「70 分才算健康」这个门槛是不是拍脑袋定的。
--
-- 方法：把 s_alive（是否已流失）从分数里剔掉，只用四个行为信号做「预测分」，
-- 再拿已流失客户当标签，扫描不同阈值下的召回率与精确率。
-- 剔除 s_alive 是为了避免循环论证——不能一边用「已经流失」参与打分，
-- 一边又用这个分数去证明「能预测流失」。
DROP TABLE IF EXISTS ads.ads_health_threshold_curve;

CREATE TABLE ads.ads_health_threshold_curve AS
WITH base AS (
    SELECT
        account_id,
        (s_active + s_feature + s_quota + s_pressure)::numeric AS score4,
        (health_band = 'churned')                             AS is_churn
    FROM ads.ads_account_health
    WHERE is_paid
),
th AS (
    SELECT generate_series(30, 95, 5) AS t
),
calc AS (
    SELECT
        th.t,
        count(*)                                          AS accounts,
        count(*) FILTER (WHERE base.is_churn)              AS churners,
        count(*) FILTER (WHERE base.is_churn AND base.score4 < th.t)     AS tp,
        count(*) FILTER (WHERE NOT base.is_churn AND base.score4 < th.t) AS fp
    FROM th CROSS JOIN base
    GROUP BY th.t
)
SELECT
    t                                                          AS threshold,
    accounts,
    churners,
    tp                                                         AS caught_churners,
    fp                                                         AS false_alarms,
    round(100.0 * tp / nullif(churners, 0), 1)                 AS recall_pct,
    round(100.0 * tp / nullif(tp + fp, 0), 1)                  AS precision_pct,
    round(
        2.0 * tp / nullif(2 * tp + fp + (churners - tp), 0) * 100, 1
    )                                                          AS f1_pct
FROM calc
ORDER BY t;

COMMENT ON TABLE ads.ads_health_threshold_curve IS
    '健康分阈值回测：score4 为剔除「是否已流失」后的预测分，用于选 healthy/risk 门槛';