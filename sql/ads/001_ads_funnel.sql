-- ADS：五步漏斗，按渠道拆。这是第一个能拿去和客户对话的数字。
DROP TABLE IF EXISTS ads.ads_funnel;

CREATE TABLE ads.ads_funnel AS
WITH f AS (
    SELECT
        user_id,
        channel,
        min(ts) FILTER (WHERE event_name = 'signup')      AS t_signup,
        min(ts) FILTER (WHERE event_name = 'trial_start') AS t_trial,
        min(ts) FILTER (WHERE event_name = 'activation')  AS t_act,
        min(ts) FILTER (WHERE event_name = 'checkout_start') AS t_checkout,
        min(ts) FILTER (WHERE event_name = 'purchase')    AS t_pay
    FROM dwd.dwd_event_detail
    GROUP BY 1, 2
)
SELECT
    channel,
    count(t_signup)                                       AS signup_users,  -- 只算真注册，排除被邀请进团队的成员
    count(t_trial)                                        AS trial_users,
    count(t_act)                                          AS activated_users,
    count(t_checkout)                                     AS checkout_users,
    count(t_pay)                                          AS paid_users,
    round(count(t_trial)::numeric    / nullif(count(t_signup), 0), 4) AS signup_to_trial,
    round(count(t_act)::numeric      / nullif(count(t_trial), 0), 4)  AS trial_to_activation,
    round(count(t_checkout)::numeric / nullif(count(t_act), 0), 4)    AS activation_to_checkout,
    round(count(t_pay)::numeric      / nullif(count(t_trial), 0), 4)  AS trial_to_paid
FROM f
GROUP BY channel
ORDER BY trial_to_paid DESC;

COMMENT ON TABLE ads.ads_funnel IS '渠道维度五步漏斗；trial_to_paid 为北极星拆解指标';