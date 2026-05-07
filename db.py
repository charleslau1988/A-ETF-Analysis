# -*- coding: utf-8 -*-
"""
数据库层：SQLite 持久化，支持增量 upsert 和灵活查询。
"""

import sqlite3
import logging
from typing import Optional, List, Dict, Any
from collections import defaultdict
from datetime import datetime

from config import DB_PATH

logger = logging.getLogger(__name__)

# ============ 建表 DDL ============

CREATE_INFO_TABLE = """
CREATE TABLE IF NOT EXISTS etf_info (
    "ETF代码"      TEXT PRIMARY KEY,
    "ETF名称"      TEXT,
    "ETF类型"      TEXT,
    "所属板块"     TEXT DEFAULT '其他',
    "管理人"       TEXT,
    "跟踪指数"     TEXT,
    "管理费率"     REAL DEFAULT 0,
    "托管费率"     REAL DEFAULT 0,
    "交易费率"     REAL DEFAULT 0,
    "最小申赎单位" TEXT,
    "是否T+0"      TEXT,
    "更新时间"     TEXT
)
"""

CREATE_DAILY_TABLE = """
CREATE TABLE IF NOT EXISTS etf_daily (
    "ETF代码"       TEXT NOT NULL,
    "日期"          TEXT NOT NULL,
    "总份额(万份)"  REAL,
    "份额变动(万份)" REAL,
    "份额变动率%"   REAL,
    "现价"          REAL,
    "昨收价"        REAL,
    "ETF涨跌幅%"    REAL,
    "成交额(万)"    REAL,
    "基金净值"      REAL,
    "净值日期"      TEXT,
    "折溢价率%"     REAL,
    "指数涨跌幅%"   REAL,
    PRIMARY KEY ("ETF代码", "日期")
)
"""

CREATE_SECTOR_TABLE = """
CREATE TABLE IF NOT EXISTS sector_stats (
    "所属板块"     TEXT NOT NULL,
    "日期"         TEXT NOT NULL,
    "ETF数量"      INTEGER DEFAULT 0,
    "总份额(万份)" REAL DEFAULT 0,
    "份额变动(万份)" REAL DEFAULT 0,
    "资金流入(元)" REAL DEFAULT 0,
    "平均涨跌幅%"  REAL DEFAULT 0,
    PRIMARY KEY ("所属板块", "日期")
)
"""

CREATE_INDEX_SQL = [
    "CREATE INDEX IF NOT EXISTS idx_daily_date ON etf_daily(日期)",
    "CREATE INDEX IF NOT EXISTS idx_daily_code ON etf_daily(ETF代码)",
    "CREATE INDEX IF NOT EXISTS idx_sector_date ON sector_stats(日期)",
]


