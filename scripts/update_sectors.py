#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
一次性脚本：根据 sectors.yaml 的最新配置，刷新数据库中所有ETF的板块归属。

用法: python scripts/update_sectors.py

工作原理：
  1. 读取 sectors.yaml 的最新映射
  2. 对 etf_info 表中每只ETF重新计算所属板块
  3. 更新变更的板块归属
  4. 清除旧的 sector_stats（下次运行 main.py 时重建）
"""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__))))

import sqlite3
import logging
from config import DB_PATH, get_sector

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def main():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN")

    rows = conn.execute(
        "SELECT ETF代码, ETF名称, 跟踪指数, 所属板块 FROM etf_info"
    ).fetchall()

    updated = 0
    unchanged = 0
    for r in rows:
        code = r['ETF代码']
        name = r['ETF名称'] or ''
        index_name = r['跟踪指数'] or ''
        old_sector = r['所属板块'] or ''
        new_sector = get_sector(code, name or index_name)

        if new_sector != old_sector:
            conn.execute(
                "UPDATE etf_info SET 所属板块 = ? WHERE ETF代码 = ?",
                (new_sector, code)
            )
            logger.info(f"  [{code}] {name:<16} {old_sector:<8} → {new_sector}")
            updated += 1
        else:
            unchanged += 1

    deleted = conn.execute("DELETE FROM sector_stats").rowcount
    conn.commit()
    conn.close()

    logger.info(f"\n完成: {updated} 只更新, {unchanged} 只无变化, {deleted} 条板块统计已清除")
    logger.info("板块统计已清除，下次运行 python main.py 时自动重建")


if __name__ == "__main__":
    main()
