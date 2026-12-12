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
        return self.app.split('risk_list = q("""')[1].split('"""')[0]

    def test_risk_list_filters_silent_accounts(self):
        """名单查询必须带沉默过滤，不能只改排序。"""
        sql = self._risk_sql()
        self.assertIn("is_silent", sql)
        self.assertIn("days_silent", sql)
        self.assertIn("health_band in ('risk', 'watch')", sql)

    def test_risk_list_order(self):
        order = self._risk_sql().split("order by")[1]
        self.assertLess(order.index("case plan"), order.index("health_score"))
        self.assertLess(order.index("health_score"), order.index("days_silent"))


if __name__ == "__main__":
    unittest.main()