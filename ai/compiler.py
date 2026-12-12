"""规则编译器：把自然语言问题编译成确定性的 SQL。

为什么不全靠大模型：
1. 高频问题（渠道漏斗、留存、健康分）答案唯一，用规则更稳、更快、更便宜；
2. 没有 API key 也能跑通全链路和评测，项目不依赖外部服务才能演示；
3. 剩下长尾问题再交给 LLM——这是生产里真实的架构，不是妥协。

口径来源：metrics/metrics.yaml。规则只是把口径翻译成 SQL，不重新定义指标。
"""
from __future__ import annotations

import re

# 数据基准日：用数据里最晚的时间，而不是 now()。
# 否则「上个月」「这个月」会落到数据窗口之外，永远查出 0 行。
REF = "(select max(ts) from dwd.dwd_event_detail)"

DIMS: list[tuple[tuple[str, ...], str]] = [
    (("渠道", "channel"), "channel"),
    (("套餐", "plan", "增长档", "入门档", "旗舰档"), "plan"),
    (("产品", "product"), "product_id"),
    (("国家", "地区", "country"), "country"),
    (("功能", "feature"), "feature_key"),
]

MONTH_WORDS = ("每月", "按月", "每个月", "趋势", "走势", "月度",
               "哪个月", "哪一个月", "各月", "月份", "按月看")
DAY_WORDS = ("每天", "每日", "按天")

CHANNEL_VALUES = ("ads", "referral", "content", "community", "organic")

# 计数类指标：事件名 → 输出列名
COUNTS: dict[str, tuple[str, str]] = {
    "signup_users": ("signup", "signup_users"),
    "trial_users": ("trial_start", "trial_users"),
    "activated_users": ("activation", "activated_users"),
    "paid_users": ("purchase", "paid_users"),
    "checkout_users": ("checkout_start", "checkout_users"),
}

# 比率类指标：(分子事件, 分母事件, 输出列名)
RATIOS: dict[str, tuple[str, str, str]] = {
    "trial_to_paid_rate": ("purchase", "trial_start", "trial_to_paid_pct"),
    "activation_rate": ("activation", "trial_start", "activation_rate_pct"),
    "signup_to_trial_rate": ("trial_start", "signup", "signup_to_trial_pct"),
}


def detect_dims(q: str) -> list[str]:
    dims = [col for words, col in DIMS if any(w in q for w in words)]
    if any(w in q for w in MONTH_WORDS):
        dims.append("month")
    return dims


def detect_time(q: str) -> str:
    """返回可以拼到 WHERE 后面的片段（以 AND 开头，或空串）。"""
    if "上个月" in q:
        return (f" and ts >= date_trunc('month', {REF} - interval '1 month')"
                f" and ts < date_trunc('month', {REF})")
    if "这个月" in q or "本月" in q:
        return f" and ts >= date_trunc('month', {REF})"
    if "过去一周" in q or "近一周" in q:
        return f" and ts >= {REF} - interval '7 days'"
    if "最近三个月" in q or "近三个月" in q:
        return f" and ts >= {REF} - interval '90 days'"
    if "上周" in q:
        return f" and ts >= {REF} - interval '7 days'"
    if "最近7天" in q or "近7天" in q:
        return f" and ts >= {REF} - interval '7 days'"
    if "最近30天" in q or "近30天" in q:
        return f" and ts >= {REF} - interval '30 days'"
    if "最近90天" in q or "近90天" in q or "本季度" in q:
        return f" and ts >= {REF} - interval '90 days'"
    if "去年" in q:
        return f" and ts >= date_trunc('year', {REF} - interval '1 year')"
    return ""


def detect_channel_filter(q: str) -> str:
    """只识别「ads 渠道」这种紧邻写法，避免把分组对比误判成过滤。"""
    m = re.search(r"(ads|referral|content|community|organic)\s*(渠道|channel)", q, re.I)
    if m:
        return f" and channel = '{m.group(1).lower()}'"
    return ""


def build_group(dims: list[str], ts_col: str = "ts") -> tuple[str, str]:
    """返回 (select 前缀维度列, group by 片段)。"""
    cols, keys = [], []
    for d in dims:
        if d == "month":
            cols.append(f"date_trunc('month', {ts_col})::date as month")
            keys.append(f"date_trunc('month', {ts_col})")
        elif d == "day":
            cols.append(f"date_trunc('day', {ts_col})::date as day")
            keys.append(f"date_trunc('day', {ts_col})")
        else:
            cols.append(d)
            keys.append(d)
    return (", ".join(cols) + ", " if cols else ""), keys