class Database:
    """SQLite 数据库封装（持久连接，避免每次查询建连）"""

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self._conn: Optional[sqlite3.Connection] = None
        self._init_db()

    def close(self):
        """关闭数据库连接，释放资源"""
        if self._conn:
            self._conn.close()
            self._conn = None

    def __enter__(self):
        """支持 with 语句上下文管理"""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """退出上下文时自动关闭连接"""
        self.close()
        return False

    def __del__(self):
        """析构时确保连接关闭（最后保障）"""
        try:
            self.close()
        except Exception:
            pass

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def _init_db(self):
        """建表"""
        conn = self._get_conn()
        conn.execute(CREATE_INFO_TABLE)
        conn.execute(CREATE_DAILY_TABLE)
        conn.execute(CREATE_SECTOR_TABLE)
        for idx in CREATE_INDEX_SQL:
            conn.execute(idx)
        conn.commit()
        logger.info(f"数据库初始化完成: {self.db_path}")

    # ==================== ETF 信息 ====================

    def upsert_etf_info(self, records: List[Dict[str, Any]]):
        """批量写入/更新 ETF 基本信息"""
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        tuples = [
            (
                r.get('code', ''),
                r.get('name', ''),
                r.get('type', ''),
                r.get('sector', '其他'),
                r.get('issuer', ''),
                r.get('index_name', ''),
                float(r.get('fee', 0)),
                float(r.get('m_fee', 0)),
                float(r.get('t_fee', 0)),
                r.get('creation_unit', ''),
                r.get('t0', ''),
                now,
            )
            for r in records
        ]
        # 位置插入，不指定列名
        conn = self._get_conn()
        conn.executemany(
            """INSERT OR REPLACE INTO etf_info
               ("ETF代码", "ETF名称", "ETF类型", "所属板块", "管理人", "跟踪指数",
                "管理费率", "托管费率", "交易费率", "最小申赎单位", "是否T+0", "更新时间")
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            tuples
        )
        conn.commit()

    # ==================== 日频数据 ====================

    def upsert_daily(self, records: List[Dict[str, Any]]):
        """批量写入日频份额数据"""
        tuples = [
            (
                r.get('code', ''),
                r.get('date', ''),
                float(r.get('shares', 0)),
                float(r.get('shares_change', 0)),
                float(r.get('change_rate', 0)),
                float(r.get('price', 0)),
                float(r.get('pre_close', 0)),
                float(r.get('change_pct', 0)),
                float(r.get('volume', 0)),
                float(r.get('nav', 0)),
                r.get('nav_date', ''),
                float(r.get('discount_rt', 0)),
                float(r.get('idx_incr_rt', 0)),
            )
            for r in records
        ]
        # 位置插入，不指定列名
        conn = self._get_conn()
        conn.executemany(
            """INSERT OR REPLACE INTO etf_daily
               ("ETF代码", "日期", "总份额(万份)", "份额变动(万份)", "份额变动率%",
                "现价", "昨收价", "ETF涨跌幅%", "成交额(万)", "基金净值",
                "净值日期", "折溢价率%", "指数涨跌幅%")
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            tuples
        )
        conn.commit()

    # ==================== 查询接口 ====================

    def get_latest_date(self) -> Optional[str]:
        """获取数据库中最新的数据日期"""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT MAX(日期) as max_date FROM etf_daily"
        ).fetchone()
        return row['max_date'] if row and row['max_date'] else None

    def get_etf_date_range(self, code: str) -> (Optional[str], Optional[str]):
        """获取某只ETF的数据日期范围"""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT MIN(日期) as s, MAX(日期) as e FROM etf_daily WHERE ETF代码=?",
            (code,)
        ).fetchone()
        return (row['s'], row['e']) if row else (None, None)

    def get_daily_by_date(self, date: str) -> List[Dict]:
        """获取指定日期的全量ETF数据"""
        conn = self._get_conn()
        rows = conn.execute(
            """SELECT d.*, i.ETF名称, i.所属板块, i.ETF类型, i.跟踪指数
               FROM etf_daily d
               LEFT JOIN etf_info i ON d.ETF代码 = i.ETF代码
               WHERE d.日期 = ?""",
            (date,)
        ).fetchall()
        result = []
        for r in rows:
            result.append({
                'code':        r[0], 
                'date': r[1], 
                'shares': float(r[2]) if r[2] else 0,
                'shares_change': float(r[3]) if r[3] else 0,
                'change_rate': float(r[4]) if r[4] else 0,
                'price': float(r[5]) if r[5] else 0,
                'pre_close': float(r[6]) if r[6] else 0,
                'change_pct': float(r[7]) if r[7] else 0,
                'volume': float(r[8]) if r[8] else 0,
                'nav': float(r[9]) if r[9] else 0,
                'nav_date': r[10],
                'discount_rt': float(r[11]) if r[11] else 0,
                'idx_incr_rt': float(r[12]) if r[12] else 0,
                'name': r[13] or '', 
                'sector': r[14] or '其他',
                'type': r[15] or '', 
                'index_name': r[16] or '',
            })
        return result

    def get_daily_by_dates(self, dates: List[str]) -> Dict[str, List[Dict]]:
        """批量获取多个日期的全量ETF数据，按 date → [records] 分组返回"""
        if not dates:
            return {}
        placeholders = ','.join(['?'] * len(dates))
        conn = self._get_conn()
        rows = conn.execute(
            f"""SELECT d.*, i.ETF名称, i.所属板块, i.ETF类型, i.跟踪指数
            FROM etf_daily d
            LEFT JOIN etf_info i ON d.ETF代码 = i.ETF代码
            WHERE d.日期 IN ({placeholders})""",
            dates
        ).fetchall()
        result = defaultdict(list)
        for r in rows:
            rec = {
                'code': r[0], 
                'date': r[1], 
                'shares': float(r[2]) if r[2] else 0,
                'shares_change': float(r[3]) if r[3] else 0,
                'change_rate': float(r[4]) if r[4] else 0,
                'price': float(r[5]) if r[5] else 0,
                'pre_close': float(r[6]) if r[6] else 0,
                'change_pct': float(r[7]) if r[7] else 0,
                'volume': float(r[8]) if r[8] else 0,
                'nav': float(r[9]) if r[9] else 0,
                'nav_date': r[10],
                'discount_rt': float(r[11]) if r[11] else 0,
                'idx_incr_rt': float(r[12]) if r[12] else 0,
                'name': r[13] or '', 
                'sector': r[14] or '其他',
                'type': r[15] or '', 
                'index_name': r[16] or '',
            }
            result[r['日期']].append(rec)
        return dict(result)

    def get_rolling_data(self, code: str, days: int) -> List[Dict]:
        """获取某只ETF最近N天的数据（按日期降序）"""
        conn = self._get_conn()
        rows = conn.execute(
            """SELECT * FROM etf_daily
               WHERE ETF代码 = ?
               ORDER BY 日期 DESC
               LIMIT ?""",
            (code, days)
        ).fetchall()
        result = []
        for r in rows:
            result.append({
                'code': r[0], 'date': r[1],
                'shares': float(r[2]) if r[2] else 0,
                'shares_change': float(r[3]) if r[3] else 0,
                'change_rate': float(r[4]) if r[4] else 0,
                'price': float(r[5]) if r[5] else 0,
                'pre_close': float(r[6]) if r[6] else 0,
                'change_pct': float(r[7]) if r[7] else 0,
                'volume': float(r[8]) if r[8] else 0,
                'nav': float(r[9]) if r[9] else 0,
                'nav_date': r[10],
                'discount_rt': float(r[11]) if r[11] else 0,
                'idx_incr_rt': float(r[12]) if r[12] else 0,
            })
        return result

    def get_sector_daily(self, sector: str, date: str) -> List[Dict]:
        """获取某板块在指定日期的所有ETF数据"""
        conn = self._get_conn()
        rows = conn.execute(
            """SELECT d.*, i.ETF名称, i.所属板块
               FROM etf_daily d
               JOIN etf_info i ON d.ETF代码 = i.ETF代码
               WHERE i.所属板块 = ? AND d.日期 = ?""",
            (sector, date)
        ).fetchall()
        result = []
        for r in rows:
            result.append({
                'code': r[0], 'date': r[1],
                'shares': float(r[2]) if r[2] else 0,
                'shares_change': float(r[3]) if r[3] else 0,
                'change_rate': float(r[4]) if r[4] else 0,
                'price': float(r[5]) if r[5] else 0,
                'pre_close': float(r[6]) if r[6] else 0,
                'change_pct': float(r[7]) if r[7] else 0,
                'volume': float(r[8]) if r[8] else 0,
                'nav': float(r[9]) if r[9] else 0,
                'nav_date': r[10],
                'discount_rt': float(r[11]) if r[11] else 0,
                'idx_incr_rt': float(r[12]) if r[12] else 0,
                'name': r[13] or '', 'sector': r[14] or '其他',
            })
        return result

    def get_all_sectors(self) -> List[str]:
        """获取所有板块列表"""
        conn = self._get_conn()
        rows = conn.execute(
            "SELECT DISTINCT 所属板块 FROM etf_info WHERE 所属板块 != '其他'"
        ).fetchall()
        return sorted([r['所属板块'] for r in rows])

    def get_all_etf_codes(self) -> List[str]:
        """获取数据库中所有ETF代码"""
        conn = self._get_conn()
        rows = conn.execute("SELECT ETF代码 FROM etf_info").fetchall()
        return [r['ETF代码'] for r in rows]

    def get_etf_sector(self, code: str) -> str:
        """查询单只ETF所属板块"""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT 所属板块 FROM etf_info WHERE ETF代码=?", (code,)
        ).fetchone()
        return row['所属板块'] if row else '其他'

    def get_etf_name(self, code: str) -> str:
        """查询单只ETF名称"""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT ETF名称 FROM etf_info WHERE ETF代码=?", (code,)
        ).fetchone()
        return row['ETF名称'] if row else ''

    def get_etf_codes_by_sector(self, sector: str) -> List[str]:
        """获取某板块下所有ETF代码"""
        conn = self._get_conn()
        rows = conn.execute(
            "SELECT ETF代码 FROM etf_info WHERE 所属板块 = ?", (sector,)
        ).fetchall()
        return [r['ETF代码'] for r in rows]

    def get_available_dates(self) -> List[str]:
        """获取数据库中有数据的日期列表（降序）"""
        conn = self._get_conn()
        rows = conn.execute(
            "SELECT DISTINCT 日期 FROM etf_daily ORDER BY 日期 DESC"
        ).fetchall()
        return [r['日期'] for r in rows]

    # ==================== 批量查询 ====================

    def get_codes_with_few_daily_records(self, min_records: int = 10) -> List[str]:
        """
        获取 etf_daily 中数据天数少于 min_records 的ETF代码。
        替代 N+1 的 per-ETF 查询。
        """
        conn = self._get_conn()
        rows = conn.execute(
            """SELECT i.ETF代码 FROM etf_info i
               LEFT JOIN etf_daily d ON i.ETF代码 = d.ETF代码
               GROUP BY i.ETF代码
               HAVING COUNT(d.日期) < ?""",
            (min_records,)
        ).fetchall()
        return [r['ETF代码'] for r in rows]

    # ==================== 板块统计 ====================

    def upsert_sector_stats(self, records: List[Dict]):
        """写入板块汇总统计"""
        tuples = [
            (
                r.get('sector', ''),
                r.get('date', ''),
                r.get('etf_count', 0),
                r.get('total_shares', 0),
                r.get('total_change', 0),
                r.get('total_flow', 0),
                r.get('avg_change_pct', 0),
            )
            for r in records
        ]
        conn = self._get_conn()
        conn.executemany(
            """INSERT OR REPLACE INTO sector_stats
               ("所属板块", "日期", "ETF数量", "总份额(万份)", "份额变动(万份)",
                "资金流入(元)", "平均涨跌幅%")
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            tuples
        )
        conn.commit()

    def get_sector_rolling(self, sector: str, days: int = 5) -> List[Dict]:
        """获取某板块最近N天的日统计数据（降序）"""
        conn = self._get_conn()
        rows = conn.execute(
            """SELECT * FROM sector_stats
               WHERE 所属板块 = ?
               ORDER BY 日期 DESC
               LIMIT ?""",
            (sector, days)
        ).fetchall()
        result = []
        for r in rows:
            result.append({
                'sector': r[0], 'date': r[1],
                'etf_count': r[2], 'total_shares': float(r[3]) if r[3] else 0,
                'total_change': float(r[4]) if r[4] else 0,
                'total_flow': float(r[5]) if r[5] else 0,
                'avg_change_pct': float(r[6]) if r[6] else 0,
            })
        return result

    # ==================== 数据统计 ====================

    def get_record_count(self) -> Dict:
        """获取数据概览"""
        conn = self._get_conn()
        info = conn.execute("SELECT COUNT(*) as c FROM etf_info").fetchone()
        daily = conn.execute("SELECT COUNT(*) as c FROM etf_daily").fetchone()
        dates = conn.execute(
            "SELECT COUNT(DISTINCT 日期) as c FROM etf_daily"
        ).fetchone()
        sectors = conn.execute(
            "SELECT COUNT(DISTINCT 所属板块) as c FROM etf_info WHERE 所属板块 != '其他'"
        ).fetchone()
        return {
            "etf_count": info['c'],
            "daily_records": daily['c'],
            "date_count": dates['c'],
            "sector_count": sectors['c'],
        }

    # ==================== 数据一致性校验 ====================

    def check_data_integrity(self) -> Dict:
        """检查数据一致性：etf_daily 中有多少 ETF 缺少 etf_info 记录"""
        conn = self._get_conn()
        orphan = conn.execute(
            "SELECT COUNT(*) FROM etf_daily d LEFT JOIN etf_info i ON d.ETF代码=i.ETF代码 WHERE i.ETF代码 IS NULL"
        ).fetchone()[0]
        total_daily = conn.execute("SELECT COUNT(*) FROM etf_daily").fetchone()[0]
        total_info = conn.execute("SELECT COUNT(*) FROM etf_info").fetchone()[0]
        return {
            'orphan_daily_records': orphan,
            'total_daily_records': total_daily,
            'total_info_records': total_info,
            'integrity_ok': orphan == 0,
        }
