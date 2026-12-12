"""Prompt 完整性测试。

存在理由：曾经用字符串替换往 prompt 里加「合法事件名」，
替换没匹配上、静默失败，模型于是继续自造 'paid'，
查出整列 NULL 却返回成功。这类 bug 不会报错，只会让答案悄悄变错。

所以 prompt 的关键内容必须由测试守住，不能靠人记得。
"""
import unittest
from unittest.mock import patch

from ai.nl2sql import (EVENT_ENUM_NOTE, SCHEMA_HINT, SYSTEM_PROMPT,
                       _schema_map, dynamic_schema)


class FakeCursor:
    def fetchall(self):
        return [
            ("dwd.dwd_event_detail", "event_name", "text"),
            ("dwd.dwd_event_detail", "amount", "numeric"),
            ("ads.ads_funnel", "trial_to_paid", "numeric"),
        ]


class FakeConn:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, *a, **kw):
        return FakeCursor()


class TestPromptIntegrity(unittest.TestCase):
    def test_event_enum_constant(self):
        """12 个合法事件名一个都不能少。"""
        for ev in ("signup", "trial_start", "activation", "feature_use",
                   "quota_hit", "checkout_start", "purchase", "refund",
                   "cancel", "page_view", "invite_sent", "feedback_submit"):
            self.assertIn(ev, EVENT_ENUM_NOTE, ev)

    def test_enum_warns_against_invented_names(self):
        """必须显式说明没有 paid / register，模型才不会猜。"""
        self.assertIn("没有 'paid'", EVENT_ENUM_NOTE)
        self.assertIn("purchase", EVENT_ENUM_NOTE)

    def test_fallback_schema_contains_enum(self):
        """没有数据库时走 fallback，这条路径同样要带枚举。"""
        self.assertIn("purchase", SCHEMA_HINT)
        self.assertIn("没有 'paid'", SCHEMA_HINT)

    def test_db_schema_contains_enum(self):
        """连上数据库时走动态 schema，同样要带枚举。"""
        _schema_map.cache_clear()
        with patch("ai.nl2sql.psycopg.connect", return_value=FakeConn()):
            schema = dynamic_schema()
        _schema_map.cache_clear()
        self.assertIn("event_name text", schema)
        self.assertIn("没有 'paid'", schema)

    def test_prompt_has_dialect_and_time_base(self):
        """方言与时间基准是两条反复踩过的坑，必须留在 prompt 里。"""
        self.assertIn("DATEDIFF", SYSTEM_PROMPT)
        self.assertIn("max(ts)", SYSTEM_PROMPT)


class TestSchemaPruning(unittest.TestCase):
    """只给相关的表：8 张表全喂给小模型，它会把列串到别的表上。"""

    def test_relevant_tables_includes_metric_table(self):
        from ai.nl2sql import relevant_tables
        picked = relevant_tables([{"tables": ["ads.ads_channel_roi"]}])
        self.assertIn("ads.ads_channel_roi", picked)
        self.assertIn("dwd.dwd_event_detail", picked)

    def test_relevant_tables_always_has_event_detail(self):
        from ai.nl2sql import relevant_tables
        self.assertIn("dwd.dwd_event_detail", relevant_tables([]))

    def test_pruning_limits_output(self):
        """裁剪后 schema 里不应出现没被点名的表。"""
        from ai.nl2sql import _schema_map
        _schema_map.cache_clear()
        with patch("ai.nl2sql.psycopg.connect", return_value=FakeConn()):
            schema = dynamic_schema({"dwd.dwd_event_detail"})
        _schema_map.cache_clear()
        self.assertIn("dwd.dwd_event_detail", schema)
        self.assertNotIn("ads.ads_funnel", schema)

    def test_relevant_tables_capped(self):
        from ai.nl2sql import relevant_tables
        hits = [{"tables": [f"ads.t{i}" for i in range(10)]}]
        self.assertLessEqual(len(relevant_tables(hits)), 6)


class TestResultGate(unittest.TestCase):
    """结果闸：能执行但答案是废的，必须报出来。"""

    def test_all_null_column_detected(self):
        from ai.nl2sql import result_suspicious
        rows = [["ads", None], ["organic", None]]
        self.assertIsNotNone(result_suspicious(rows, ["channel", "rate"]))

    def test_empty_rows_detected(self):
        from ai.nl2sql import result_suspicious
        self.assertIsNotNone(result_suspicious([], ["channel", "rate"]))

    def test_all_zero_rate_detected(self):
        """比率全 0 是 AI 写 SQL 的高频坑（整数除法），必须报出来。"""
        from ai.nl2sql import result_suspicious
        rows = [["ads", 0.0], ["organic", 0.0]]
        self.assertIsNotNone(result_suspicious(rows, ["channel", "trial_to_paid_rate"]))

    def test_all_zero_count_is_fine(self):
        """计数列全 0 可能真是没数据，不能误报。"""
        from ai.nl2sql import result_suspicious
        self.assertIsNone(result_suspicious([["ads", 0]], ["channel", "paid_users"]))

    def test_prompt_warns_integer_division(self):
        from ai.nl2sql import SYSTEM_PROMPT
        self.assertIn("整数除法", SYSTEM_PROMPT)
        self.assertIn("numeric", SYSTEM_PROMPT)

    def test_normal_result_passes(self):
        from ai.nl2sql import result_suspicious
        rows = [["ads", 0.9], ["organic", 2.3]]
        self.assertIsNone(result_suspicious(rows, ["channel", "rate"]))


