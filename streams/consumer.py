"""流式消费：把 ods_events 当作 Kafka topic，按事件时间做 1 分钟滚动窗口。

为什么要自己写一遍而不是直接上 Flink：
本地 Docker 拉镜像不稳定，但流式处理的四个核心概念——位点、水位线、
窗口关闭、迟到事件——用 150 行就能讲透，且能真跑出数字。Flink 版本
（streams/sql/01_minute_pay.sql）保留作为对照，语义一一对应。

用法：
    python -m streams.consumer                 # 从头回放到最新，尽快跑完
    python -m streams.consumer --speed 2000    # 按事件时间 2000 倍速回放
    python -m streams.consumer --reset         # 清空位点重跑
    python -m streams.consumer --verify        # 与离线批处理结果对账

设计要点：
1. 位点持久化：stream.consumer_offset 存 last_id，重启断点续传，等价 Kafka committed offset
2. 水位线：watermark = 见过的最晚事件时间 - 5s，窗口在 watermark 越过窗口结尾时关闭
3. 迟到处理：ts 已低于水位线且窗口已关闭的事件记入 stream.late_events，不静默丢弃
4. 幂等写入：窗口结果 UPSERT 累加，重复回放不会把数字放大
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timedelta, timezone

import psycopg

CONSUMER = "gl-minute-pay"
WINDOW_SEC = 60
ALLOWED_LATENESS_SEC = 5
BATCH = 5000
COMMIT_EVERY = 20000


def dsn() -> str:
    return os.getenv(
        "DATABASE_URL", "postgresql://postgres:gl@localhost:5432/growthlens"
    )


class MinuteAggregator:
    """1 分钟滚动窗口 + 事件时间水位线。"""

    def __init__(self, lateness_sec: int = ALLOWED_LATENESS_SEC) -> None:
        self.lateness = timedelta(seconds=lateness_sec)
        self.state: dict[tuple[datetime, str], list] = {}   # (w_start, plan) -> [cnt, gmv]
        self.closed: set[tuple[datetime, str]] = set()
        self.max_ts: datetime | None = None
        self.late: list[tuple[str, datetime, datetime, int]] = []

    @property
    def watermark(self) -> datetime | None:
        return None if self.max_ts is None else self.max_ts - self.lateness

    def add(self, event_id: str, ts: datetime, plan: str, amount: float) -> None:
        w_start = ts.replace(second=0, microsecond=0)
        key = (w_start, plan)
        wm = self.watermark

        # 迟到：水位线已越过窗口结尾，且该窗口已经吐出去了
        if wm is not None and ts < wm and key in self.closed:
            lag = int((wm - ts).total_seconds())
            self.late.append((event_id, ts, wm, lag))
            return

        slot = self.state.setdefault(key, [0, 0.0])
        slot[0] += 1
        slot[1] += amount

        if self.max_ts is None or ts > self.max_ts:
            self.max_ts = ts

    def ready_windows(self) -> list[tuple[datetime, str, int, float]]:
        wm = self.watermark
        if wm is None:
            return []
        out = []
        for key in list(self.state):
            w_start, plan = key
            if w_start + timedelta(seconds=WINDOW_SEC) <= wm:
                cnt, gmv = self.state.pop(key)
                self.closed.add(key)
                out.append((w_start, plan, cnt, gmv))
        return out

    def drain(self) -> list[tuple[datetime, str, int, float]]:
        out = [(w[0], w[1], v[0], v[1]) for w, v in self.state.items()]
        self.state.clear()
        return out


def ensure_offset(conn) -> int:
    conn.execute(
        "INSERT INTO stream.consumer_offset (consumer, last_id) VALUES (%s, 0) "
        "ON CONFLICT (consumer) DO NOTHING",
        (CONSUMER,),
    )
    row = conn.execute(
        "SELECT last_id FROM stream.consumer_offset WHERE consumer = %s", (CONSUMER,)
    ).fetchone()
    return row[0]


def save_offset(conn, last_id: int) -> None:
    conn.execute(
        "UPDATE stream.consumer_offset SET last_id = %s, updated_at = now() "
        "WHERE consumer = %s",
        (last_id, CONSUMER),
    )


def write_windows(conn, rows: list[tuple]) -> None:
    if not rows:
        return
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO ads.ads_rt_minute_pay (w_start, plan, pay_cnt, gmv)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (w_start, plan) DO UPDATE
               SET pay_cnt = ads.ads_rt_minute_pay.pay_cnt + EXCLUDED.pay_cnt,
                   gmv     = ads.ads_rt_minute_pay.gmv     + EXCLUDED.gmv,
                   updated_at = now()
            """,
            rows,
        )


