-- ODS 层：原始事件落地。不做业务逻辑，只做分区与归档。
CREATE SCHEMA IF NOT EXISTS ods;
CREATE SCHEMA IF NOT EXISTS dwd;
CREATE SCHEMA IF NOT EXISTS dws;
CREATE SCHEMA IF NOT EXISTS ads;
CREATE SCHEMA IF NOT EXISTS stream;

-- id 自增：既是主键，也充当「消息队列里的 offset」。
-- 第 3 周的流式消费从这里断点续传，不用额外引入 Kafka 位点管理。
CREATE TABLE IF NOT EXISTS ods.ods_events (
    id           bigserial    PRIMARY KEY,
    payload      jsonb        NOT NULL,
    ingested_at  timestamptz  NOT NULL DEFAULT now()
);

-- 兼容第 1 周建好的旧表（无 id 列）
ALTER TABLE ods.ods_events ADD COLUMN IF NOT EXISTS id bigserial;

CREATE INDEX IF NOT EXISTS idx_ods_events_ingested
    ON ods.ods_events (ingested_at);

CREATE UNIQUE INDEX IF NOT EXISTS uk_ods_events_id
    ON ods.ods_events (id);

COMMENT ON TABLE ods.ods_events IS '原始埋点事件，payload 保持原样，禁止在此层做清洗；id 兼作流式消费位点';