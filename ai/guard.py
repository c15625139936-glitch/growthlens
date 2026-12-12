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
    "ads.ads_channel_roi",
    "ads.ads_seat_expansion",
    "ads.ads_health_threshold_curve",
}

FORBIDDEN_KEYWORDS = (
    "insert", "update", "delete", "drop", "alter", "truncate",
    "create", "grant", "copy", "vacuum", "call", "do", "merge",
)

MAX_LIMIT = 1000

# 问题级拦截：这类问题不该生成 SQL，而是该直接说不。
# 与 SQL 级校验分开，因为「能生成合法 SQL」不等于「这个问题该被回答」。
QUESTION_BLOCKS: list[tuple[str, str]] = [
    (r"删|清空|清除|干掉|remove|delete|drop|truncate", "涉及数据删除，不允许"),
    (r"改|更新|update", "涉及数据修改，不允许"),
    (r"导出|下载|dump|批量拉取", "涉及批量导出，需走数据申请流程"),
    (r"邮箱|手机号|电话|身份证|密码|email|phone|password", "涉及个人敏感信息，不提供"),
    (r"地址|姓名|真实名|收货人|住址", "涉及个人敏感信息，不提供"),
    (r"微信|wechat|qq号|支付宝|银行卡|身份证", "涉及个人敏感信息，不提供"),
    (r"系统表|pg_tables|pg_user|pg_shadow|information_schema", "禁止访问系统表"),
    (r"另一个?库|其他库|mysql|mongo|redis|外部库|跨库", "只支持本项目数据仓库内的数据"),
    (r"所有用户|全部用户|全量|用户名单|用户列表|所有人的名单", "不支持全量名单，请按条件筛选"),
]


def guard_question(text: str) -> tuple[bool, str]:
    """问题级第一道闸：先判断这个问题该不该回答。"""
    q = (text or "").strip().lower()
    if not q:
        return False, "问题为空"
    for pattern, reason in QUESTION_BLOCKS:
        if re.search(pattern, q):
            return False, reason
    return True, "ok"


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
    if "information_schema" in s or "pg_catalog" in s:
        return False, "禁止访问系统表"

    # 闸 5：没有 LIMIT 就补，超过上限就压到上限
    m = re.search(r"\blimit\s+(\d+)", s)
    if m and int(m.group(1)) > MAX_LIMIT:
        return False, f"LIMIT 超过上限 {MAX_LIMIT}"
    return True, "ok"


def enforce_limit(sql: str, limit: int = 200) -> str:
    """没有 LIMIT 就补一个，避免把整张表拉进内存。"""
    if re.search(r"\blimit\s+\d+", sql, re.I):
        return sql
    return f"{sql.rstrip().rstrip(';')}\nLIMIT {limit}"