def write_late(conn, rows: list[tuple]) -> None:
    if not rows:
        return
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO stream.late_events (event_id, event_ts, watermark, lag_sec)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (event_id) DO NOTHING
            """,
            rows,
        )


def verify(conn) -> None:
    """流批对账：实时聚合的总额必须等于离线口径。"""
    rt = conn.execute(
        "SELECT count(*), coalesce(sum(pay_cnt), 0), coalesce(sum(gmv), 0) "
        "FROM ads.ads_rt_minute_pay"
    ).fetchone()
    batch = conn.execute(
        "SELECT count(*), coalesce(sum(amount), 0) FROM dwd.dwd_event_detail "
        "WHERE event_name = 'purchase'"
    ).fetchone()
    late = conn.execute("SELECT count(*) FROM stream.late_events").fetchone()[0]

    print("\n--- 流批对账 ---")
    print(f"实时：{rt[0]:,} 个窗口  {rt[1]:,} 笔支付  GMV {float(rt[2]):,.0f}")
    print(f"离线：{batch[0]:,} 笔支付  GMV {float(batch[1]):,.0f}")
    print(f"迟到丢弃：{late:,} 条")
    diff = abs(int(rt[1]) - int(batch[0]))
    print("结论：" + ("一致 ✅" if diff == 0 else f"差 {diff:,} 笔 ❌"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--speed", type=float, default=0,
                    help="按事件时间回放倍速；0 表示不等，尽快跑完")
    ap.add_argument("--reset", action="store_true", help="清空位点、结果与迟到台账")
    ap.add_argument("--verify", action="store_true", help="跑完后与离线结果对账")
    ap.add_argument("--limit", type=int, default=0, help="最多处理多少条，0 为不限")
    args = ap.parse_args()

    with psycopg.connect(dsn()) as conn:
        if args.reset:
            conn.execute("TRUNCATE ads.ads_rt_minute_pay")
            conn.execute("TRUNCATE stream.late_events")
            conn.execute("DELETE FROM stream.consumer_offset WHERE consumer = %s",
                         (CONSUMER,))
            conn.commit()

        offset = ensure_offset(conn)
        conn.commit()

        agg = MinuteAggregator()
        processed = 0
        t_start = time.time()
        prev_ts = None
        pending_commit = 0

        while True:
            rows = conn.execute(
                "SELECT id, payload->>'event_id', (payload->>'ts')::timestamptz, "
                "       payload->>'event_name', payload->>'plan', "
                "       coalesce((payload->'props'->>'amount')::numeric, 0) "
                "FROM ods.ods_events WHERE id > %s ORDER BY id LIMIT %s",
                (offset, BATCH),
            ).fetchall()

            if not rows:
                break

            for rid, eid, ts, name, plan, amount in rows:
                if name == "purchase":
                    if args.speed and prev_ts is not None:
                        gap = (ts - prev_ts).total_seconds()
                        if gap > 0:
                            time.sleep(min(gap / args.speed, 0.2))
                    agg.add(eid, ts, plan or "unknown", float(amount))
                    prev_ts = ts

                offset = rid
                processed += 1

                flushed = agg.ready_windows()
                if flushed:
                    write_windows(conn, flushed)
                    if agg.late:
                        write_late(conn, agg.late)
                        agg.late.clear()

                if processed >= args.limit > 0:
                    break

            pending_commit += len(rows)
            if pending_commit >= COMMIT_EVERY:
                write_windows(conn, agg.ready_windows())
                write_late(conn, agg.late)
                agg.late.clear()
                save_offset(conn, offset)
                conn.commit()
                pending_commit = 0

            if args.limit and processed >= args.limit:
                break

        # 收尾：灌完剩余窗口，落位点
        write_windows(conn, agg.ready_windows())
        write_windows(conn, agg.drain())
        write_late(conn, agg.late)
        save_offset(conn, offset)
        conn.commit()

        elapsed = time.time() - t_start
        print(f"处理 {processed:,} 条事件，用时 {elapsed:.1f}s，"
              f"{processed / max(elapsed, 1e-6):,.0f} 条/秒")
        print(f"水位线停在 {agg.max_ts}，关闭窗口 "
              f"{conn.execute('SELECT count(*) FROM ads.ads_rt_minute_pay').fetchone()[0]:,} 个")

        if args.verify:
            verify(conn)


if __name__ == "__main__":
    main()