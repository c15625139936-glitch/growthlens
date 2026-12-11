"""校验闸单测：这些用例就是面试时「你怎么保证安全」的具体答案。"""
import unittest

from ai.guard import enforce_limit, guard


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
        self.assertIn("LIMIT 500", enforce_limit(sql))

    def test_enforce_limit_keeps_existing(self):
        sql = "SELECT * FROM ads.ads_funnel LIMIT 10"
        self.assertEqual(enforce_limit(sql).count("LIMIT"), 1)


if __name__ == "__main__":
    unittest.main()