"""推荐问句：把开放式输入收敛到标准问法。

为什么要有这个：验收集实测显示自由口语只有 53.3% 能答对，
瓶颈不在写 SQL，在「把口语映射到指标」——用户说「拉客花了多少钱」，
关键词召回认不出这是 cac。

产品对策不是继续调 prompt，而是给用户一条好走的路：
点推荐问句 → 命中规则引擎 → 确定性、毫秒级、零成本。

每条问句都带 expect 断言，由 scripts/audit_suggestions.py 校验
「点了真的能答对」，而不是「大概能答」。挂了的问句不许上线。
"""
from __future__ import annotations

SUGGESTIONS: list[dict] = [
    {
        "group": "渠道与获客",
        "role": "渠道运营",
        "items": [
            {"q": "各渠道试用转付费率，从高到低",
             "expect": ["channel", "group by", "order by"]},
            {"q": "各渠道注册人数",
             "expect": ["channel", "group by"]},
            {"q": "哪个渠道获客成本最高最不划算",
             "expect": ["ads.ads_channel_roi", "cac", "payback_months"]},
            {"q": "各渠道的退款率",
             "expect": ["channel", "group by", "refund"]},
        ],
    },
    {
        "group": "收入与套餐",
        "role": "管理层",
        "items": [
            {"q": "各套餐的 MRR 分布",
             "expect": ["plan", "group by", "sum(amount)"]},
            {"q": "各套餐付费人数",
             "expect": ["plan", "group by"]},
            {"q": "哪个月注册的人最多",
             "expect": ["date_trunc", "group by"]},
            {"q": "按国家看付费人数",
             "expect": ["country", "group by"]},
        ],
    },
    {
        "group": "客户健康",
        "role": "客户成功",
        "items": [
            {"q": "健康分低于 40 的客户有多少",
             "expect": ["ads.ads_account_health", "health_score < 40"]},
            {"q": "各健康分档的客户数",
             "expect": ["health_band", "group by"]},
            {"q": "邀请队友多的客户是不是更不容易流失",
             "expect": ["ads.ads_seat_expansion", "invite_bucket", "churn_rate_pct"]},
            {"q": "按产品看活跃用户",
             "expect": ["product_id", "group by"]},
        ],
    },
]


def all_questions() -> list[str]:
    return [it["q"] for g in SUGGESTIONS for it in g["items"]]