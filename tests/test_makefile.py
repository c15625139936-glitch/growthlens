"""make help 里写了的命令，必须真的存在。

踩过的坑：我让人跑 `make dashboard` 启动看板，
但 Makefile 里根本没有这个目标，报 "Nothing to be done"。
文档里写着能跑的入口，实际跑不起来的，比没写更伤人——
用户会以为是自己环境坏了。
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path


class TestMakefile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = Path("Makefile").read_text(encoding="utf-8")

    def _targets(self) -> set[str]:
        # 只认行首不带 tab 的 `name:` 形式（带 tab 的是命令行）
        return set(re.findall(r"^([a-zA-Z][\w-]*):", self.text, re.M))

    def _advertised(self) -> set[str]:
        # help 里的 `make xxx`
        return set(re.findall(r"make\s+([a-zA-Z][\w-]*)", self.text))

    def test_all_advertised_targets_exist(self):
        missing = sorted(self._advertised() - self._targets())
        self.assertEqual(missing, [], f"help 里提到但未定义的目标：{missing}")

    def test_all_targets_are_phony(self):
        """每个目标都必须声明 .PHONY。

        踩过的坑：项目里有 dashboard/ 目录，目标也叫 dashboard，
        没声明 .PHONY 时 make 看到目录存在就判定「已是最新」，
        直接跳过不跑，报 `dashboard is up to date`。
        """
        phony = set()
        m = re.search(r"^\.PHONY:(.*)$", self.text, re.M)
        if m:
            phony = set(m.group(1).split())
        missing = sorted(self._targets() - phony)
        self.assertEqual(missing, [], f"未声明 .PHONY 的目标：{missing}")

    def test_dashboard_target_launches_streamlit(self):
        self.assertIn("dashboard:", self.text)
        block = self.text.split("dashboard:", 1)[1].split("\n\n")[0]
        self.assertIn("streamlit run", block)


if __name__ == "__main__":
    unittest.main()
