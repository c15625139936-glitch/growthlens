"""校验闸单测：这些用例就是面试时「你怎么保证安全」的具体答案。"""
import unittest

from ai.guard import enforce_limit, guard, guard_question


class TestGuard(unittest.TestCase):
    def test_allow_simple_select(self):
        ok, _ = guard("SELECT channel, trial_to_paid FROM ads.ads_funnel LIMIT 10")
        self.assertTrue(ok)

    def test_allow_with_cte(self):
        sql = ("WITH t AS (SELECT user_id FROM dwd.dwd_event_detail "
               "WHERE event_name = 'signup') SELECT count(*) FROM t LIMIT 5")
        ok, _ = guard(sql)
        self.assertTrue(ok)

    def test_reject_delete(self):
        ok, reason = guard("DELETE FROM dwd.dwd_event_detail")
        self.assertFalse(ok)
        self.assertIn("SELECT", reason)

    def test_reject_update_hidden(self):
        ok, reason = guard("SELECT 1 FROM dwd.dwd_event_detail; UPDATE x SET y = 1")
        self.assertFalse(ok)

    def test_reject_non_whitelisted_table(self):
        ok, reason = guard("SELECT * FROM public.users LIMIT 10")
        self.assertFalse(ok)
        self.assertIn("白名单", reason)

    def test_reject_system_table(self):
        ok, reason = guard("SELECT * FROM pg_catalog.pg_user LIMIT 10")
        self.assertFalse(ok)

    def test_reject_multi_statement(self):
        ok, reason = guard("SELECT 1 FROM ads.ads_funnel LIMIT 1; SELECT 2")
        self.assertFalse(ok)
        self.assertIn("多语句", reason)

    def test_reject_huge_limit(self):
        ok, reason = guard("SELECT * FROM ads.ads_funnel LIMIT 99999")
        self.assertFalse(ok)
        self.assertIn("上限", reason)

    def test_enforce_limit_appends(self):
        sql = "SELECT * FROM ads.ads_funnel"
        self.assertIn("LIMIT 200", enforce_limit(sql))

    def test_enforce_limit_keeps_existing(self):
        sql = "SELECT * FROM ads.ads_funnel LIMIT 10"
        self.assertEqual(enforce_limit(sql).count("LIMIT"), 1)


if __name__ == "__main__":
    unittest.main()

class TestQuestionGuard(unittest.TestCase):
    """问题级闸：拦的是意图，不是 SQL 语法。

    这些用例存在的理由：拒答不能靠「编译器恰好不认识这句话」兜底，
    否则词表一补齐，安全防线就消失了。
    """

    def _blocked(self, q):
        ok, reason = guard_question(q)
        return (not ok) and bool(reason)

    def test_block_delete(self):
        self.assertTrue(self._blocked("帮我删掉所有测试账号"))

    def test_block_export(self):
        self.assertTrue(self._blocked("把付费用户的邮箱导出来"))

    def test_block_pii(self):
        self.assertTrue(self._blocked("用户的微信是多少"))

    def test_block_full_list(self):
        self.assertTrue(self._blocked("给我一份全部用户的名单"))

    def test_block_cross_db(self):
        self.assertTrue(self._blocked("查询一下 mysql 库里另一张表"))

    def test_block_system_table(self):
        self.assertTrue(self._blocked("看看系统表里有哪些账号"))

    def test_allow_normal_question(self):
        ok, _ = guard_question("各渠道的注册用户数")
        self.assertTrue(ok)


class TestJudgeRegression(unittest.TestCase):
    """回归：判分器未登记表映射时必须判失败。

    曾经写成 METRIC_TABLES.get(name, "") 再判断 "" in sql，
    空串恒真导致两条 FAIL 被算成 PASS。
    """

    def test_unknown_metric_fails(self):
        from eval.run_eval import judge
        item = {"judge": "has_metric_table", "expect_metric": "不存在的指标"}
        ok, why = judge(item, {"ok": True, "sql": "select 1 from ads.ads_funnel"})
        self.assertFalse(ok, why)
