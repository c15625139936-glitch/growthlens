"""静态守住「可挽回名单」的口径，避免两个已经踩过的坑回归。

坑一：名单只按客单价排序，捞出来全是沉默一年、分数锁死 25 的死账号，
      运营照着名单打电话，一个都接不通。
坑二：把「沉默」直接塞进 health_band 当 churned，会让 006 阈值回测变成
      「用沉默预测沉默」，召回率虚高。所以沉默必须是独立维度。
"""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestAccountHealthSql(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sql = (ROOT / "sql" / "ads" / "003_ads_account_health.sql").read_text(
            encoding="utf-8"
        )
        cls.app = (ROOT / "dashboard" / "app.py").read_text(encoding="utf-8")

    def test_exposes_silent_flag(self):
        self.assertIn("days_silent > 30 AS is_silent", self.sql)
        self.assertIn("days_silent", self.sql)

    def test_churn_label_still_from_cancel_only(self):
        """health_band 的 churned 仍只由 cancel 判定，不许改成沉默。"""
        self.assertIn("when cancel_cnt > 0 then 'churned'", self.sql)
        band_case = self.sql.split("end AS health_band")[0]
        # 不允许用沉默做 band 的分支条件（注释里提到不算）
        self.assertNotIn("when is_silent", band_case)
        self.assertNotIn("when days_silent", band_case)

    def _risk_sql(self) -> str:
        """取可挽回名单的 SQL（查询变量已从 risk_list 改名为 winnable_all）。"""
        return self.app.split('winnable_all = q(f"""')[1].split('"""')[0]

    def test_risk_list_filters_silent_accounts(self):
        """名单查询必须带沉默过滤，不能只改排序。"""
        sql = self._risk_sql()
        self.assertIn("is_silent", sql)
        self.assertIn("days_silent", sql)
        self.assertIn("health_band in ('risk', 'watch')", sql)

    def test_risk_list_order(self):
        """排序必须由可挽回分主导，不能再是「套餐优先、分数越低越前」。

        踩过的坑：按套餐排序时，20 个名额全被沉默一年的 scale 占满，
        每天在用的 growth 客户排到名单外。
        """
        sql = self._risk_sql()
        order = sql.split("order by")[1]
        self.assertIn("winnable desc", order)
        self.assertLess(order.index("winnable"), order.index("health_score"))
        self.assertNotIn("case plan when 'scale' then 0", order)

    def test_winnable_score_uses_plan_price(self):
        """可挽回分必须是「客单价 × 还能联系上的概率 × 缺口」，价格取自配置。"""
        sql = self._risk_sql()
        self.assertIn("(1 - least(days_silent, 30)::numeric / 30)", sql)
        self.assertIn(
            "(greatest(0, {HEALTH_LINE} - health_score)::numeric / {HEALTH_LINE})", sql
        )
        self.assertIn("_PRICE_CASE", sql)

    def test_health_line_matches_health_band(self):
        """缺口用的健康线必须和 003 里 healthy 的判定同源，两处不能各说各的。"""
        self.assertIn(">= 70 then 'healthy'", self.sql)
        self.assertIn("HEALTH_LINE = 70", self.app)

    def test_plan_price_single_source(self):
        """价格只允许从 seed.config 取，不许在看板里再抄一份。"""
        self.assertIn("from seed.config import PLAN_PRICE", self.app)
        self.assertNotIn("3999", self._risk_sql())

    def test_limit_applied_after_plan_filter(self):
        """20 条名额必须在筛选之后切。

        SQL 里写死 limit 20 会让「只看 growth」拿到空表——
        scale 已经占满前 20，筛选后什么都不剩。
        """
        self.assertNotIn("limit 20", self._risk_sql().lower())
        self.assertIn(".head(20)", self.app)


if __name__ == "__main__":
    unittest.main()