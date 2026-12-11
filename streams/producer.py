"""事件回放器：把历史事件按倍速打进 Kafka，用于压测与窗口逻辑验证。

用法：
    python -m streams.producer --speed 100 --limit 200000
"""
from __future__ import annotations

import argparse
import json
import os
import time

import psycopg
from kafka import KafkaProducer


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--speed", type=float, default=100.0, help="倍速，100 表示 100x")
    ap.add_argument("--limit", type=int, default=200000)
    args = ap.parse_args()

    dsn = os.getenv("DATABASE_URL", "postgresql://postgres:gl@localhost:5432/growthlens")
    producer = KafkaProducer(
        bootstrap_servers=os.getenv("KAFKA_BOOTSTRAP", "localhost:9092").split(","),
        value_serializer=lambda v: json.dumps(v, ensure_ascii=False).encode(),
        linger_ms=20,
        acks=1,
    )
    topic = os.getenv("KAFKA_TOPIC", "gl.events.v1")

    with psycopg.connect(dsn) as conn:
        rows = conn.execute(
            "SELECT payload FROM ods.ods_events ORDER BY ingested_at LIMIT %s",
            (args.limit,),
        ).fetchall()

    print(f"replaying {len(rows):,} events to {topic} at {args.speed}x")
    t_prev = None
    t_start = time.time()
    for i, (payload,) in enumerate(rows, 1):
        ts = time.time()
        if t_prev is not None:
            # 按原始时间差除以倍速节流；超过 1 秒的间隔压到 1 秒
            gap = min((ts - t_prev), 1.0)
            time.sleep(gap / args.speed)
        producer.send(topic, value=payload)
        t_prev = ts
        if i % 10000 == 0:
            print(f"  {i:,} sent  {i / (time.time() - t_start):.0f}/s")
    producer.flush()
    print(f"done in {time.time() - t_start:.1f}s")


if __name__ == "__main__":
    main()