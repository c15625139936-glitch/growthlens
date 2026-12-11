-- Flink SQL：分钟级付费聚合（本地 flink-sql-client 提交，线上对应 Oceanus）
-- 提交：make stream-sql
-- 依赖：把 flink-sql-connector-kafka-3.1.0-1.18.jar 放进 streams/jars/

CREATE TABLE src_events (
  event_id   STRING,
  event_name STRING,
  ts         TIMESTAMP(3),
  user_id    STRING,
  plan       STRING,
  amount     DOUBLE,
  WATERMARK FOR ts AS ts - INTERVAL '5' SECOND
) WITH (
  'connector' = 'kafka',
  'topic' = 'gl.events.v1',
  'properties.bootstrap.servers' = 'redpanda:29092',
  'properties.group.id' = 'gl-minute-pay',
  'scan.startup.mode' = 'earliest-offset',
  'format' = 'json',
  'json.ignore-parse-errors' = 'true'
);

CREATE TABLE sink_minute_pay (
  w_start TIMESTAMP(3),
  plan    STRING,
  pay_cnt BIGINT,
  gmv     DOUBLE,
  PRIMARY KEY (w_start, plan) NOT ENFORCED
) WITH (
  'connector' = 'jdbc',
  'url' = 'jdbc:postgresql://pg:5432/growthlens',
  'table-name' = 'ads_rt_minute_pay',
  'username' = 'postgres',
  'password' = 'gl',
  'sink.buffer-flush.interval' = '2s'
);

INSERT INTO sink_minute_pay
SELECT
  TUMBLE_START(ts, INTERVAL '1' MINUTE) AS w_start,
  plan,
  COUNT(*)   AS pay_cnt,
  SUM(amount) AS gmv
FROM src_events
WHERE event_name = 'purchase'
GROUP BY TUMBLE(ts, INTERVAL '1' MINUTE), plan;