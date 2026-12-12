"""推荐问句体检：保证「点一下」真能出答案。

推荐问句是产品的主路径——用户点它、期望立刻看到数。如果其中一条编译失败
或者答非所问，比没有推荐问句更糟：它会把「我不确定」变成「我答错了」。

所以每条问句都写 expect 断言（必须出现的表、维度、group by），
编译不出来或断言不满足的，一律不许上线。

用法：
    python -m scripts.audit_suggestions
"""
from __future__ import annotations

import sys

from ai.nl2sql import ask
from dashboard.suggestions import SUGGESTIONS


def main() -> int:
    all_items = [(g["group"], it) for g in SUGGESTIONS for it in g["items"]]
    bad: list[str] = []

    print(f"推荐问句体检：{len(all_items)} 条\n" + "-" * 66)
    for group, it in all_items:
        q = it["q"]
        res = ask(q, engine="rule", execute=False)
        if not res.get("ok"):
            bad.append(f"{group}｜{q}：规则引擎编译失败 —— {res.get('reason')}")
            print(f"[FAIL] {group}｜{q}")
            continue
        sql = (res.get("sql") or "").lower()
        miss = [t for t in it["expect"] if t.lower() not in sql]
        if miss:
            bad.append(f"{group}｜{q}：SQL 缺少 {miss}")
            print(f"[FAIL] {group}｜{q}　缺 {miss}")
            print("        " + sql.replace("\n", " ")[:150])
        else:
            print(f"[ ok ] {group}｜{q}")

    print("-" * 66)
    ok = len(all_items) - len(bad)
    print(f"结果：{ok}/{len(all_items)} = {ok / len(all_items):.1%} 可用")
    if bad:
        print("\n不合格（不许上线）：")
        for b in bad:
            print("  - " + b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())