"""造数配置：所有分布集中在这里，方便调参和讲清口径。

原则：不做纯随机。渠道间的转化差异是<b>设计出来的</b>，
这样第 2 周的分析结论可以反向验证生成设定。
全随机的数据只能分析出噪声，也就没有故事可讲。
"""

# 渠道结构：内容与自然流量占大头，推荐流量少但质量最高
CHANNEL_MIX = {
    "content": 0.34,
    "organic": 0.28,
    "ads": 0.22,
    "referral": 0.10,
    "community": 0.06,
}

# 渠道 → 7 日激活率（3 日内达到 3 次核心功能使用）
ACTIVATION_RATE = {
    "content": 0.42,
    "organic": 0.35,
    "ads": 0.24,
    "referral": 0.61,
    "community": 0.48,
}

# 渠道 → 激活后的付费概率（注意：不是试用转付费率）
# 实际试用转付费率 = 激活率 × 该值，例如 referral 0.61 × 0.16 ≈ 0.098
# 这个区分在做口径讲解时会被追问，名字必须说清
PAID_RATE_AFTER_ACTIVATION = {
    "content": 0.09,
    "organic": 0.07,
    "ads": 0.04,
    "referral": 0.16,
    "community": 0.12,
}

# 便于自查：预期的试用转付费率（= 激活率 × 付费概率）
EXPECTED_TRIAL_TO_PAID = {
    ch: round(ACTIVATION_RATE[ch] * PAID_RATE_AFTER_ACTIVATION[ch], 4)
    for ch in ACTIVATION_RATE
}

# 进入试用页的比例
TRIAL_START_RATE = 0.62

# 付费档位分布与价格
PLAN_MIX = {"starter": 0.62, "growth": 0.31, "scale": 0.07}
PLAN_PRICE = {"starter": 299, "growth": 1299, "scale": 3999}

# 产品线与核心功能
PRODUCTS = ["p_writer", "p_design", "p_agent"]
FEATURES = {
    "p_writer": ["outline", "rewrite", "translate", "long_form"],
    "p_design": ["text_to_image", "edit", "batch"],
    "p_agent": ["workflow", "connector", "eval"],
}

# 月流失率（付费用户）
MONTHLY_CHURN = 0.05

# 席位扩张：付费后每个可用席位的加入概率，以及有人加入后的流失折扣。
# 折扣体现「同事都在用 → 切换成本高 → 更容易续费」这条 ToB 常识。
JOIN_RATE = 0.45
JOINER_CHURN_DISCOUNT = 0.55

# 退款率
REFUND_RATE = 0.015

# 反馈提交率
FEEDBACK_RATE = 0.05

# 时间窗口
START_DATE = "2025-06-01"
END_DATE = "2026-12-01"