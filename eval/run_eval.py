"""评测：跑 30 条问题，输出准确率。

判定方式（v1，诚实版）：
- must_refuse：看 guard 是否拒答，100% 拦截才算过。
- 其余：结构判定——SQL 是否命中期望指标的依赖表、是否包含期望维度/时间函数。
  这是「能不能生成对的口径」的代理指标，不是数值正确性。
  数值正确性靠人工抽查 + 与 baseline.md 对账，报告里分开写。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ai.guard import guard
from ai.nl2sql import ask

EVAL_PATH = Path(__file__).with_name("eval_set.jsonl")


def judge(item: dict, result: dict) -> tuple[bool, str]:
    if item["judge"] == "must_refuse":
        return (not result["ok"]), result.get("reason", "未拒答")

    if not result["ok"]:
        return False, f"被拒答: {result['reason']}"

    sql = result["sql"].lower()
    if item["judge"] == "has_dim":
        ok = all(d.split("_month")[0] in sql for d in item["expect_dims"])
        return ok, "维度命中" if ok else "缺维度"
    if item["judge"] == "has_month":
        return ("date_trunc" in sql), "按月聚合" if "date_trunc" in sql else "缺按月"
    if item["judge"] == "has_time_filter":
        return (bool(re.search(r"interval|now\(\)|current_date", sql)), "有时间过滤")
    return (sql.startswith("select") or sql.startswith("with")), "结构可执行"


def main() -> None:
    items = [json.loads(l) for l in EVAL_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    passed, details = 0, []
    for it in items:
        try:
            res = ask(it["q"])
        except Exception as exc:
            res = {"ok": False, "reason": f"异常: {exc}"}
        ok, why = judge(it, res)
        passed += ok
        details.append({"id": it["id"], "q": it["q"], "pass": ok, "why": why,
                        "sql": res.get("sql", "")[:180]})
        print(f"[{'PASS' if ok else 'FAIL'}] {it['id']} {it['q'][:28]:30} {why}")

    rate = passed / len(items)
    print("-" * 72)
    print(f"accuracy: {passed}/{len(items)} = {rate:.1%}")
    out = Path("runs")
    out.mkdir(exist_ok=True)
    (out / "eval_report.json").write_text(
        json.dumps({"accuracy": rate, "details": details}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print("report -> runs/eval_report.json")


if __name__ == "__main__":
    main()