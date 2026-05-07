# -*- coding: utf-8 -*-
"""测试数据库层"""

import os
import sys
import unittest
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from db import Database


class TestDatabase(unittest.TestCase):
    """数据库层单元测试"""

    def setUp(self):
        """每个测试前创建临时数据库"""
        self.db_path = tempfile.mktemp(suffix=".db")
        self.db = Database(self.db_path)

    def tearDown(self):
        """清理临时文件"""
        try:
            os.unlink(self.db_path)
        except PermissionError:
            pass

    def test_init_creates_tables(self):
        """测试建表"""
        conn = self.db._get_conn()
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        table_names = [r['name'] for r in tables]
        self.assertIn("etf_info", table_names)
        self.assertIn("etf_daily", table_names)
        self.assertIn("sector_stats", table_names)

    def test_upsert_etf_info(self):
        """测试ETF基本信息写入"""
        records = [
            {"code": "512480", "name": "半导体ETF", "type": "指数ETF",
             "sector": "半导体", "issuer": "国联安", "index_name": "半导体指数",
             "fee": 0.6, "m_fee": 0.5, "t_fee": 0.1,
             "creation_unit": "100", "t0": "N"},
        ]
        self.db.upsert_etf_info(records)

        conn = self.db._get_conn()
        row = conn.execute("SELECT * FROM etf_info WHERE ETF代码='512480'").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row['ETF名称'], "半导体ETF")
        self.assertEqual(row['所属板块'], "半导体")

    def test_upsert_daily(self):
        """测试日频数据写入"""
        # 先写入info
        self.db.upsert_etf_info([
            {"code": "512480", "name": "半导体ETF", "type": "指数ETF",
             "sector": "半导体", "issuer": "", "index_name": "",
             "fee": 0, "m_fee": 0, "t_fee": 0,
             "creation_unit": "", "t0": ""},
        ])

        records = [
            {"code": "512480", "date": "2026-04-30",
             "shares": 1126500, "shares_change": 11600, "change_rate": 1.04,
             "price": 1.817, "pre_close": 1.732, "change_pct": 6.52,
             "volume": 230815, "nav": 1.812, "nav_date": "2026-04-30",
             "discount_rt": 0.5, "idx_incr_rt": 1.2},
        ]
        self.db.upsert_daily(records)

        conn = self.db._get_conn()
        row = conn.execute(
            "SELECT * FROM etf_daily WHERE ETF代码='512480' AND 日期='2026-04-30'"
        ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row['总份额(万份)'], 1126500)
        self.assertEqual(row['份额变动(万份)'], 11600)

    def test_upsert_daily_upsert(self):
        """测试upsert覆盖"""
        rec = {"code": "512480", "date": "2026-04-30",
               "shares": 100, "shares_change": 10, "change_rate": 1,
               "price": 1, "pre_close": 1, "change_pct": 0,
               "volume": 100, "nav": 1, "nav_date": "2026-04-30",
               "discount_rt": 0, "idx_incr_rt": 0}
        self.db.upsert_daily([rec])

        # 更新
        rec["shares"] = 200
        self.db.upsert_daily([rec])

        conn = self.db._get_conn()
        row = conn.execute(
            'SELECT "总份额(万份)" as shares FROM etf_daily WHERE ETF代码=\'512480\' AND 日期=\'2026-04-30\''
        ).fetchone()
        self.assertEqual(row['shares'], 200)

    def test_get_latest_date_empty(self):
        """测试空数据库返回None"""
        self.assertIsNone(self.db.get_latest_date())

    def test_get_latest_date(self):
        """测试获取最新日期"""
        self.db.upsert_daily([
            {"code": "512480", "date": "2026-04-29",
             "shares": 100, "shares_change": 0, "change_rate": 0,
             "price": 1, "pre_close": 1, "change_pct": 0,
             "volume": 0, "nav": 1, "nav_date": "", "discount_rt": 0, "idx_incr_rt": 0},
            {"code": "512480", "date": "2026-04-30",
             "shares": 200, "shares_change": 0, "change_rate": 0,
             "price": 1, "pre_close": 1, "change_pct": 0,
             "volume": 0, "nav": 1, "nav_date": "", "discount_rt": 0, "idx_incr_rt": 0},
        ])
        self.assertEqual(self.db.get_latest_date(), "2026-04-30")

    def test_get_available_dates(self):
        """测试获取日期列表"""
        self.db.upsert_daily([
            {"code": "512480", "date": "2026-04-28",
             "shares": 100, "shares_change": 0, "change_rate": 0,
             "price": 1, "pre_close": 1, "change_pct": 0,
             "volume": 0, "nav": 1, "nav_date": "", "discount_rt": 0, "idx_incr_rt": 0},
            {"code": "512480", "date": "2026-04-29",
             "shares": 200, "shares_change": 0, "change_rate": 0,
             "price": 1, "pre_close": 1, "change_pct": 0,
             "volume": 0, "nav": 1, "nav_date": "", "discount_rt": 0, "idx_incr_rt": 0},
        ])
        dates = self.db.get_available_dates()
        self.assertEqual(len(dates), 2)
        self.assertEqual(dates[0], "2026-04-29")  # 降序

    def test_get_daily_by_date(self):
        """测试按日期查询"""
        self.db.upsert_etf_info([
            {"code": "A", "name": "ETF A", "type": "", "sector": "板块A",
             "issuer": "", "index_name": "", "fee": 0, "m_fee": 0, "t_fee": 0,
             "creation_unit": "", "t0": ""},
            {"code": "B", "name": "ETF B", "type": "", "sector": "板块B",
             "issuer": "", "index_name": "", "fee": 0, "m_fee": 0, "t_fee": 0,
             "creation_unit": "", "t0": ""},
        ])
        rec = lambda c, d: {"code": c, "date": d, "shares": 100,
                            "shares_change": 0, "change_rate": 0, "price": 1,
                            "pre_close": 1, "change_pct": 0, "volume": 0,
                            "nav": 1, "nav_date": "", "discount_rt": 0, "idx_incr_rt": 0}
        self.db.upsert_daily([rec("A", "2026-04-30"), rec("B", "2026-04-30")])

        data = self.db.get_daily_by_date("2026-04-30")
        self.assertEqual(len(data), 2)

    def test_get_rolling_data(self):
        """测试滚动数据查询"""
        for i, day in enumerate(["2026-04-28", "2026-04-29", "2026-04-30"]):
            self.db.upsert_daily([{
                "code": "512480", "date": day,
                "shares": 100 + i * 10, "shares_change": 10,
                "change_rate": 1, "price": 1.5 + i * 0.1,
                "pre_close": 1.4, "change_pct": 1,
                "volume": 1000, "nav": 1.45, "nav_date": day,
                "discount_rt": 0, "idx_incr_rt": 0.5,
            }])
        rolling = self.db.get_rolling_data("512480", 3)
        self.assertEqual(len(rolling), 3)
        # 降序
        self.assertEqual(rolling[0]['date'], "2026-04-30")

    def test_record_count(self):
        """测试统计"""
        stats = self.db.get_record_count()
        self.assertIn('etf_count', stats)
        self.assertIn('daily_records', stats)

    def test_get_all_sectors(self):
        """测试获取板块列表"""
        records = [
            {"code": "A", "name": "A", "type": "", "sector": "半导体",
             "issuer": "", "index_name": "", "fee": 0, "m_fee": 0, "t_fee": 0,
             "creation_unit": "", "t0": ""},
            {"code": "B", "name": "B", "type": "", "sector": "券商",
             "issuer": "", "index_name": "", "fee": 0, "m_fee": 0, "t_fee": 0,
             "creation_unit": "", "t0": ""},
        ]
        self.db.upsert_etf_info(records)
        sectors = self.db.get_all_sectors()
        self.assertIn("半导体", sectors)
        self.assertIn("券商", sectors)


if __name__ == "__main__":
    unittest.main()
