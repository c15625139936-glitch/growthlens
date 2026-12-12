"""血缘分析：从 SQL 文件里解析表依赖，生成 mermaid 图与拓扑顺序。

为什么值得写：改任何一层表结构时，能立刻回答「会影响哪些下游」。
这是数据治理里「影响分析」的最小可用版本，也是第 4 周交付物之一。

用法：
    python -m governance.lineage          # 生成 docs/lineage.md
    python -m governance.lineage --check  # 只做一致性检查，不写文件
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

SQL_DIR = Path("sql")
OUT = Path("docs/lineage.md")

CREATE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-z_]+\.[a-z_]+)", re.I
)
REF_RE = re.compile(r"\b(?:FROM|JOIN)\s+([a-z_]+\.[a-z_]+)", re.I)

LAYERS = ["ods", "dwd", "dws", "ads", "stream"]


def strip_comments(sql: str) -> str:
    """去掉 -- 行注释，避免注释里的表名被误认。"""
    return "\n".join(
        line for line in sql.splitlines() if not line.strip().startswith("--")
    )


def parse() -> tuple[dict[str, set[str]], dict[str, str]]:
    """返回 {表名: 上游表集合} 与 {表名: 文件路径}。"""
    deps: dict[str, set[str]] = {}
    origin: dict[str, str] = {}

    for path in sorted(SQL_DIR.rglob("*.sql")):
        body = strip_comments(path.read_text(encoding="utf-8"))
        for stmt in body.split(";"):
            m = CREATE_RE.search(stmt)
            if not m:
                continue
            table = m.group(1).lower()
            ups = {t.lower() for t in REF_RE.findall(stmt)} - {table}
            deps[table] = deps.get(table, set()) | ups
            origin[table] = str(path)

    return deps, origin


def topo_order(deps: dict[str, set[str]]) -> list[str]:
    """Kahn 拓扑排序；有环时把剩余节点追加在末尾并提示。"""
    remaining = {k: set(v) for k, v in deps.items()}
    order: list[str] = []
    while remaining:
        ready = [k for k, v in remaining.items() if not (v & set(remaining))]
        if not ready:
            order.extend(sorted(remaining))
            print(f"[warn] 存在循环依赖：{sorted(remaining)}")
            break
        for k in sorted(ready):
            order.append(k)
            remaining.pop(k)
    return order


def nid(name: str) -> str:
    return re.sub(r"\W", "_", name)


def render(deps: dict[str, set[str]], order: list[str]) -> str:
    nodes = sorted(deps)
    lines = ["# 数据血缘", "", "由 `python -m governance.lineage` 自动生成，改完 SQL 重跑一遍即可。", ""]
    lines += ["```mermaid", "graph LR"]
    for n in nodes:
        layer = n.split(".")[0]
        lines.append(f"  {nid(n)}[\"{n}\"]:::{layer}")
    for dst in nodes:
        for src in sorted(deps[dst]):
            lines.append(f"  {nid(src)} --> {nid(dst)}")
    for layer in LAYERS:
        lines += [
            f"  classDef {layer} fill:#eef4ff,stroke:#2563eb,color:#1e3a8a",
        ]
    lines += ["```", ""]

    lines += ["## 构建顺序", "", "改表结构后按这个顺序重跑，避免下游读到旧数据。", ""]
    for i, t in enumerate(order, 1):
        lines.append(f"{i}. `{t}`")
    lines.append("")

    lines += ["## 影响分析", "", "| 表 | 上游 | 直接下游 |", "|---|---|---|"]
    downstream = {n: [d for d in nodes if n in deps[d]] for n in nodes}
    for n in nodes:
        ups = ", ".join(f"`{u}`" for u in sorted(deps[n])) or "—"
        downs = ", ".join(f"`{d}`" for d in downstream[n]) or "—"
        lines.append(f"| `{n}` | {ups} | {downs} |")
    lines.append("")
    return "\n".join(lines)


def check(deps: dict[str, set[str]], origin: dict[str, str]) -> int:
    """检查引用了但从未被创建的表（多为拼写错误）。"""
    created = set(deps)
    bad = 0
    for t, ups in deps.items():
        for u in ups:
            if u not in created:
                print(f"[error] {t} 引用了不存在的表 {u}（{origin.get(t)}）")
                bad += 1
    print(f"血缘检查：{len(created)} 张表，{sum(len(v) for v in deps.values())} 条依赖，"
          f"{bad} 处异常")
    return bad


def main() -> None:
    deps, origin = parse()
    bad = check(deps, origin)
    order = topo_order(deps)
    if "--check" not in sys.argv:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(render(deps, order), encoding="utf-8")
        print(f"written: {OUT}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()