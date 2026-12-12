"""基线快照：把关键指标导成 docs/baseline.md。

用法：
    python -m scripts.snapshot_baseline

为什么要有这个文件：任何口径改动（造数参数、去重规则、流失定义）之后，
拿新的快照和旧的对比，才知道数字变了是「修了 bug」还是「改了口径」。
第 6 周给客户交付时，这也是「你的数字可复现」的证据。
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import psycopg

OUT = Path("docs/baseline.md")

QUERIES: list[tuple[str, str, str]] = [
    (
        "渠道漏斗",
        "五步转化，paid_users 只统计真实付费用户",
        """
        SELECT channel, signup_users, trial_users, activated_users,
               paid_users, round(trial_to_paid * 100, 2) AS trial_to_paid_pct
        FROM ads.ads_funnel ORDER BY trial_to_paid DESC
        """,
    ),
    (
        "渠道 ROI",
        "成本为每注册成本假设，毛利率 80%、月流失 5%",
        """
        SELECT channel, signup_users, paid_users, spend, net_revenue,
               arppu, cac, ltv, round(ltv_cac, 2) AS ltv_cac,
               payback_months, roi_pct
        FROM ads.ads_channel_roi ORDER BY ltv_cac DESC NULLS LAST
        """,
    ),
    (
        "席位扩张",
        "按账号邀请人数分桶，验证「邀请越多留存越好」",
        """
        SELECT * FROM ads.ads_seat_expansion ORDER BY invite_bucket
        """,
    ),
    (
        "客户健康分布",
        "付费账号；70 分以上为 healthy，等第 4 周用流失客户回测后再校门槛",
        """
        SELECT health_band, count(*) AS accounts,
               round(avg(health_score)) AS avg_score
        FROM ads.ads_account_health
        WHERE is_paid GROUP BY health_band ORDER BY accounts DESC
        """,
    ),
]


def dsn() -> str:
    return os.getenv(
        "DATABASE_URL", "postgresql://postgres:gl@localhost:5432/growthlens"
    )


def md_table(cols: list[str], rows: list[tuple]) -> str:
    head = "| " + " | ".join(cols) + " |"
    sep = "|" + "|".join(["---"] * len(cols)) + "|"
    body = [
        "| " + " | ".join("" if v is None else str(v) for v in rec) + " |"
        for rec in rows
    ]
    return "\n".join([head, sep, *body])


def main() -> None:
    with psycopg.connect(dsn()) as conn:
        def fetch(sql: str) -> tuple[list[str], list[tuple]]:
            cur = conn.execute(sql)
            cols = [d.name for d in cur.description]
            return cols, cur.fetchall()

        o_cols, o_rows = fetch("""
            SELECT count(*) AS events,
                   count(DISTINCT regexp_replace(user_id, '_m[0-9]+$', '')) AS accounts,
                   count(DISTINCT user_id) AS user_ids,
                   min(ts)::date AS first_day,
                   max(ts)::date AS last_day
            FROM dwd.dwd_event_detail
        """)

        parts = [
            "# GrowthLens 数据基线",
            "",
            f"生成时间：{datetime.now():%Y-%m-%d %H:%M}",
            "",
            "## 数据概览",
            "",
            md_table(o_cols, o_rows),
            "",
            "> accounts 是账号数，user_ids 比它多出来的是 ToB 席位：付费账号邀请的成员"
            "各有独立 user_id（`u_0000123_m1`）。按账号算 30 万、按登录身份算 31 万，"
            "两个数字都对，对外报注册用户时用 accounts，算活跃率时用 user_ids，别混用。",
            "",
            "> 换口径或改造数逻辑后重跑本脚本，用 diff 对比数字变化，判断是修 bug 还是口径漂移。",
            "",
        ]

        for title, note, sql in QUERIES:
            cols, rows = fetch(sql)
            parts += [f"## {title}", "", f"*{note}*", "", md_table(cols, rows), ""]

        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text("\n".join(parts), encoding="utf-8")
        print(f"written: {OUT}")


if __name__ == "__main__":
    main()