"""执行前校验闸：五道闸，任一不过就拒答。

为什么必须有这一层：模型生成的 SQL 一旦全表扫描或跨库写，
演示会当场卡死，生产会直接事故。产品上叫「拒答优于答错」。
"""
from __future__ import annotations

import re

ALLOWED_TABLES = {
    "dwd.dwd_event_detail",
    "dws.dws_user_day",
    "ads.ads_funnel",
    "ads.ads_cohort_retention",
    "ads.ads_account_health",
}

FORBIDDEN_KEYWORDS = (
    "insert", "update", "delete", "drop", "alter", "truncate",
    "create", "grant", "copy", "vacuum", "call", "do",
)

MAX_LIMIT = 1000


def guard(sql: str) -> tuple[bool, str]:
    """返回 (是否放行, 原因)。"""
    if not sql or not sql.strip():
        return False, "空 SQL"

    s = sql.strip().lower()

    # 闸 1：只允许单条 SELECT
    if not s.startswith("select") and not s.startswith("with"):
        return False, "只允许 SELECT / WITH 查询"
    if ";" in s.rstrip().rstrip(";"):
        return False, "检测到多语句"

    # 闸 2：禁止写与 DDL
    for kw in FORBIDDEN_KEYWORDS:
        if re.search(rf"\b{kw}\b", s):
            return False, f"检测到禁用关键字 {kw}"

    # 闸 3：表白名单（必须命中至少一张，且不得出现库外 schema）
    tables = set(re.findall(r"\b(?:from|join)\s+([a-z_]+\.[a-z_]+)", s))
    if not tables:
        return False, "未识别到白名单表"
    illegal = tables - ALLOWED_TABLES
    if illegal:
        return False, f"命中非白名单表：{', '.join(sorted(illegal))}"

    # 闸 4：禁止系统表与跨库
    if "information_schema" in s or "pg_catalog" in s or "pg_" in s:
        return False, "禁止访问系统表"

    # 闸 5：没有 LIMIT 就补，超过上限就压到上限
    m = re.search(r"\blimit\s+(\d+)", s)
    if m and int(m.group(1)) > MAX_LIMIT:
        return False, f"LIMIT 超过上限 {MAX_LIMIT}"
    return True, "ok"


def enforce_limit(sql: str, limit: int = 500) -> str:
    if re.search(r"\blimit\s+\d+", sql, re.I):
        return sql
    return f"{sql.rstrip().rstrip(';')}\nLIMIT {limit}"