class TestSchemaBoundary(unittest.TestCase):
    """表结构必须能区分列归属，且兜底路径不能过期。

    踩过的坑：兜底 SCHEMA_HINT 里 ads_channel_roi 写成 `channel, ..., cac`（省略号），
    seat_expansion 写成 churn_rate（真实列是 churn_rate_pct），阈值表整张没列。
    连不上库时走这条路径，模型拿到的就是一份错的地图。
    """

    def test_fallback_lists_threshold_table(self):
        from ai.nl2sql import SCHEMA_HINT
        self.assertIn("ads.ads_health_threshold_curve", SCHEMA_HINT)
        self.assertIn("f1_pct", SCHEMA_HINT)

    def test_fallback_uses_real_column_names(self):
        from ai.nl2sql import SCHEMA_HINT
        self.assertIn("churn_rate_pct", SCHEMA_HINT)
        self.assertNotIn("channel, ..., cac", SCHEMA_HINT)
        self.assertNotIn("churn_rate,", SCHEMA_HINT)

    def test_fallback_marks_table_boundary(self):
        from ai.nl2sql import SCHEMA_HINT
        self.assertIn("只属于这张表", SCHEMA_HINT)

    def test_prompt_forbids_single_pass_cohort(self):
        from ai.nl2sql import SYSTEM_PROMPT
        self.assertIn("子查询圈出这批人", SYSTEM_PROMPT)

    def test_prompt_warns_empty_interval(self):
        from ai.nl2sql import SYSTEM_PROMPT
        self.assertIn("区间为空", SYSTEM_PROMPT)


class TestMetricFormulaMatchesSchema(unittest.TestCase):
    """指标口径必须指向真实存在的物理列。

    踩过的坑：payback_months 的 formula 写成 cac/(arppu*gross_margin)，
    但 ads_channel_roi 里没有 gross_margin 列、却有算好的 payback_months。
    模型严格照公式抄，SQL 直接报 column does not exist。
    语义层的价值是口径唯一，口径和物理表对不上就是在骗模型。
    """

    def _metric(self, name):
        import yaml
        from pathlib import Path
        ms = yaml.safe_load(Path("metrics/metrics.yaml").read_text(encoding="utf-8"))
        return next(m for m in ms if m["name"] == name)

    def test_payback_uses_precomputed_column(self):
        f = self._metric("payback_months")["formula"]
        self.assertIn("payback_months", f)
        self.assertNotIn("gross_margin", f)

    def test_ltv_cac_uses_real_column_name(self):
        f = self._metric("ltv_cac_ratio")["formula"]
        self.assertIn("ltv_cac", f)

    def test_seat_lift_compares_bucket_not_join(self):
        f = self._metric("seat_expansion_churn_lift")["formula"]
        self.assertIn("invite_bucket", f)
        self.assertNotIn("churn_rate_pct_invite", f)


class TestTableRouting(unittest.TestCase):
    """口语问题也必须能把 ADS 表带进 schema。

    踩过的坑：prompt 里写了「问烧钱用 ads_channel_roi」，
    但 schema 靠指标召回反推表，「烧钱」不在同义词里就召回不到，
    表结构根本没给模型，模型只能退回 dwd 硬算并自己编列名。
    """

    def test_cost_question_gets_roi_table(self):
        from ai.nl2sql import dynamic_schema, relevant_tables
        for q in ("渠道里哪个最烧钱", "广告投放的钱多久能收回来"):
            tables = relevant_tables([], q)
            self.assertIn("ads.ads_channel_roi", tables, q)
            self.assertIn("ads_channel_roi", dynamic_schema(tables), q)

    def test_threshold_question_gets_curve_table(self):
        from ai.nl2sql import relevant_tables
        self.assertIn("ads.ads_health_threshold_curve", relevant_tables([], "健康分卡在多少最合适"))

    def test_seat_question_gets_expansion_table(self):
        from ai.nl2sql import relevant_tables
        self.assertIn("ads.ads_seat_expansion", relevant_tables([], "同行拉人进来对他留存有帮助吗"))

    def test_event_detail_never_dropped(self):
        """命中表再多也不能把事件明细挤出去——这是 sorted()[:6] 的老 bug。"""
        from ai.nl2sql import relevant_tables
        fake = [{"tables": ["ads.ads_funnel"]}, {"tables": ["ads.ads_account_health"]},
                {"tables": ["ads.ads_cohort_retention"]}, {"tables": ["ads.ads_seat_expansion"]},
                {"tables": ["ads.ads_channel_roi"]}]
        self.assertIn("dwd.dwd_event_detail", relevant_tables(fake, "邀请 阈值 烧钱"))

    def test_prompt_has_full_table_name_rule(self):
        from ai.nl2sql import SYSTEM_PROMPT
        self.assertIn("dwd.dwd_event_detail", SYSTEM_PROMPT)
        self.assertIn("不存在 dwd.event_detail", SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()