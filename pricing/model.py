"""定价压力测试：用 GrowthLens 自己的获客数据，算 GrowthLens 自己的经济账。

为什么要做这个：¥299 / ¥1,299 / ¥3,999 这三档是拍的。
拍价格最容易犯两个错——
  1. 只看竞品，不看自己的成本结构，卖越多亏越多；
  2. 只看毛利率，不看获客成本，客户是买来的不是长出来的。

这个脚本用 ads_funnel / ads_channel_roi 的真实数字回答三个问题：
  Q1 从每个渠道买一个付费客户，要花多少钱？（CAC）
  Q2 这个客户一辈子能挣多少？扣掉成本剩多少？（LTV / 毛利）
  Q3 三档定价站在自己的成本结构上，哪一档能活？

数据基准日 2026-11-30，30 万注册 / 210 万事件。
渠道数据取自 ads.ads_funnel（看板第一个 tab 就是这张表）。
成本假设全部写在 COST 里，改一个数就能重算——这是压力测试，不是预测。

用法：
    python -m pricing.model
    python -m pricing.model --churn 0.04 --support-clients 60
"""
from __future__ import annotations

import argparse

# ---------- 从数据里读到的事实 ----------
# 渠道五步漏斗，数据基准日 2026-11-30（与看板一致）
FUNNEL = [
    # channel,    signup, trial,  activated, paid
    ("referral",   29859, 18365,   9918,    1806),
    ("community",  18245, 11231,   4800,     603),
    ("content",   102024, 62909,  23258,    2278),
    ("organic",    83997, 51937,  15991,    1268),
    ("ads",        65875, 40687,   8642,     362),
]

# 每注册成本（元）。这是 ads_channel_roi 里的 cost CTE 假设值，
# 真实投放后必须换成后台实际花费，否则整套 ROI 都是假的。
COST_PER_SIGNUP = {
    "ads": 60.0,
    "content": 8.0,
    "community": 12.0,
    "referral": 40.0,
    "organic": 0.0,
}

# ---------- 三档定价 ----------
PLANS = {
    "Starter": 299.0,
    "Growth": 1299.0,
    "Scale": 3999.0,
}

# ---------- 服务一个客户的边际成本（元/月）----------
# 这三行是最容易被忽略的部分：SaaS 的成本大头不是服务器，是人和模型调用。
COST = {
    "infra_per_client": 16.0,      # 云主机+数据库，按一台机器摊 50 个客户
    "llm_per_client": 3.0,         # 每客户每月约 2000 次查询，按 1.5K token/次
    "support_salary": 15000.0,     # 一个客户成功/支持的月成本
    "support_clients": 20,         # 一个人能服务几个客户（早期 20，成熟 60）
    "gross_margin_assumption": 0.80,  # LTV 计算用，与 ads_channel_roi 保持一致
}

MONTHLY_CHURN = 0.05  # 月流失 5%，与数据一致


def cac_by_channel() -> list[dict]:
    """Q1：每个渠道买一个付费客户要花多少钱。"""
    rows = []
    for ch, signup, trial, act, paid in FUNNEL:
        spend = signup * COST_PER_SIGNUP.get(ch, 0.0)
        cac = spend / paid if paid else None
        rows.append({
            "channel": ch,
            "signup": signup,
            "paid": paid,
            "spend": spend,
            "cac": cac,
            "trial_to_paid_pct": 100.0 * paid / trial if trial else 0.0,
        })
    rows.sort(key=lambda r: (r["cac"] is None, r["cac"] or 0))
    return rows


def ltv(price: float, churn: float, margin: float) -> float:
    """客户生命周期价值：月毛利 × 平均存活月数。"""
    avg_life_months = 1.0 / churn
    return price * margin * avg_life_months


