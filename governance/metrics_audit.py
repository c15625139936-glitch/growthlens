"""指标口径审计：确保 metrics.yaml 是唯一事实源，且没有指向不存在的表。

治理里最贵的错误不是写错一次 SQL，而是同一个名字在两个地方有两种口径，
半年后没人说得清报表上的数字到底是哪一个。

用法：
    python -m governance.metrics_audit
"""
from __future__ import annotations

from pathlib import Path

import yaml

from governance.lineage import parse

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

    # 同义词跨指标冲突：同一个词指向两个指标，是最隐蔽的口径事故
    owner_of: dict[str, str] = {}
    for m in metrics:
        for s in (m.get("synonyms") or []):
            if s in owner_of and owner_of[s] != m["name"]:
                errors.append(f"同义词「{s}」同时指向 {owner_of[s]} 和 {m['name']}")
            owner_of[s] = m["name"]

    print(f"指标总数 {len(metrics)}，覆盖表 {len(known_tables)} 张")
    for e in errors:
        print(f"[error] {e}")
    for w in warns:
        print(f"[warn ] {w}")
    print(f"结论：{len(errors)} 个错误，{len(warns)} 个提醒")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())