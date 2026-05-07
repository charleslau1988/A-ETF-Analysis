# -*- coding: utf-8 -*-
"""测试分析引擎"""

import os
import sys
import unittest
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from db import Database
from analyzer import Analyzer


class TestAnalyzer(unittest.TestCase):
    """分析引擎单元测试"""

    def setUp(self):
        self.db_path = tempfile.mktemp(suffix=".db")
        self.db = Database(self.db_path)
        self.analyzer = Analyzer(self.db)

        # 准备测试数据
        self._seed_data()

    def tearDown(self):
        try:
            os.unlink(self.db_path)
        except PermissionError:
            pass

    def _seed_data(self):
        """写入测试数据"""
        info_records = [
            {"code": "512480", "name": "半导体ETF", "type": "指数ETF",
             "sector": "半导体", "issuer": "国联安", "index_name": "半导体指数",
             "fee": 0.6, "m_fee": 0.5, "t_fee": 0.1,
             "creation_unit": "100", "t0": "N"},
            {"code": "588200", "name": "科创芯片ETF", "type": "指数ETF",
             "sector": "半导体", "issuer": "嘉实", "index_name": "科创芯片",
             "fee": 0.6, "m_fee": 0.5, "t_fee": 0.1,
             "creation_unit": "300", "t0": "N"},
            {"code": "512880", "name": "证券ETF", "type": "指数ETF",
             "sector": "券商", "issuer": "国泰", "index_name": "证券公司",
             "fee": 0.6, "m_fee": 0.5, "t_fee": 0.1,
             "creation_unit": "100", "t0": "N"},
            {"code": "512000", "name": "券商ETF", "type": "指数ETF",
             "sector": "券商", "issuer": "华宝", "index_name": "证券公司",
             "fee": 0.6, "m_fee": 0.5, "t_fee": 0.1,
             "creation_unit": "60", "t0": "N"},
        ]
        self.db.upsert_etf_info(info_records)

        # 写入多日数据
        dates_data = {
            "2026-04-28": {
                "512480": (1127400, -29400, 1.735),
                "588200": (1418900, -15000, 2.899),
                "512880": (4907029, -5000, 1.076),
                "512000": (6814624, -10000, 0.514),
            },
            "2026-04-29": {
                "512480": (1114900, -12400, 1.732),
                "588200": (1418900, 0, 2.899),
                "512880": (4907029, 26700, 1.076),
                "512000": (6814624, 0, 0.514),
            },
            "2026-04-30": {
                "512480": (1126500, 11600, 1.817),
                "588200": (1440989, 22200, 3.088),
                "512880": (4933729, 26700, 1.078),
                "512000": (6860824, 46200, 0.516),
            },
        }

        for date, etfs in dates_data.items():
            daily_records = []
            for code, (shares, change, price) in etfs.items():
                daily_records.append({
                    "code": code, "date": date,
                    "shares": shares, "shares_change": change,
                    "change_rate": change / shares * 100 if shares else 0,
                    "price": price, "pre_close": price * 0.99,
                    "change_pct": 1.0, "volume": 100000,
                    "nav": price * 0.99, "nav_date": date,
                    "discount_rt": 0.5, "idx_incr_rt": 0.5,
                })
            self.db.upsert_daily(daily_records)

    def test_aggregate_sector_daily(self):
        """测试单日板块聚合"""
        result = self.analyzer.aggregate_sector_daily("2026-04-30")
        sector_map = {r['sector']: r for r in result}

        # 半导体
        self.assertIn("半导体", sector_map)
        sem = sector_map["半导体"]
        self.assertEqual(sem['etf_count'], 2)
        expected_change = 11600 + 22200  # 512480 + 588200
        self.assertEqual(sem['total_change'], expected_change)
        self.assertIn('top3_concentration', sem)

        # 券商
        self.assertIn("券商", sector_map)
        bro = sector_map["券商"]
        self.assertEqual(bro['etf_count'], 2)

    def test_aggregate_all_sectors_rolling(self):
        """测试多日滚动聚合"""
        result = self.analyzer.aggregate_all_sectors_rolling("2026-04-30", 3)
        sector_map = {r['sector']: r for r in result}

        self.assertIn("半导体", sector_map)
        sem = sector_map["半导体"]
        # 3日累计: 半导体 = 11600 + (-12400) + (-29400) = -30200 + 22200 from 588200
        # More precisely: 512480 3天变动 = 11600 + (-12400) + (-29400) = -30200
        # 588200 3天变动 = 22200 + 0 + (-15000) = 7200
        # 合计 = -23000
        self.assertIsNotNone(sem['total_change_yi'])
        self.assertEqual(sem['etf_count'], 2)

    def test_analyze_etf_trend(self):
        """测试单只ETF趋势分析"""
        trend = self.analyzer.analyze_etf_trend("512480", 5)
        self.assertIn('code', trend)
        self.assertEqual(trend['code'], "512480")
        self.assertIn('rolling', trend)
        self.assertIn('pattern', trend)

    def test_scan_all_etfs(self):
        """测试全市场扫描"""
        results = self.analyzer.scan_all_etfs(max_etfs=10)
        self.assertLessEqual(len(results), 10)
        for r in results:
            self.assertIn('pattern', r)
            self.assertIn('rolling', r)


if __name__ == "__main__":
    unittest.main()
