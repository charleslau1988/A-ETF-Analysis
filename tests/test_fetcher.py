# -*- coding: utf-8 -*-
"""测试数据获取层（不依赖网络，只测试解析逻辑）"""

import os
import sys
import unittest
import json

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fetcher import safe_float, safe_int, parse_list_data, parse_detail_row


class TestFetcherUtils(unittest.TestCase):
    """测试工具函数"""

    def test_safe_float(self):
        self.assertEqual(safe_float("123.45"), 123.45)
        self.assertEqual(safe_float("-"), 0.0)
        self.assertEqual(safe_float("--"), 0.0)
        self.assertEqual(safe_float(None), 0.0)
        self.assertEqual(safe_float(""), 0.0)
        self.assertEqual(safe_float(123), 123.0)
        self.assertEqual(safe_float("1,234.5"), 1234.5)

    def test_safe_int(self):
        self.assertEqual(safe_int("123"), 123)
        self.assertEqual(safe_int("-"), 0)
        self.assertEqual(safe_int(None), 0)
        self.assertEqual(safe_int("1,234"), 1234)

    def test_parse_detail_row(self):
        """测试详情API解析"""
        cell = {
            "hist_dt": "2026-04-30",
            "amount": "1126500",
            "amount_incr": "11600",
            "increase_rt": "1.04",
            "trade_price": "1.817",
            "volume": "230815.08",
            "fund_nav": "1.812",
            "discount_rt": "0.04%",
            "idx_incr_rt": "0.88",
            "nav_dt": "2026-04-30",
        }
        record = parse_detail_row("512480", cell)
        self.assertEqual(record['code'], "512480")
        self.assertEqual(record['date'], "2026-04-30")
        self.assertEqual(record['shares'], 1126500.0)  # P0-2: safe_float返回float
        self.assertEqual(record['shares_change'], 11600.0)
        self.assertEqual(record['price'], 1.817)
        self.assertAlmostEqual(record['discount_rt'], 0.04)
        self.assertAlmostEqual(record['change_pct'], 1.04)  # P0-1: 从increase_rt提取


    def test_parse_detail_row_no_increase_rt(self):
        """P0-1测试：API未提供increase_rt时，用prev_price计算涨跌幅"""
        cell = {
            "hist_dt": "2026-04-30",
            "amount": "1126500",
            "amount_incr": "11600",
            "increase_rt": None,  # API未提供
            "trade_price": "1.817",
            "volume": "230815.08",
            "fund_nav": "1.812",
            "discount_rt": "0.04%",
            "idx_incr_rt": "0.88",
            "nav_dt": "2026-04-30",
        }
        # 有前一交易日价格时，应计算涨跌幅
        record = parse_detail_row("512480", cell, prev_price=1.800)
        self.assertAlmostEqual(record['change_pct'], (1.817 - 1.800) / 1.800 * 100)
        self.assertEqual(record['pre_close'], 1.800)

    def test_parse_detail_row_no_data(self):
        """P0-1测试：无法计算涨跌幅时应返回None而非0"""
        cell = {
            "hist_dt": "2026-04-30",
            "amount": "1126500",
            "amount_incr": "11600",
            "increase_rt": None,
            "trade_price": "1.817",
            "volume": "230815.08",
            "fund_nav": "1.812",
            "discount_rt": "0.04%",
            "idx_incr_rt": "0.88",
            "nav_dt": "2026-04-30",
        }
        # 无前一交易日价格时，change_pct应为None（避免触发虚假出货信号）
        record = parse_detail_row("512480", cell, prev_price=None)
        self.assertIsNone(record['change_pct'])
        self.assertIsNone(record['pre_close'])


class TestParseListData(unittest.TestCase):
    """测试列表API解析"""

    def test_parse_basic(self):
        raw = [{
            "fund_id": "512480",
            "fund_nm": "半导体ETF",
            "_type_label": "指数ETF",
            "amount": "1126500",
            "amount_incr": "11600",
            "amount_increase_rt": "1.04",
            "price": "1.817",
            "volume": "230815",
            "increase_rt": "6.52",
            "fund_nav": "1.812",
            "nav_dt": "2026-04-30",
            "amount_dt": "2026-04-30 08:45:23",
            "index_increase_rt": "1.2",
            "iopv_discount_rt": "0.04%",
            "pre_close": "1.732",
            "issuer_nm": "国联安",
            "index_nm": "半导体指数",
            "fee": "0.60",
            "m_fee": "0.50",
            "t_fee": "0.10",
            "creation_unit": "100",
            "t0": "N",
        }]
        parsed = parse_list_data(raw)
        self.assertEqual(len(parsed), 1)
        p = parsed[0]
        self.assertEqual(p['code'], "512480")
        self.assertEqual(p['name'], "半导体ETF")
        self.assertEqual(p['sector'], "半导体")
        self.assertEqual(p['shares'], 1126500)
        self.assertEqual(p['shares_change'], 11600)

    def test_parse_unknown_sector(self):
        """测试未分类ETF"""
        raw = [{"fund_id": "999999", "fund_nm": "测试ETF", "_type_label": "指数ETF"}]
        parsed = parse_list_data(raw)
        self.assertEqual(parsed[0]['sector'], "其他")


if __name__ == "__main__":
    unittest.main()
