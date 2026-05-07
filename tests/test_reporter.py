# -*- coding: utf-8 -*-
"""测试报告生成"""

import os
import sys
import unittest
import tempfile
import csv

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config
from reporter import Reporter, save_text_report


class TestReporter(unittest.TestCase):
    """报告生成单元测试"""

    def setUp(self):
        self.reporter = Reporter()
        # 使用临时目录隔离测试数据
        self.tmp_dir = tempfile.mkdtemp()
        self._orig_csv_dir = config.CSV_DIR
        self._orig_report_dir = config.REPORT_DIR
        config.CSV_DIR = self.tmp_dir
        config.REPORT_DIR = self.tmp_dir

    def tearDown(self):
        config.CSV_DIR = self._orig_csv_dir
        config.REPORT_DIR = self._orig_report_dir
        for f in os.listdir(self.tmp_dir):
            os.unlink(os.path.join(self.tmp_dir, f))
        os.rmdir(self.tmp_dir)

    def _sample_daily_data(self):
        return [
            {"code": "512480", "name": "半导体ETF", "sector": "半导体",
             "shares": 1126500, "shares_change": 11600, "price": 1.817,
             "change_pct": 6.52, "volume": 230815, "date": "2026-04-30",
             "type": "指数ETF", "nav": 1.812, "discount_rt": 0.5,
             "idx_incr_rt": 1.2, "pre_close": 1.732, "nav_date": "2026-04-30"},
            {"code": "512880", "name": "证券ETF", "sector": "券商",
             "shares": 4933729, "shares_change": 26700, "price": 1.078,
             "change_pct": 0.19, "volume": 213417, "date": "2026-04-30",
             "type": "指数ETF", "nav": 1.075, "discount_rt": 0.3,
             "idx_incr_rt": 0.5, "pre_close": 1.076, "nav_date": "2026-04-30"},
        ]

    def _sample_sector_ranking(self):
        return [
            {"sector": "半导体", "etf_count": 2, "total_shares": 1126500,
             "total_change": 33800, "total_flow": 50000, "avg_change_pct": 3.5,
             "top3_concentration": 85.0},
            {"sector": "券商", "etf_count": 2, "total_shares": 4933729,
             "total_change": 72900, "total_flow": 80000, "avg_change_pct": 0.3,
             "top3_concentration": 72.0},
        ]

    def _sample_signals(self):
        return [
            {"sector": "半导体", "etf_count": 2, "建仓信号": 1, "抱团信号": 0,
             "出货信号": 0, "弱势": 0, "分歧度": 0.12,
             "5日累计份额(亿)": 0.3, "10日累计份额(亿)": 0.5, "综合评分": 3,
             "新出现": 1, "加速": 0, "消退": 0, "转出货": 0,
             "转入震荡": 0, "转入弱势": 0, "转为抱团": 0, "出货中止": 0, "其他变化": 0},
            {"sector": "券商", "etf_count": 2, "建仓信号": 0, "抱团信号": 0,
             "出货信号": 0, "弱势": 1, "分歧度": 0.0,
             "5日累计份额(亿)": -0.1, "10日累计份额(亿)": -0.2, "综合评分": -1,
             "新出现": 0, "加速": 0, "消退": 0, "转出货": 0,
             "转入震荡": 0, "转入弱势": 0, "转为抱团": 0, "出货中止": 0, "其他变化": 0},
        ]

    def _sample_etf_signals(self):
        return [
            {"code": "512480", "name": "半导体ETF", "sector": "半导体",
             "pattern": "建仓早期", "signal_change": "新出现", "premium_signal": "折价增仓",
             "change_pct_3d": 1.5, "change_pct_10d": 3.2,
             "rolling": {"2日": 0.5, "3日": 1.16, "4日": 1.8,
                         "5日": 3.38, "10日": 5.2, "20日": 8.1}},
            {"code": "512880", "name": "证券ETF", "sector": "券商",
             "pattern": "震荡", "signal_change": "", "premium_signal": "",
             "change_pct_3d": -0.2, "change_pct_10d": 0.5,
             "rolling": {"2日": -0.1, "3日": -0.3, "4日": 0.1,
                         "5日": 0.5, "10日": 1.2, "20日": 2.5}},
        ]

    def _sample_rolling(self):
        return [
            {"sector": "半导体", "etf_count": 2, "days": 5,
             "total_change_wan": 33800, "total_change_yi": 3.38,
             "total_flow": 500000000, "total_flow_yuan": 500000000,
             "total_flow_yi": 5.0, "change_rate_pct": 1.5},
            {"sector": "券商", "etf_count": 2, "days": 5,
             "total_change_wan": 72900, "total_change_yi": 7.29,
             "total_flow": 800000000, "total_flow_yuan": 800000000,
             "total_flow_yi": 8.0, "change_rate_pct": -0.8},
        ]

    def test_daily_quick_report(self):
        """测试每日快报"""
        daily_data = self._sample_daily_data()
        sector_ranking = self._sample_sector_ranking()
        signals = self._sample_signals()

        report = self.reporter.build_daily_quick(daily_data, sector_ranking, signals)
        self.assertIsNotNone(report)
        self.assertIn("ETF", report)
        self.assertIn("半导体", report)
        self.assertIn("券商", report)

    def test_daily_quick_report_all_sectors_shown(self):
        """验证信号榜全量展示（无评分过滤）"""
        sector_ranking = self._sample_sector_ranking()
        signals = self._sample_signals()
        report = self.reporter.build_daily_quick(
            self._sample_daily_data(), sector_ranking, signals
        )
        # 评分 -1 的券商板块也应出现在报告中
        self.assertIn("券商", report)
        self.assertNotIn("已省略", report)

    def test_save_sector_ranking_csv(self):
        """测试板块排行CSV保存及内容正确性"""
        rolling = self._sample_rolling()
        self.reporter.save_sector_ranking_csv(rolling, "2026-04-30")
        csv_path = os.path.join(config.CSV_DIR, "sector_ranking_2026-04-30.csv")
        self.assertTrue(os.path.exists(csv_path))

        with open(csv_path, 'r', encoding='utf-8-sig') as f:
            reader = csv.reader(f)
            rows = list(reader)
        self.assertEqual(len(rows), 3)  # header + 2 sectors
        self.assertEqual(rows[0][0], "板块")  # header first col
        self.assertEqual(rows[1][0], "半导体")
        self.assertEqual(rows[2][0], "券商")

    def test_save_text_report(self):
        """测试文本报告保存"""
        path = save_text_report("test report", "test_report.txt")
        self.assertTrue(os.path.exists(path))
        with open(path, 'r') as f:
            content = f.read()
        self.assertEqual(content, "test report")
        os.unlink(path)

    def test_save_daily_quick_csv(self):
        """测试每日快报CSV导出（6区合一）"""
        self.reporter.save_daily_quick_csv(
            "2026-04-30",
            self._sample_daily_data(),
            self._sample_sector_ranking(),
            rolling_5d=self._sample_rolling(),
            rolling_10d=self._sample_rolling(),
            signals=self._sample_signals(),
            etf_signals=self._sample_etf_signals(),
        )
        csv_path = os.path.join(config.CSV_DIR, "daily_quick_2026-04-30.csv")
        self.assertTrue(os.path.exists(csv_path))

        with open(csv_path, 'r', encoding='utf-8-sig') as f:
            reader = csv.reader(f)
            rows = list(reader)
        self.assertGreater(len(rows), 5)

        # 验证section列标识
        sections = set(r[0] for r in rows if r[0] not in ('section', ''))
        expected = {'市场概览', '板块排行'}
        self.assertTrue(expected.issubset(sections), f"缺少section: {expected - sections}")

    def test_save_etf_signals_csv(self):
        """测试ETF信号明细CSV导出（全量无过滤）"""
        self.reporter.save_etf_signals_csv(
            "2026-04-30",
            self._sample_etf_signals(),
        )
        csv_path = os.path.join(config.CSV_DIR, "etf_signals_2026-04-30.csv")
        self.assertTrue(os.path.exists(csv_path))

        with open(csv_path, 'r', encoding='utf-8-sig') as f:
            reader = csv.reader(f)
            rows = list(reader)
        # header + 2 ETFs
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0][0], "代码")
        self.assertEqual(rows[1][4], "+0.50")  # 2日累计
        self.assertEqual(rows[2][3], "震荡")    # 信号类型


if __name__ == "__main__":
    unittest.main()
