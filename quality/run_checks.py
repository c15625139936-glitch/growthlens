"""质量巡检：读 rules.yaml 逐条执行，输出日报并在 blocker 失败时退出码 1。

用法：python -m quality.run_checks [--json]
CI 里跑这个，脏数据进不了下游。
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

import psycopg
import yaml

RULES_PATH = Path(__file__).with_name("rules.yaml")


def dsn() -> str:
    return os.getenv(
        "DATABASE_URL", "postgresql://postgres:gl@localhost:5432/growthlens"
    )


def run(rules: list[dict]) -> list[dict]:
    results = []
    with psycopg.connect(dsn()) as conn:
        for r in rules:
            try:
                val = conn.execute(r["sql"]).fetchone()[0]
            except Exception as exc:  # 表不存在等
                results.append({**r, "value": None, "passed": False,
                                "error": str(exc)[:160]})
                continue

            if "expect" in r:
                passed = val == r["expect"]
                target = f"= {r['expect']}"
            else:
                passed = val <= r["expect_max"]
                target = f"<= {r['expect_max']}"
            results.append({**r, "value": val, "target": target, "passed": passed})
    return results


def main() -> None:
    as_json = "--json" in sys.argv
    rules = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))["rules"]
    results = run(rules)

    failed_blocker = [r for r in results if not r["passed"] and r["severity"] == "blocker"]
    failed_warn = [r for r in results if not r["passed"] and r["severity"] == "warn"]

    if as_json:
        print(json.dumps({"ts": datetime.now().isoformat(), "results": results},
                         ensure_ascii=False, indent=2))
    else:
        print(f"quality check @ {datetime.now():%Y-%m-%d %H:%M}  "
              f"({len(results)} rules)")
        print("-" * 72)
        for r in results:
            mark = "PASS" if r["passed"] else ("FAIL" if r["severity"] == "blocker" else "WARN")
            val = r["value"] if r["value"] is not None else r.get("error", "-")
            print(f"[{mark:4}] {r['id']:26} {r['type']:12} value={val} "
                  f"target={r.get('target', r.get('expect'))}")
        print("-" * 72)
        print(f"blocker failed: {len(failed_blocker)}  warn failed: {len(failed_warn)}")

    sys.exit(1 if failed_blocker else 0)


if __name__ == "__main__":
    main()