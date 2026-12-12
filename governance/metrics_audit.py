"""指标口径审计：确保 metrics.yaml 是唯一事实源，且没有指向不存在的表。

治理里最贵的错误不是写错一次 SQL，而是同一个名字在两个地方有两种口径，
半年后没人说得清报表上的数字到底是哪一个。

用法：
    python -m governance.metrics_audit
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from governance.lineage import parse


def _cols_static() -> dict[str, set[str]]:
    """连不上库时，从 sql/ 里的 DDL 静态解析列名。

    取 CREATE TABLE 块内所有 `AS alias`，再补最后一层 SELECT 里的裸标识符。
    比连库粗糙（CTE 中间别名会被算进来，偏宽松），但足以抓住
    「指标说按 plan 分组，表里根本没有 plan 列」这类事故。
    """
    out: dict[str, set[str]] = {}
    sql_dir = Path("sql")
    if not sql_dir.exists():
        return out
    for f in sql_dir.rglob("*.sql"):
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(
            r"create\s+table\s+([\w.]+)\s+as(.*?);", text, re.I | re.S
        ):
            tbl, body = m.group(1).lower(), m.group(2)
            cols = {c.lower() for c in re.findall(r"\bas\s+([a-z_][a-z0-9_]*)", body, re.I)}
            last = body.rsplit("select", 1)[-1].split("from", 1)[0]
            for tok in re.findall(r"(?<![\w.])([a-z_][a-z0-9_]*)\s*(?:,|$)", last.strip(), re.I):
                cols.add(tok.lower())
            out.setdefault(tbl, set()).update(cols)
    return out


def _cols_db() -> dict[str, set[str]] | None:
    """连上库时用 information_schema，最准。"""
    try:
        from ai.nl2sql import _schema_map
        grouped = _schema_map()
    except Exception:
        return None
    if not grouped:
        return None
    return {t: {c.split()[0] for c in cols} for t, cols in grouped.items()}

METRICS = Path("metrics/metrics.yaml")
REQUIRED = ("name", "label", "formula", "tables", "grain", "owner")


def main() -> int:
    metrics = yaml.safe_load(METRICS.read_text(encoding="utf-8"))
    deps, _ = parse()
    known_tables = set(deps)

    errors: list[str] = []
    warns: list[str] = []
    seen: dict[str, int] = {}

    for i, m in enumerate(metrics, 1):
        name = m.get("name", f"#{i}")

        for field in REQUIRED:
            if not m.get(field):
                errors.append(f"{name}: 缺少必填字段 {field}")

        if name in seen:
            errors.append(f"{name}: 与第 {seen[name]} 条重名")
        seen[name] = i

        for t in m.get("tables", []) or []:
            if t not in known_tables:
                errors.append(f"{name}: 引用了血缘里不存在的表 {t}")

        if not m.get("note"):
            warns.append(f"{name}: 没有 note，口径陷阱无处记录")

        syn = m.get("synonyms") or []
        if len(syn) < 2:
            warns.append(f"{name}: 同义词少于 2 个，NL2SQL 召回可能不足")

    # dimensions 必须是该指标表的真实列。
    # 这是实测里撞了四次的错：指标写 dimensions: [plan]，表里根本没有 plan，
    # 模型严格遵守「按指标定义分组」就写出 SELECT plan 并报 column does not exist。
    cols = _cols_db()
    source = "information_schema"
    if cols is None:
        cols = _cols_static()
        source = "sql/ 静态解析（未连库，偏宽松）"
        if not cols:
            warns.append("无法获取表结构，dimensions 校验已跳过")

    # 时间维度是从 ts / d 派生的，不是物理列，不算错
    DERIVED = re.compile(
        r"^(?:(?:signup|pay|trial|active|cohort|refund|order)_)?"
        r"(?:month|week|day|quarter|year)$"
    )

    if cols:
        for m in metrics:
            name = m.get("name", "?")
            tabs = m.get("tables") or []
            if len(tabs) != 1:
                continue  # 多表指标不确定维度来自哪张表，跳过
            t = tabs[0]
            real = cols.get(t)
            if not real:
                continue
            for d in (m.get("dimensions") or []):
                if DERIVED.match(d.lower()):
                    continue
                if d.lower() not in real:
                    errors.append(
                        f"{name}: dimension「{d}」不是 {t} 的列"
                        f"（该表有：{', '.join(sorted(real)[:8])}…）"
                    )

    # 同义词跨指标冲突：同一个词指向两个指标，是最隐蔽的口径事故
    owner_of: dict[str, str] = {}
    for m in metrics:
        for s in (m.get("synonyms") or []):
            if s in owner_of and owner_of[s] != m["name"]:
                errors.append(f"同义词「{s}」同时指向 {owner_of[s]} 和 {m['name']}")
            owner_of[s] = m["name"]

    print(f"指标总数 {len(metrics)}，覆盖表 {len(known_tables)} 张（列来源：{source}）")
    for e in errors:
        print(f"[error] {e}")
    for w in warns:
        print(f"[warn ] {w}")
    print(f"结论：{len(errors)} 个错误，{len(warns)} 个提醒")
    if errors:
        print("修法：dimensions 只能写该指标表里真实存在的列；"
              "若维度在别的表，说明这张表支撑不了这个切分，应改指标定义而不是改代码。")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())