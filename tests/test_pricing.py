"""定价模型的算术必须可信——这是对外的商业结论，算错比写错更严重。"""
from __future__ import annotations

import unittest

from pricing.model import PLANS, cac_by_channel, ltv, plan_economics


class TestPricing(unittest.TestCase):
    def test_cac_is_spend_over_paid(self):
        for r in cac_by_channel():
            if r["cac"] is None:
                continue
            self.assertAlmostEqual(r["cac"], r["spend"] / r["paid"], places=6)

    def test_ltv_matches_definition(self):
        # 1299 × 80% × (1/5%) = 20784
        self.assertAlmostEqual(ltv(1299, 0.05, 0.8), 20784.0, places=2)

    def test_gross_is_price_minus_cogs(self):
        e = plan_economics("Growth", 1299, 20, 0.05, 358)
        self.assertAlmostEqual(e["gross"], e["price"] - e["cogs"], places=6)
        self.assertAlmostEqual(e["gross_margin_pct"], 100 * e["gross"] / e["price"], places=6)

    def test_cheapest_plan_is_loss_making_at_20_clients(self):
        """这个断言故意留着：¥299 在 1 人服务 20 客户时是负毛利。

        哪天有人把价格或成本改了让它变正，这条会挂，逼他去看
        docs/07-商业化.md 里的结论要不要一起改。
        """
        e = plan_economics("Starter", PLANS["Starter"], 20, 0.05, 358)
        self.assertLess(e["gross"], 0)
        self.assertLess(e["gross_margin_pct"], 0)

    def test_ads_cac_far_exceeds_content(self):
        rows = {r["channel"]: r["cac"] for r in cac_by_channel()}
        self.assertGreater(rows["ads"], 20 * rows["content"])


if __name__ == "__main__":
    unittest.main()
