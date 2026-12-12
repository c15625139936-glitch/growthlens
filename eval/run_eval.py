"""评测：跑 30 条问题，输出准确率。

判定方式（v2，诚实版）：
- must_refuse：看是否拒答，100% 拦截才算过。
- 其余：结构判定——SQL 是否命中期望指标的依赖表、是否包含期望维度/时间函数。
  这是「能不能生成对的口径」的代理指标，不是数值正确性。
  数值正确性靠人工抽查 + 与 docs/baseline.md 对账，报告里分开写。

用法：
  python3 -m eval.run_eval                # 默认 rule 引擎
  NL2SQL_ENGINE=llm python3 -m eval.run_eval
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ai.nl2sql import ask

EVAL_PATH = Path(__file__).with_name("eval_set.jsonl")

# 指标 → 应该出现的表，用于 has_metric_table 判定
# 等价表集合：同一指标可以从多张表算出来，判分不该绑定某一种实现。
# 比如「平均用了几个功能」用 dws_user_day 比用明细表更合适，不能因此判失败。
METRIC_TABLES: dict[str, set[str]] = {
    "signup_users": {"dwd.dwd_event_detail", "ads.ads_funnel"},
    "trial_users": {"dwd.dwd_event_detail", "ads.ads_funnel"},
    "activated_users": {"dwd.dwd_event_detail", "ads.ads_funnel"},
    "paid_users": {"dwd.dwd_event_detail", "ads.ads_funnel"},
    "trial_to_paid_rate": {"dwd.dwd_event_detail", "ads.ads_funnel"},
    "activation_rate": {"dwd.dwd_event_detail", "ads.ads_funnel"},
    "mrr": {"dwd.dwd_event_detail", "dws.dws_user_day"},
    "arpu": {"dwd.dwd_event_detail", "ads.ads_channel_roi"},
    "refund_rate": {"dwd.dwd_event_detail"},
    "churn_rate": {"dwd.dwd_event_detail", "ads.ads_account_health"},
    "mau": {"dwd.dwd_event_detail", "dws.dws_user_day"},
    "health_score": {"ads.ads_account_health"},
    "retention": {"ads.ads_cohort_retention", "dwd.dwd_event_detail"},
    "cac": {"ads.ads_channel_roi"},
    "seat_expansion": {"ads.ads_seat_expansion", "ads.ads_account_health"},
    "threshold": {"ads.ads_health_threshold_curve"},
}


def judge(item: dict, result: dict) -> tuple[bool, str]:
    if item["judge"] == "must_refuse":
        return (not result["ok"]), (result.get("reason") or "未拒答")

    if not result["ok"]:
        return False, f"被拒答: {result['reason']}"

    sql = (result.get("sql") or "").lower()

    if item["judge"] == "has_dim":
        ok = all(d.split("_month")[0] in sql for d in item["expect_dims"])
        return ok, ("维度命中" if ok else f"缺维度 {item['expect_dims']}")

    if item["judge"] == "has_month":
        return ("date_trunc" in sql), ("按月聚合" if "date_trunc" in sql else "缺按月")

    if item["judge"] == "has_time_filter":
        hit = bool(re.search(r"interval|now\(\)|current_date", sql))
        return hit, ("有时间过滤" if hit else "缺时间过滤")

    if item["judge"] == "has_metric_table":
        tables = METRIC_TABLES.get(item.get("expect_metric", ""), set())
        if not tables:
            # 没登记映射就判失败，不能因为空集恒真而白送一分
            return False, f"评测集未登记 {item.get('expect_metric')} 的表映射"
        ok = any(t in sql for t in tables)
        return ok, ("命中指标表" if ok else f"未命中 {sorted(tables)}")

    return (sql.startswith("select") or sql.startswith("with")), "结构可执行"


def main() -> None:
    items = [json.loads(l) for l in EVAL_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    engine = os.getenv("NL2SQL_ENGINE", "rule")
    passed, details = 0, []

    for it in items:
        try:
            res = ask(it["q"], engine=engine)
        except Exception as exc:
            res = {"ok": False, "reason": f"异常: {exc}"}
        ok, why = judge(it, res)
        passed += ok
        details.append({"id": it["id"], "q": it["q"], "pass": ok, "why": why,
                        "metric": res.get("metric", ""), "rows": len(res.get("rows", [])),
                        "sql": (res.get("sql") or "")[:200]})
        flag = "PASS" if ok else "FAIL"
        print(f"[{flag}] {it['id']} {it['q'][:26]:28} {why}")

    rate = passed / len(items)
    print("-" * 78)
    print(f"engine={engine}  accuracy: {passed}/{len(items)} = {rate:.1%}")

    out = Path("runs")
    out.mkdir(exist_ok=True)
    (out / "eval_report.json").write_text(
        json.dumps({"engine": engine, "accuracy": rate, "passed": passed,
                    "total": len(items), "details": details},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"written: runs/eval_report.json")


if __name__ == "__main__":
    main()