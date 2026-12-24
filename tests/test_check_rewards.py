#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_rewards.py 单元测试 + 前端安全逻辑镜像测试。
运行：python3 -m unittest discover -s tests -v
"""
import re
import sys
import unittest
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import check_rewards as cr  # noqa: E402


class TestExtract(unittest.TestCase):
    def test_extract_basic(self):
        t = "领：https://accounts.klei.com/link/HappyHolidays2026 好"
        self.assertEqual(cr.extract_codes(t), ["HappyHolidays2026"])

    def test_extract_uuid(self):
        t = "https://accounts.klei.com/link/4e19872e-5277-9ed6-6527-63901d70d90b"
        self.assertEqual(cr.extract_codes(t),
                         ["4e19872e-5277-9ed6-6527-63901d70d90b"])

    def test_extract_dedup_and_order(self):
        t = ("accounts.klei.com/link/AlphaCode1 x "
             "accounts.klei.com/link/BetaCode22 y "
             "accounts.klei.com/link/AlphaCode1")
        self.assertEqual(cr.extract_codes(t), ["AlphaCode1", "BetaCode22"])

    def test_extract_html_escaped(self):
        t = '<a href="https://accounts.klei.com/link/GammaCode3?a=1&amp;b=2">领</a>'
        self.assertEqual(cr.extract_codes(t), ["GammaCode3"])

    def test_extract_ignores_other_domains(self):
        t = "https://evil.example.com/link/HappyHolidays2026"
        self.assertEqual(cr.extract_codes(t), [])


class TestValidCode(unittest.TestCase):
    def test_valid(self):
        for c in ["HappyHolidays2026", "gimmepointsplz", "DSTMobile",
                  "4e19872e-5277-9ed6-6527-63901d70d90b"]:
            self.assertTrue(cr.is_valid_code(c), c)

    def test_invalid(self):
        for c in ["", "ab", "xxx", "example", "123456", "aaaaaa",
                  "code-with-trailing-", "has space", "a/b", "中文码"]:
            self.assertFalse(cr.is_valid_code(c), c)


class TestAmountKind(unittest.TestCase):
    def test_points_en(self):
        self.assertEqual(cr.parse_amount_kind("get 1,000 Klei Points here"),
                         ("points", 1000))

    def test_points_zh(self):
        self.assertEqual(cr.parse_amount_kind("送 850 科雷点"), ("points", 850))

    def test_spools(self):
        self.assertEqual(cr.parse_amount_kind("450 spools"), ("spools", 450))
        self.assertEqual(cr.parse_amount_kind("450 线轴"), ("spools", 450))

    def test_year_not_amount(self):
        # 年份不应被当数量（无 points/spools 关键词跟随）
        kind, amount = cr.parse_amount_kind("KleiFest 2026 event")
        self.assertIsNone(amount)

    def test_unknown(self):
        self.assertEqual(cr.parse_amount_kind(""), ("points", None))
        self.assertEqual(cr.parse_amount_kind("no numbers"), ("points", None))


class TestFindNew(unittest.TestCase):
    def test_only_new(self):
        found = [{"code": "OldCode111"}, {"code": "NewCode222"},
                 {"code": "NewCode222"}]
        out = cr.find_new({"OldCode111"}, found)
        self.assertEqual([x["code"] for x in out], ["NewCode222"])

    def test_build_entry_shape(self):
        e = cr.build_entry({"code": "NewCode222", "context": "1000 points",
                            "source": "测试"}, "2026-12-24")
        self.assertEqual(e["url"], "https://accounts.klei.com/link/NewCode222")
        self.assertEqual((e["kind"], e["amount"]), ("points", 1000))
        self.assertFalse(e["claimed"] or e["expired"])
        self.assertIsNone(e["deadlineDate"])  # 不猜截止日


# --- 前端安全逻辑镜像（与 index.html 中 safeUrl/escapeHtml 规则一致） ---
ALLOWED_HOST = re.compile(r"(^|\.)klei\.com$", re.I)


def safe_url(u):
    try:
        x = urlparse(str(u))
    except Exception:
        return None
    return u if x.scheme == "https" and ALLOWED_HOST.search(x.hostname or "") else None


class TestFrontendSafetyMirror(unittest.TestCase):
    def test_safe_url_allow(self):
        self.assertIsNotNone(safe_url("https://accounts.klei.com/link/Abc12345"))
        self.assertIsNotNone(safe_url("https://findersfeast.klei.com/"))

    def test_safe_url_block(self):
        for u in ["javascript:alert(1)", "http://accounts.klei.com/link/x",
                  "https://klei.com.evil.com/link/x",
                  "https://evil-klei.com/link/x", "data:text/html,x", ""]:
            self.assertIsNone(safe_url(u), u)


if __name__ == "__main__":
    unittest.main()
