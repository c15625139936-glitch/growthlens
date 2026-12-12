"""盲测集：只用从未参与调优的题，衡量真实泛化。

为什么单独一个脚本：Makefile 里多行 shell 续行容易被 tab 解析坏，
把逻辑放进 Python，Makefile 只留一行调用。

用法：
    python3 -m eval.run_blind                 # 默认 rule 引擎
    python3 -m eval.run_blind --engine llm    # 大模型引擎
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ai.nl2sql import ask
from eval.run_eval import judge

BLIND = Path(__file__).with_name("eval_set_blind.jsonl")
HOLDOUT = Path(__file__).with_name("eval_set_holdout.jsonl")
VERIFY = Path(__file__).with_name("eval_set_verify.jsonl")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default="rule", choices=["rule", "llm", "auto"])
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--dry", action="store_true", help="只生成 SQL 不执行（无数据库时用）")
    ap.add_argument("--set", default="blind", choices=["blind", "holdout", "verify"],
                    help="blind=盲测 15 条；holdout=留出 20 条（已作废为开发集）；"
                         "verify=验收集 15 条（一次性，只看总分）")
    ap.add_argument("--summary-only", action="store_true",
                    help="只输出总分，不输出逐题——防止看到失败项后再去改代码，把验证集也污染掉")
    args = ap.parse_args()

    src = {"holdout": HOLDOUT, "verify": VERIFY}.get(args.set, BLIND)
    items = [json.loads(l) for l in src.read_text(encoding="utf-8").splitlines() if l.strip()]
    passed = 0

    for it in items:
        res = ask(it["q"], engine=args.engine, execute=not args.dry)
        ok, why = judge(it, res)
        passed += ok
        flag = "PASS" if ok else "FAIL"
        if not args.summary_only:
            print(f"[{flag}] {it['id']} {it['q'][:26]:28} {why}")
        if not ok and args.verbose and not args.summary_only:
            print(f"       reason: {res.get('reason', '')[:160]}")
            full = (res.get("sql") or "").strip()
            print("       sql   : " + full.replace("\n", "\n                "))

    total = len(items)
    print("-" * 74)
    mode = "dry" if args.dry else "exec"
    tag = args.set
    print(f"engine={args.engine} mode={mode}  {tag}: {passed}/{total} = {passed / total:.1%}")

    out = Path("runs")
    out.mkdir(exist_ok=True)
    (out / f"{args.set}_report_{args.engine}.json").write_text(
        json.dumps({"set": args.set, "engine": args.engine, "passed": passed, "total": total,
                    "accuracy": passed / total}, ensure_ascii=False, indent=2),
        encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())