def _ratio_sql(q: str, dims: list[str]) -> str | None:
    for name, (num, den, col) in RATIOS.items():
        if name == "trial_to_paid_rate" and not re.search(r"转付费|试用转|愿意掏钱|愿意付|付费意愿|转化率", q):
            continue
        if name == "activation_rate" and "激活率" not in q:
            continue
        if name == "signup_to_trial_rate" and not re.search(r"注册转化|注册.*试用", q):
            continue
        sel, keys = build_group(dims)
        grp = f" group by {', '.join(keys)}" if keys else ""
        order = f" order by {col} desc" if dims else ""
        return (f"select {sel}"
                f"round(100.0 * count(distinct user_id) filter (where event_name = '{num}')"
                f" / nullif(count(distinct user_id) filter (where event_name = '{den}'), 0), 2) as {col}"
                f" from dwd.dwd_event_detail where 1=1{detect_time(q)}{detect_channel_filter(q)}"
                f"{grp}{order}")
    return None


def compile_sql(question: str) -> tuple[str | None, str]:
    """返回 (SQL, 命中的指标名)。识别不出返回 (None, '')。"""
    q = question.strip()
    dims = detect_dims(q)
    if any(w in q for w in DAY_WORDS):
        dims.append("day")

    # 特例 0a：渠道 ROI / 获客成本
    if re.search(r"获客成本|\bcac\b|roi|回收期|划算|投产|投放.*值", q, re.I):
        return (f"select channel, cac, ltv, round(roi_pct, 1) as roi_pct,"
                f" round(payback_months, 1) as payback_months"
                f" from ads.ads_channel_roi order by roi_pct desc"), "cac"

    # 特例 0b：席位扩张
    if re.search(r"邀请|队友|席位|扩容|\bseat\b|人数.*流失|团队规模", q, re.I):
        return (f"select invite_bucket, accounts, round(avg_members, 1) as avg_members,"
                f" round(churn_rate_pct, 2) as churn_rate_pct, round(avg_health, 1) as avg_health,"
                f" round(revenue_share_pct, 1) as revenue_share_pct"
                f" from ads.ads_seat_expansion order by invite_bucket"), "seat_expansion"

    # 特例 0c：健康分阈值
    if re.search(r"阈值|预警线|临界|threshold|切分点", q, re.I):
        return (f"select threshold, churners, caught_churners, false_alarms,"
                f" recall_pct, precision_pct, f1_pct"
                f" from ads.ads_health_threshold_curve order by f1_pct desc"), "threshold"

    # 特例 1：健康分区间 / 排名 / 分段分布
    if re.search(r"健康分|健康度|health|快不行|要流失|风险客户|共同特征", q):
        if re.search(r"低于|小于|<\s*\d", q):
            m = re.search(r"(?:低于|小于|<)\s*(\d+)", q)
            th = int(m.group(1)) if m else 40
            return (f"select count(*) as accounts_below_{th}"
                    f" from ads.ads_account_health where health_score < {th}"), "health_score"
        if re.search(r"最高|top|前\s*\d+", q, re.I):
            m = re.search(r"(\d+)\s*个", q)
            n = int(m.group(1)) if m else 20
            return (f"select account_id, plan, channel, health_band,"
                    f" round(health_score, 1) as health_score"
                    f" from ads.ads_account_health"
                    f" order by health_score desc limit {n}"), "health_score"
        if re.search(r"分档|档位|健康档|分布|各区", q):
            dims = [*dims, "health_band"]
        band = "risk" if "risk" in q.lower() else ("churned" if "流失" in q else None)
        if "health_band" in dims:
            band = None  # 要看每一档，不能再按单档过滤
        where = f" where health_band = '{band}'" if band else ""
        sel, keys = build_group([d for d in dims if d != "month"])
        grp = f" group by {', '.join(keys)}" if keys else ""
        return (f"select {sel}count(*) as accounts, round(avg(health_score), 1) as avg_score"
                f" from ads.ads_account_health{where}{grp}"
                f" order by accounts desc"), "health_score"

    # 特例 2：同期群留存
    if re.search(r"留存|同期群|cohort", q):
        m = re.search(r"第\s*([一二三四五六七八九十\d]+)\s*个月", q)
        cn = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6}
        no = cn.get(m.group(1), int(m.group(1)) if m and m.group(1).isdigit() else 2) if m else None
        where = f" where month_no = {no}" if no else ""
        return (f"select cohort_month, month_no, users,"
                f" round(avg(retention) * 100, 2) as retention_pct"
                f" from ads.ads_cohort_retention{where}"
                f" group by cohort_month, month_no, users"
                f" order by cohort_month"), "retention_d30" if no is None else f"retention_m{no}"

    # 特例 3：退款（金额或率）
    if "退款" in q:
        sel, keys = build_group(dims)
        grp = f" group by {', '.join(keys)}" if keys else ""
        if re.search(r"金额|钱|额", q) or (dims and "率" not in q):
            return (f"select {sel}round(sum(amount) filter (where event_name = 'refund'), 2) as refund_amount"
                    f" from dwd.dwd_event_detail where 1=1{detect_time(q)}{grp}"), "refund_amount"
        return (f"select {sel}round(100.0 * sum(amount) filter (where event_name = 'refund')"
                f" / nullif(sum(amount) filter (where event_name = 'purchase'), 0), 2) as refund_rate_pct"
                f" from dwd.dwd_event_detail where 1=1{detect_time(q)}{grp}"), "refund_rate"

    # 特例 4：流失率
    if re.search(r"流失", q):
        return ("select round(100.0 * count(distinct account_id) filter (where event_name = 'cancel')"
                " / nullif(count(distinct account_id) filter (where event_name = 'purchase'), 0), 2)"
                " as churn_rate_pct from dwd.dwd_event_detail where 1=1" + detect_time(q)), "churn_rate"

    # 特例 5：两个率的相关性 → 必须按渠道对比才有意义
    if re.search(r"相关性|相关|关系", q) and "率" in q:
        return (f"select channel,"
                f" round(100.0 * count(distinct user_id) filter (where event_name = 'purchase')"
                f" / nullif(count(distinct user_id) filter (where event_name = 'trial_start'), 0), 2)"
                f" as trial_to_paid_pct,"
                f" round(100.0 * count(distinct user_id) filter (where event_name = 'activation')"
                f" / nullif(count(distinct user_id) filter (where event_name = 'trial_start'), 0), 2)"
                f" as activation_rate_pct"
                f" from dwd.dwd_event_detail group by channel order by trial_to_paid_pct desc"), "trial_to_paid_rate"

    # 通用 1：比率类
    sql = _ratio_sql(q, dims)
    if sql:
        name = next(k for k, v in RATIOS.items() if v[2] in sql)
        return sql, name

    # 通用 2：MRR / 收入
    if re.search(r"mrr|收入|营收|gmv|金额", q, re.I):
        sel, keys = build_group(dims)
        grp = f" group by {', '.join(keys)}" if keys else ""
        order = " order by mrr desc" if keys else ""
        return (f"select {sel}round(sum(amount), 2) as mrr"
                f" from dwd.dwd_event_detail where event_name = 'purchase'"
                f"{detect_time(q)}{grp}{order}"), "mrr"

    # 通用 3：ARPU
    if re.search(r"arpu|客单价|人均|花多少钱|平均消费|平均花", q, re.I):
        sel, keys = build_group(dims)
        grp = f" group by {', '.join(keys)}" if keys else ""
        order = " order by arpu desc" if keys else ""
        return (f"select {sel}round(sum(amount) / nullif(count(distinct user_id), 0), 2) as arpu"
                f" from dwd.dwd_event_detail where event_name = 'purchase'"
                f"{detect_time(q)}{grp}{order}"), "arpu"

    # 通用 4：活跃
    if re.search(r"月活|周活|活跃|使用|用得最多|用得最少|核心功能|mau|wau", q, re.I):
        sel, keys = build_group(dims)
        grp = f" group by {', '.join(keys)}" if keys else ""
        return (f"select {sel}count(distinct user_id) as active_users"
                f" from dwd.dwd_event_detail where event_name = 'feature_use'"
                f"{detect_time(q)}{grp}"
                f" order by active_users {'asc' if '最少' in q else 'desc'}"), "mau"

    # 通用 5：计数类
    for name, (ev, col) in COUNTS.items():
        words = {"signup_users": ("注册", "拉来", "新增用户", "新客"),
                 "trial_users": ("试用",),
                 "activated_users": ("激活",),
                 "paid_users": ("付费", "购买", "掏钱", "付钱", "付款", "客户数", "掏了"),
                 "checkout_users": ("下单", "结账")}[name]
        if any(w in q for w in words):
            sel, keys = build_group(dims)
            grp = f" group by {', '.join(keys)}" if keys else ""
            order = f" order by {col} desc" if keys else ""
            return (f"select {sel}count(distinct user_id) as {col}"
                    f" from dwd.dwd_event_detail where event_name = '{ev}'"
                    f"{detect_time(q)}{detect_channel_filter(q)}{grp}{order}"), name

    return None, ""


if __name__ == "__main__":
    import sys
    for text in sys.argv[1:] or ["各渠道的注册用户数"]:
        print(text, "->", *compile_sql(text), sep="\n  ")