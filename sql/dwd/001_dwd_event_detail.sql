-- DWD：清洗层。做四件事：按 event_id 去重、统一时间、PII 脱敏、30 分钟静默切会话。
-- 对应认证里的「数据清洗」具体答案，也对应 WeData 里的 ETL 开发。
DROP TABLE IF EXISTS dwd.dwd_event_detail;

CREATE TABLE dwd.dwd_event_detail AS
WITH raw AS (
    SELECT
        payload->>'event_id'              AS event_id,
        payload->>'event_name'            AS event_name,
        (payload->>'ts')::timestamptz     AS ts,
        payload->>'user_id'               AS user_id,
        payload->>'account_id'            AS account_id,
        payload->>'product_id'            AS product_id,
        payload->>'channel'               AS channel,
        payload->>'plan'                  AS plan,
        payload->'props'                  AS props
    FROM ods.ods_events
),
dedup AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY event_id ORDER BY ts) AS rn
    FROM raw
    WHERE event_id IS NOT NULL
      AND user_id IS NOT NULL
),
masked AS (
    SELECT
        event_id, event_name, ts, user_id, account_id, product_id, channel, plan,
        LEFT(md5(coalesce(props->>'email', '')), 16) AS email_hash,
        LEFT(md5(coalesce(props->>'phone', '')), 16) AS phone_hash,
        props - 'email' - 'phone'                     AS props
    FROM dedup
    WHERE rn = 1
),
sess AS (
    SELECT *,
        SUM(is_new) OVER (PARTITION BY user_id ORDER BY ts
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS session_seq
    FROM (
        SELECT *,
            CASE
                WHEN ts - LAG(ts) OVER (PARTITION BY user_id ORDER BY ts)
                     > interval '30 minutes' THEN 1
                WHEN LAG(ts) OVER (PARTITION BY user_id ORDER BY ts) IS NULL THEN 1
                ELSE 0
            END AS is_new
        FROM masked
    ) t
)
SELECT
    event_id, event_name, ts, user_id, account_id, product_id, channel, plan,
    user_id || '#' || session_seq AS session_id,
    email_hash, phone_hash,
    (props->>'feature_key')                       AS feature_key,
    (props->>'quota_pct')::numeric                AS quota_pct,
    (props->>'amount')::numeric                   AS amount,
    (props->>'plan')                              AS pay_plan,
    (props->>'sentiment')                         AS sentiment,
    (props->>'reason')                            AS reason,
    (props->>'country')                           AS country,
    props
FROM sess;

CREATE UNIQUE INDEX IF NOT EXISTS uk_dwd_event ON dwd.dwd_event_detail (event_id);
CREATE INDEX IF NOT EXISTS idx_dwd_user_ts ON dwd.dwd_event_detail (user_id, ts);
CREATE INDEX IF NOT EXISTS idx_dwd_name_ts ON dwd.dwd_event_detail (event_name, ts);

COMMENT ON TABLE dwd.dwd_event_detail IS '清洗后事件明细：去重、脱敏、会话化；下游一切分析以此为准';