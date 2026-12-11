-- ODS 层：原始事件落地。不做业务逻辑，只做分区与归档。
CREATE SCHEMA IF NOT EXISTS ods;
CREATE SCHEMA IF NOT EXISTS dwd;
CREATE SCHEMA IF NOT EXISTS dws;
CREATE SCHEMA IF NOT EXISTS ads;

CREATE TABLE IF NOT EXISTS ods.ods_events (
    payload      jsonb        NOT NULL,
    ingested_at  timestamptz  NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ods_events_ingested
    ON ods.ods_events (ingested_at);

COMMENT ON TABLE ods.ods_events IS '原始埋点事件，payload 保持原样，禁止在此层做清洗';