def plan_economics(plan: str, price: float, support_clients: int,
                   churn: float, cac: float) -> dict:
    """Q2/Q3：某一档在某个渠道来的客户身上，到底赚不赚钱。"""
    variable = COST["infra_per_client"] + COST["llm_per_client"]
    support = COST["support_salary"] / support_clients
    cogs = variable + support
    gross = price - cogs
    gross_margin_pct = 100.0 * gross / price
    life = ltv(price, churn, COST["gross_margin_assumption"])
    return {
        "plan": plan,
        "price": price,
        "cogs": cogs,
        "gross": gross,
        "gross_margin_pct": gross_margin_pct,
        "ltv": life,
        "cac": cac,
        "ltv_cac": (life / cac) if cac else None,
        "payback_months": (cac / gross) if cac and gross > 0 else None,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--churn", type=float, default=MONTHLY_CHURN)
    ap.add_argument("--support-clients", type=int, default=COST["support_clients"])
    args = ap.parse_args()

    print("=" * 78)
    print("Q1  各渠道买一个「付费客户」要花多少钱")
    print("=" * 78)
    print(f"{'渠道':<12}{'注册':>9}{'付费':>8}{'花费(元)':>12}{'CAC(元)':>11}{'试转付%':>9}".replace("%!", "%"))
    for r in cac_by_channel():
        cac = f"{r['cac']:,.0f}" if r["cac"] is not None else "—"
        print(f"{r['channel']:<12}{r['signup']:>9,}{r['paid']:>8,}"
              f"{r['spend']:>12,.0f}{cac:>11}{r['trial_to_paid_pct']:>9.2f}")

    print()
    print("=" * 78)
    print("Q2/Q3  三档定价的经济性（月流失 "
          f"{args.churn * 100:.0f}%，1 人服务 {args.support_clients} 个客户）")
    print("=" * 78)
    print(f"{'套餐':<10}{'月费':>8}{'成本':>8}{'毛利':>8}{'毛利率':>9}"
          f"{'LTV':>10}{'CAC(内容)':>11}{'LTV/CAC':>9}{'回本月':>8}")

    content_cac = next(r["cac"] for r in cac_by_channel() if r["channel"] == "content")
    ads_cac = next(r["cac"] for r in cac_by_channel() if r["channel"] == "ads")

    for plan, price in PLANS.items():
        e = plan_economics(plan, price, args.support_clients, args.churn, content_cac)
        payback = f"{e['payback_months']:.1f}" if e["payback_months"] is not None else "永不"
        flag = "" if e["gross"] > 0 else "  ← 卖一个亏一个"
        print(f"{plan:<10}{e['price']:>8,.0f}{e['cogs']:>8,.0f}{e['gross']:>8,.0f}"
              f"{e['gross_margin_pct']:>8.1f}%{e['ltv']:>10,.0f}"
              f"{e['cac']:>11,.0f}{e['ltv_cac']:>9.1f}{payback:>8}{flag}")

    print()
    print("-" * 78)
    print(f"如果客户是从 ads 来的（CAC {ads_cac:,.0f} 元/付费客户）：")
    for plan, price in PLANS.items():
        e = plan_economics(plan, price, args.support_clients, args.churn, ads_cac)
        verdict = "健康" if (e["ltv_cac"] or 0) >= 3 else "亏本"
        pb = f"{e['payback_months']:.1f} 个月" if e["payback_months"] is not None else "永远回不来"
        print(f"  {plan:<8} LTV/CAC = {e['ltv_cac']:.1f}  →  {verdict}（回本 {pb}）")

    print()
    print("=" * 78)
    print("Q3 追问：毛利率什么时候能到 SaaS 合格的 75%？")
    print("=" * 78)
    print(f"{'1人服务客户数':>14}{'Starter':>10}{'Growth':>10}{'Scale':>10}")
    for n in (20, 30, 40, 60, 100):
        row = [f"{plan_economics(p, v, n, args.churn, content_cac)['gross_margin_pct']:>8.0f}%"
               for p, v in PLANS.items()]
        flag = "  ←" if n == args.support_clients else ""
        print(f"{n:>14}{row[0]}{row[1]}{row[2]}{flag}")


if __name__ == "__main__":
    main()