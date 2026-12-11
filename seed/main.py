"""造数入口：生成事件并 COPY 写入 ods.ods_events。

用法：
    python -m seed.main --users 5000
    python -m seed.main --users 50000 --truncate
"""
from __future__ import annotations

import argparse
import json
import os
import time

import psycopg

from seed.generator import build_all


def dsn() -> str:
    return os.getenv(
        "DATABASE_URL", "postgresql://postgres:gl@localhost:5432/growthlens"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--users", type=int, default=5000)
    ap.add_argument("--truncate", action="store_true", help="先清空 ODS")
    args = ap.parse_args()

    t0 = time.time()
    events = build_all(args.users)
    print(f"generated {len(events):,} events in {time.time() - t0:.1f}s")

    with psycopg.connect(dsn()) as conn:
        if args.truncate:
            conn.execute("TRUNCATE ods.ods_events")
        with conn.cursor().copy(
            "COPY ods.ods_events (payload) FROM STDIN"
        ) as copy:
            for ev in events:
                copy.write_row((json.dumps(ev, ensure_ascii=False),))
        conn.commit()

    with psycopg.connect(dsn()) as conn:
        n = conn.execute("SELECT count(*) FROM ods.ods_events").fetchone()[0]
    print(f"ods.ods_events rows: {n:,}  ({time.time() - t0:.1f}s total)")


if __name__ == "__main__":
    main()