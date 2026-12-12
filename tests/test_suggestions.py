"""推荐问句必须真的能答对。

推荐问句是产品主路径：用户点一下，期望立刻看到数。
其中一条编译失败或答非所问，比没有推荐问句更糟——
它把「我不确定」变成了「我答错了」。

所以每条问句都带 expect 断言，这条测试保证它们全部成立。
"""
from __future__ import annotations

import unittest

from ai.nl2sql import ask
from dashboard.suggestions import SUGGESTIONS, all_questions


class TestSuggestions(unittest.TestCase):
    def test_not_empty(self):
        self.assertGreaterEqual(len(all_questions()), 8)

    def test_every_suggestion_compiles(self):
        for g in SUGGESTIONS:
            for it in g["items"]:
                with self.subTest(q=it["q"]):
                    res = ask(it["q"], engine="rule", execute=False)
                    self.assertTrue(res.get("ok"), f"编译失败: {it['q']} — {res.get('reason')}")

    def test_every_suggestion_matches_expectation(self):
        for g in SUGGESTIONS:
            for it in g["items"]:
                with self.subTest(q=it["q"]):
                    res = ask(it["q"], engine="rule", execute=False)
                    sql = (res.get("sql") or "").lower()
                    for token in it["expect"]:
                        self.assertIn(token.lower(), sql, f"{it['q']} 缺少 {token}")

    def test_no_duplicate_question(self):
        qs = all_questions()
        self.assertEqual(len(qs), len(set(qs)), "推荐问句有重复")


if __name__ == "__main__":
    unittest.main()
