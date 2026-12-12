-- 流式链路所需的表：消费位点、实时聚合结果、迟到事件台账。
-- 与 Flink 版本的对应关系见 docs/03-stream-vs-flink.md。

CREATE SCHEMA IF NOT EXISTS stream;

-- 消费位点：等价于 Kafka consumer group 的 committed offset。
-- 进程重启后从 last_id 继续，不重复不丢。
CREATE TABLE IF NOT EXISTS stream.consumer_offset (
    consumer    text        PRIMARY KEY,
    last_id     bigint      NOT NULL DEFAULT 0,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- 分钟级付费聚合（与 Flink sink_minute_pay 同构）。
-- 用 UPSERT 累加，窗口迟到修正时也能正确合并。
CREATE TABLE IF NOT EXISTS ads.ads_rt_minute_pay (
    w_start  timestamptz    NOT NULL,
    plan     text           NOT NULL,
    pay_cnt  bigint         NOT NULL,
    gmv      numeric(14, 2) NOT NULL,
    updated_at timestamptz  NOT NULL DEFAULT now(),
    PRIMARY KEY (w_start, plan)
);

-- 迟到事件台账：被水位线挡掉的事件单独记账，而不是静默丢弃。
-- 生产中这张表就是「要不要调大 allowed lateness」的决策依据。
CREATE TABLE IF NOT EXISTS stream.late_events (
    event_id     text        PRIMARY KEY,
    event_ts     timestamptz NOT NULL,
    watermark    timestamptz NOT NULL,
    lag_sec      integer     NOT NULL,
    detected_at  timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE stream.consumer_offset IS '流式消费位点，等于 Kafka 的 committed offset';
COMMENT ON TABLE ads.ads_rt_minute_pay IS '实时分钟级付费聚合；窗口关闭后写入，迟到事件可修正';
COMMENT ON TABLE stream.late_events IS '被水位线挡掉的迟到事件，用于观测乱序程度';