#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
A股ETF 板块资金分析系统
========================
工作流程：
  1. 从集思录拉取全市场ETF当日数据
  2. 首次运行时回填核心板块ETF的50天历史
  3. 存储到SQLite数据库
  4. 板块聚合 + 滚动计算 + 信号识别
  5. 生成报告（文本 + CSV）

用法:
  python main.py                     # 正常运行（拉取+分析+报告）
  python main.py --skip-fetch        # 仅分析已有最新数据
  python main.py --date 2026-04-30   # 分析指定日期
  python main.py --date 2026-04-30 --skip-fetch  # 从DB读取指定日期分析
  python main.py --backfill          # 强制回填历史数据
  python main.py --info              # 查看数据库概览
"""

import sys
import os
import argparse
import logging
from typing import List
from datetime import datetime

import config
from db import Database
from analyzer import Analyzer
from fetcher import (
    create_session, verify_cookie,
    fetch_all_etfs, parse_list_data,
    fetch_etfs_history,
)
from reporter import Reporter, save_text_report, _filter_core

# ============ 日志配置 ============

def setup_logging():
    log_file = os.path.join(config.LOGS_DIR, f"etf_{config.today_str()}.log")
    fmt = "%(asctime)s [%(levelname)s] %(message)s"
    logging.basicConfig(
        level=logging.INFO,
        format=fmt,
        handlers=[
            logging.FileHandler(log_file, encoding='utf-8'),
            logging.StreamHandler(sys.stdout),
        ]
    )

logger = logging.getLogger(__name__)


# ============ 数据获取流程 ============

def run_fetch(db: Database) -> tuple:
    """
    执行数据获取：
      - 列表API：全市场当日数据
      - 存入 etf_info 和 etf_daily
    返回 (info_records, daily_records)
    """
    logger.info("=" * 50)
    logger.info("步骤1: 拉取集思录全市场数据")
    logger.info("=" * 50)

    session = create_session()

    if not verify_cookie(session):
        logger.error("Cookie 已过期！请更新 config.py 中的 COOKIES")
        logger.error("或者运行 refresh_cookie.py 自动刷新")
        return [], []

    raw_etfs = fetch_all_etfs(session)
    if not raw_etfs:
        logger.error("未能获取数据")
        return [], []

    logger.info(f"合计: {len(raw_etfs)} 只ETF")

    # 解析
    parsed = parse_list_data(raw_etfs)

    # 分离 info 和 daily
    info_records = []
    daily_records = []
    for p in parsed:
        info_records.append({
            'code': p['code'],
            'name': p['name'],
            'type': p['type'],
            'sector': p['sector'],
            'issuer': p['issuer'],
            'index_name': p['index_name'],
            'fee': p['fee'],
            'm_fee': p['m_fee'],
            't_fee': p['t_fee'],
            'creation_unit': p['creation_unit'],
            't0': p['t0'],
        })
        daily_records.append({
            'code': p['code'],
            'date': p['date'],
            'shares': p['shares'],
            'shares_change': p['shares_change'],
            'change_rate': p['change_rate'],
            'price': p['price'],
            'pre_close': p['pre_close'],
            'change_pct': p['change_pct'],
            'volume': p['volume'],
            'nav': p['nav'],
            'nav_date': p['nav_date'],
            'discount_rt': p['discount_rt'],
            'idx_incr_rt': p['idx_incr_rt'],
        })

    # 入库
    db.upsert_etf_info(info_records)
    db.upsert_daily(daily_records)
    logger.info(f"入库完成: {len(info_records)} 条基本信息, {len(daily_records)} 条日频记录")

    return info_records, daily_records


def run_backfill(db: Database, codes: List[str] = None):
    """
    回填全市场ETF的50天历史数据。
    对数据库中数据少于10天的ETF执行。
    Args:
        codes: 需要回填的ETF代码列表。为 None 时自动查询。
    """
    logger.info("=" * 50)
    logger.info("步骤1b: 回填全市场ETF历史数据")
    logger.info("=" * 50)

    session = create_session()
    if not verify_cookie(session):
        logger.error("Cookie无效，无法回填")
        return

    to_fill = codes if codes is not None else db.get_codes_with_few_daily_records(10)

    if not to_fill:
        logger.info("所有ETF已有足够历史数据，无需回填")
        return

    logger.info(f"需要回填 {len(to_fill)} 只ETF...")

    # 批量拉取历史
    history = fetch_etfs_history(to_fill, session)

    # 写入数据库
    total_records = 0
    for code, records in history.items():
        daily_records = []
        for r in records:
            daily_records.append({
                'code': r['code'],
                'date': r['date'],
                'shares': r['shares'],
                'shares_change': r['shares_change'],
                'change_rate': r['change_rate'],
                'price': r['price'],
                'pre_close': r['pre_close'] if r.get('pre_close') is not None else 0,
                'change_pct': r['change_pct'] if r.get('change_pct') is not None else 0,
                'volume': r['volume'],
                'nav': r['nav'],
                'nav_date': r.get('nav_date', ''),
                'discount_rt': r['discount_rt'],
                'idx_incr_rt': r['idx_incr_rt'],
            })
        db.upsert_daily(daily_records)
        total_records += len(daily_records)
    # P1-2 fix: 回填后确保 etf_info 记录存在（仅当 info 不存在时写入基础记录）
    existing_codes = set(db.get_all_etf_codes())
    missing_infos = [code for code in history.keys() if code not in existing_codes]
    if missing_infos:
        logger.info(f"回填发现 {len(missing_infos)} 只ETF因缺失基本信息，自动补全...")
        info_records = []
        for code in missing_infos:
            recs = history.get(code, [])
            if recs:
                info_records.append({
                    'code': code,
                    'name': recs[0].get('name', code),
                    'type': recs[0].get('type', ''),
                    'sector': recs[0].get('sector', '\xe5\x85\xb6\xe4\xbb\x96'),
                    'issuer': '',
                    'index_name': '',
                    'fee': 0,
                    'm_fee': 0,
                    't_fee': 0,
                    'creation_unit': '',
                    't0': '',
                })
        if info_records:
            db.upsert_etf_info(info_records)
            logger.info(f"补全 {len(info_records)} 条基本信息")

    logger.info(f"回填完成: 共 {len(history)} 只ETF, {total_records} 条记录")


# ============ 分析流程 ============

def run_analysis(db: Database, date: str) -> tuple:
    """
    执行分析：
      - 板块单日聚合
      - 板块多日滚动
      - 信号识别（一次 scan_all_etfs 供双重使用）
    返回 (sector_ranking, rolling_3d, rolling_5d, rolling_10d, rolling_20d, signals, etf_signals)
    """
    logger.info("=" * 50)
    logger.info("步骤2: 分析计算")
    logger.info("=" * 50)

    analyzer = Analyzer(db)

    # 单日板块排行
    logger.info("计算单日板块聚合...")
    sector_daily = analyzer.aggregate_sector_daily(date)
    logger.info(f"  → {len(sector_daily)} 个板块")

    # 多日滚动
    logger.info("计算多日滚动...")
    rolling_3d = analyzer.aggregate_all_sectors_rolling(date, 3)
    rolling_5d = analyzer.aggregate_all_sectors_rolling(date, 5)
    rolling_10d = analyzer.aggregate_all_sectors_rolling(date, 10)
    rolling_20d = analyzer.aggregate_all_sectors_rolling(date, 20)
    logger.info(f"  3日: {len(rolling_3d)} 板块, 5日: {len(rolling_5d)} 板块, 10日: {len(rolling_10d)} 板块, 20日: {len(rolling_20d)} 板块")

    # 扫描全市场ETF趋势（一次扫描，双重使用）
    logger.info("扫描全市场ETF趋势...")
    etf_signals = analyzer.scan_all_etfs()
    logger.info(f"  → {len(etf_signals)} 只ETF有信号")

    # 板块信号聚合（传入已计算的 etf_signals，避免重复扫描）
    logger.info("计算板块信号...")
    signals = analyzer.aggregate_sector_signals(etf_signals)
    logger.info(f"  → {len(signals)} 个板块有信号")

    # 写入板块统计
    sector_stats = []
    for s in sector_daily:
        sector_stats.append({
            'sector': s['sector'],
            'date': s['date'],
            'etf_count': s['etf_count'],
            'total_shares': s['total_shares'],
            'total_change': s['total_change'],
            'total_flow': s['total_flow'],
            'avg_change_pct': s['avg_change_pct'],
        })
    db.upsert_sector_stats(sector_stats)

    return sector_daily, rolling_3d, rolling_5d, rolling_10d, rolling_20d, signals, etf_signals


# ============ 报告生成 ============

def run_report(date: str, daily_data: List, sector_daily: List,
               rolling_3d: List, rolling_5d: List, rolling_10d: List,
               rolling_20d: List, signals: List, etf_signals: List = None):
    """生成所有报告"""
    logger.info("=" * 50)
    logger.info("步骤3: 生成报告")
    logger.info("=" * 50)

    reporter = Reporter()

    # 只保留 core_sectors 中的板块
    sector_daily = _filter_core(sector_daily)
    signals = _filter_core(signals)
    rolling_3d = _filter_core(rolling_3d)
    rolling_5d = _filter_core(rolling_5d)
    rolling_10d = _filter_core(rolling_10d)
    rolling_20d = _filter_core(rolling_20d)

    # 每日快报（已合并板块排行/多日趋势/信号榜/ETF信号亮点）
    quick_report = reporter.build_daily_quick(daily_data, sector_daily, signals,
                                               rolling_3d, rolling_5d, rolling_10d,
                                               rolling_20d, etf_signals,
                                               data_date=date)
    quick_path = save_text_report(quick_report, f"daily_quick_{date}.txt")
    print(quick_report)

    # ETF逐只信号明细（全量）
    if etf_signals:
        etf_report = reporter.build_etf_signal_report(etf_signals)
        etf_path = save_text_report(etf_report, f"etf_signals_{date}.txt")

    # CSV 导出（全面替代txt报表的错位问题）
    reporter.save_sector_ranking_csv(rolling_5d, date)
    reporter.save_signals_csv(signals, date)
    reporter.save_daily_detail_csv(daily_data, date, etf_signals)
    # 新增：每日快报全量CSV + ETF信号明细CSV
    reporter.save_daily_quick_csv(date, daily_data, sector_daily,
                                   rolling_3d,
                                   rolling_5d, rolling_10d,
                                   signals, etf_signals)
    if etf_signals:
        reporter.save_etf_signals_csv(date, etf_signals)

    logger.info(f"报告完成:")
    logger.info(f"  - 每日快报: {quick_path}")
    if etf_signals:
        logger.info(f"  - ETF信号明细: {etf_path}")
    logger.info(f"  - CSV: {config.CSV_DIR}")


# ============ 日期确定逻辑 ============

def _resolve_date(db: Database, args) -> tuple:
    """
    确定分析日期和数据。
    P1-4 重构：统一处理日期确定逻辑，消除3个分支的重复回退代码。

    返回 (date, daily_data, info_records)
    - date: 分析日期字符串
    - daily_data: 当日ETF数据列表
    - info_records: 从fetch获取的info记录（仅fetch时有值）
    """
    info_records = []
    daily_data = []

    # 1. 如果 skip_fetch：直接从 DB 读指定日期/最新日期
    if args.skip_fetch:
        date = args.date or db.get_latest_date()
        if not date:
            logger.error("数据库中无数据，请先正常运行一次")
            sys.exit(1)
        daily_data = db.get_daily_by_date(date)
        if not daily_data:
            logger.error(f"日期 {date} 无数据，可用日期: {db.get_available_dates()[:5]}")
            logger.error(f"提示: 该日期数据未获取，请先运行 'python main.py' 拉取今日数据")
            logger.error(f"      或运行 'python main.py --backfill' 补全历史数据")
            sys.exit(1)
        logger.info(f"使用已有数据: {date}, {len(daily_data)} 条")
        return date, daily_data, info_records

    # 2. 需要fetch：先拉取，成功则用fetch数据，失败回退DB
    today = config.today_str()
    
    # P2-2: 如果用户指定了历史日期（不是今天），fetch 无意义，自动跳过
    user_specified_date = args.date and args.date != today
    if user_specified_date and not args.skip_fetch:
        logger.info(f"[P2-2] 指定日期 {args.date} 非今日，跳过实时拉取，直接从数据库读取")
        date = args.date
        daily_data = db.get_daily_by_date(date)
        if not daily_data:
            logger.error(f"日期 {date} 无数据，可用日期: {db.get_available_dates()[:5]}")
            logger.error(f"提示: 该日期数据未获取，请先运行 'python main.py' 拉取今日数据")
            logger.error(f"      或运行 'python main.py --backfill' 补全历史数据")
            sys.exit(1)
        logger.info(f"使用已有数据: {date}, {len(daily_data)} 条")
        return date, daily_data, info_records

    info_records, daily_data = run_fetch(db)

    if not daily_data:
        # fetch失败，回退到DB最新日期
        latest = db.get_latest_date()
        if latest:
            logger.warning(f"当日数据获取失败，使用已有数据 {latest}")
            date = latest
            daily_data = db.get_daily_by_date(date)
        else:
            logger.error("无可用数据，首次运行请确认Cookie有效")
            sys.exit(1)
    else:
        # fetch成功，确定日期
        if args.date:
            # 用户指定了日期，尝试使用指定日期
            date = args.date
        else:
            date = daily_data[0]['date'] if daily_data[0].get('date') else config.today_str()
        # 【修复】始终从DB重新读取，确保name/sector/type字段
        daily_data = db.get_daily_by_date(date)
        if not daily_data:
            logger.warning(f"日期 {date} 无当日数据，尝试使用最新日期")
            date = db.get_latest_date()
            daily_data = db.get_daily_by_date(date)

    if not daily_data:
        logger.error("无可用数据")
        sys.exit(1)

    logger.info(f"分析日期: {date}, {len(daily_data)} 条")
    return date, daily_data, info_records


# ============ 主流程 ============

def _clean_old_files(days: int):
    """清理 N 天前的旧报告和 CSV 文件"""
    import time
    cutoff = time.time() - days * 86400
    removed = 0
    for d in [config.REPORT_DIR, config.CSV_DIR]:
        for fname in os.listdir(d):
            fpath = os.path.join(d, fname)
            if os.path.isfile(fpath) and os.path.getmtime(fpath) < cutoff:
                os.remove(fpath)
                removed += 1
    logger.info(f"清理完成: 移除 {removed} 个旧文件 (>{days}天)")

def main():
    parser = argparse.ArgumentParser(description="A股ETF 板块资金分析系统")
    parser.add_argument("--skip-fetch", action="store_true", help="跳过数据拉取，仅分析已有数据")
    parser.add_argument("--backfill", action="store_true", help="强制回填核心ETF历史数据")
    parser.add_argument("--info", action="store_true", help="查看数据库概览")
    parser.add_argument("--clean", type=int, nargs='?', const=30, default=0,
                        help="清理N天前的旧报告和CSV（默认30天，不带参数则清理当天之前所有）")
    parser.add_argument("--date", type=str, default=None,
                        help="分析指定日期，格式 YYYY-MM-DD（默认使用最新数据日）")
    args = parser.parse_args()

    setup_logging()
    db = Database()

    logger.info("=" * 60)
    logger.info("  A股ETF 板块资金分析系统")
    logger.info(f"  运行时间: {config.now_str()}")
    logger.info("=" * 60)

    # -- 清理旧文件 --
    if args.clean:
        _clean_old_files(args.clean)
        if args.info:
            pass  # 继续显示数据库概览
        else:
            return

    # -- 查看数据库概览 --
    if args.info:
        stats = db.get_record_count()
        print(f"\n数据库概览:")
        print(f"  ETF数量:   {stats['etf_count']} 只")
        print(f"  板块数量:   {stats['sector_count']} 个")
        print(f"  日频记录:   {stats['daily_records']} 条")
        print(f"  日期天数:   {stats['date_count']} 天")
        # P2-3: 数据一致性校验
        integrity = db.check_data_integrity()
        status = "[OK]" if integrity['integrity_ok'] else f"[孤立记录] 有 {integrity['orphan_daily_records']} 条"
        print(f"  数据完整性: {status}")
        latest = db.get_latest_date()
        if latest:
            print(f"  最新数据日: {latest}")
        dates = db.get_available_dates()
        if dates:
            print(f"  日期范围:   {dates[-1]} ~ {dates[0]}")
        return

    # -- 确定数据日期（P1-4重构：统一日期确定逻辑）--
    date, daily_data, info_records = _resolve_date(db, args)

    # -- 回填历史 --
    if args.backfill:
        run_backfill(db)

    # -- 自动回填：使用聚合查询判断是否有核心ETF数据不足 --
    if not args.skip_fetch and not args.backfill:
        need_backfill_codes = db.get_codes_with_few_daily_records(10)
        if need_backfill_codes:
            logger.info(f"检测到 {len(need_backfill_codes)} 只ETF历史数据不足(<10天)，自动回填50天历史...")
            run_backfill(db, need_backfill_codes)

    # -- 分析 --
    sector_daily, rolling_3d, rolling_5d, rolling_10d, rolling_20d, signals, etf_signals = \
        run_analysis(db, date)

    # -- 报告 --
    run_report(date, daily_data, sector_daily,
               rolling_3d, rolling_5d, rolling_10d, rolling_20d, signals, etf_signals)

    logger.info("\n全部完成！")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        logger.info("用户中断")
    except Exception as e:
        logging.basicConfig(level=logging.ERROR)
        logger = logging.getLogger(__name__)
        logger.error(f"系统异常: {e}", exc_info=True)
        sys.exit(1)
