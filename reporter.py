# -*- coding: utf-8 -*-
"""
报告生成层：文本报告 + CSV导出。
"""

import os
import csv
import logging
from typing import List, Dict, Optional
from datetime import datetime
from collections import defaultdict

import config

logger = logging.getLogger(__name__)

# ============ 排版符号 ============
SEP = "=" * 76
THIN_SEP = "-" * 76
ARROW_UP = "↑"
ARROW_DOWN = "↓"
ARROW_FLAT = "→"


def _arrow(v: float) -> str:
    if v > 0:
        return ARROW_UP
    elif v < 0:
        return ARROW_DOWN
    return ARROW_FLAT


def _fmt_yi(v_wan: float) -> str:
    """万份 → 亿份，带符号"""
    yi = config.wan_to_yi(v_wan)
    if yi > 0:
        return f"+{yi:.2f}亿"
    elif yi < 0:
        return f"{yi:.2f}亿"
    return " 0.00亿"


def _fmt_score(s: int) -> str:
    if s >= 5:
        return "★★★"
    elif s >= 2:
        return "★★"
    elif s >= 0:
        return "★"
    else:
        return "☆"


def _is_broad_base(sector: str) -> bool:
    """判断是否为宽基指数板块（与行业/主题板块分开显示）"""
    BROAD_BASES = frozenset({
        '沪深300', '中证500', '中证1000', '中证2000', '上证50',
        '中证A500',
        '创业板', '科创50', '科创100', '科创创业',
    })
    return sector in BROAD_BASES


_CORE_SECTORS_SET = frozenset(config.CORE_SECTORS)

def _filter_core(sectors: list) -> list:
    """只保留 core_sectors 中的板块"""
    return [s for s in sectors if s['sector'] in _CORE_SECTORS_SET]


# ==================== 报告生成器 ====================

class Reporter:
    """报告生成器"""

    def __init__(self):
        self.lines = []

    def _write(self, text=""):
        self.lines.append(text)

    # ==================== 每日快报 ====================

    def build_daily_quick(self, daily_data: List[Dict],
                          sector_ranking: List[Dict],
                          signals: List[Dict],
                          rolling_3d: Optional[List] = None,
                          rolling_5d: Optional[List] = None,
                          rolling_10d: Optional[List] = None,
                          rolling_20d: Optional[List] = None,
                          etf_signals: Optional[List] = None,
                          data_date: Optional[str] = None) -> str:
        """
        生成每日快报：市场概览 → 资金流排行 → 多日趋势TOP → 信号榜 → 个股信号亮点
        """
        self.lines = []

        # 只保留 core_sectors 中的板块
        sector_ranking = _filter_core(sector_ranking)
        signals = _filter_core(signals)
        if rolling_3d is not None:
            rolling_3d = _filter_core(rolling_3d)
        if rolling_5d is not None:
            rolling_5d = _filter_core(rolling_5d)
        if rolling_10d is not None:
            rolling_10d = _filter_core(rolling_10d)
        if rolling_20d is not None:
            rolling_20d = _filter_core(rolling_20d)

        now = datetime.now()
        self._write(SEP)
        self._write(f"  A股ETF 板块资金分析日报")
        self._write(f"  生成时间: {now.strftime('%Y-%m-%d %H:%M:%S')}")
        # 数据时效性提示
        if not data_date and daily_data:
            data_date = daily_data[0].get('date', '')
        if data_date:
            try:
                age = (now - datetime.strptime(data_date, '%Y-%m-%d')).days
                age_str = f" (距今 {age} 天)" if age > 0 else " (今日数据)"
            except ValueError:
                age_str = ""
            self._write(f"  数据日期: {data_date}{age_str}")
        self._write(SEP)

        # ==================== 市场概览 ====================
        if daily_data:
            incr_count = sum(1 for d in daily_data if d.get('shares_change', 0) > 0)
            decr_count = sum(1 for d in daily_data if d.get('shares_change', 0) < 0)
            no_change = len(daily_data) - incr_count - decr_count
            total_incr = sum(d['shares_change'] for d in daily_data if d.get('shares_change', 0) > 0)
            total_decr = sum(d['shares_change'] for d in daily_data if d.get('shares_change', 0) < 0)
            net_change = total_incr + total_decr

            self._write(f"\n  监控ETF: {len(daily_data)} 只")
            self._write(f"  份额增加: {incr_count} 只  |  份额减少: {decr_count} 只  |  无变动: {no_change} 只")
            self._write(f"  全市场净份额: {net_change:>+12.2f}万份")

            # -- 逆势吸筹：当市场整体流出时，标记逆势流入板块 --
            if net_change < -50000 and sector_ranking:
                contra = [s for s in sector_ranking if s.get('total_change', 0) > 0]
                if contra:
                    contra.sort(key=lambda x: x['total_change'], reverse=True)
                    self._write(f"\n  >> 市场整体净流出 {config.wan_to_yi(abs(net_change)):.0f}亿")
                    self._write(f"  逆势吸筹（仍在流入的板块）:")
                    for s in contra:
                        self._write(
                            f"    {s['sector']:<12} "
                            f"{_fmt_yi(s['total_change']):>14}  "
                            f"{s.get('avg_change_pct', 0):>+6.2f}%"
                        )
            self._write("")

        # ==================== 板块净申购排行（当日）====================
        self._write(SEP)
        self._write(f"  板块净申购排行 (当日)")
        self._write(SEP)
        self._write(f"{'板块':<12} {'ETF数':>6} {'当日份额':>14} {'集中度':>7} {'变动率':>7} {'资金流向':>14} {'涨跌幅':>7}")
        self._write(THIN_SEP)

        # 按宽基/行业分类，全部显示
        shown_broad = []
        shown_industry = []
        for s in sector_ranking:
            if _is_broad_base(s['sector']):
                shown_broad.append(s)
            else:
                shown_industry.append(s)

        def _write_sector_rows(sectors, label=""):
            for s in sectors:
                change_pct = (s['total_change'] / s['total_shares'] * 100
                              if s.get('total_shares', 0) > 0 else 0)
                conc = s.get('top3_concentration', 0)
                self._write(
                    f"{s['sector']:<12} {s['etf_count']:>6}  "
                    f"{_fmt_yi(s['total_change']):>14}  "
                    f"{conc:>5.1f}%  "
                    f"{change_pct:>+6.2f}%  "
                    f"{s['total_flow']:>+14.2f}  "
                    f"{s['avg_change_pct']:>+6.2f}%"
                )

        if shown_broad:
            self._write(f"  【宽基指数】")
            _write_sector_rows(shown_broad)
        if shown_industry:
            if shown_broad:
                self._write("")
            self._write(f"  【行业主题】")
            _write_sector_rows(shown_industry)

        # ==================== 板块多日趋势 TOP ====================
        rm5 = {r['sector']: r['total_change_yi'] for r in (rolling_5d or [])}
        rm3 = {r['sector']: r['total_change_yi'] for r in (rolling_3d or [])}
        rm10 = {r['sector']: r['total_change_yi'] for r in (rolling_10d or [])}
        rm20d = {r['sector']: r['total_change_yi'] for r in (rolling_20d or [])}

        # vs20日均值偏离度 = (5日均值 / 20日均值) - 1
        # 正值 = 近期加速，负值 = 近期减速
        def _vs20(v5, v20):
            if v20 is None or v20 == 0:
                return "   N/A"
            # 5日累计绝对值 < 1亿时比值无意义（噪声区间）
            if abs(v5) < 1:
                return "   N/A"
            daily_5 = abs(v5 / 5)
            daily_20 = abs(v20 / 20)
            if daily_20 < 0.1:  # 20日均值太接近零
                return "   N/A"
            ratio = (daily_5 / daily_20) * 100 - 100
            symbol = ""
            if ratio > 30:
                symbol = " ↑"
            elif ratio < -30:
                symbol = " ↓"
            else:
                symbol = " →"
            return f"{ratio:+5.0f}%{symbol}"

        self._write("")
        self._write(SEP)
        self._write(f"  板块多日趋势 (TOP 流入/流出 + 方向反转)")
        self._write(SEP)

        # TOP 10 净流入（5日累计）
        inflow = sorted(rolling_5d or [], key=lambda x: x['total_change_yi'], reverse=True)[:10]
        self._write(f"\n  ── 5日净流入 TOP10 ──")
        self._write(f"  {'板块':<12} {'3日累计':>12} {'5日累计':>12} {'变动率':>9} {'10日累计':>12} {'vs20日':>8}")
        self._write(THIN_SEP)
        for r in inflow:
            sect = r['sector']
            v3 = rm3.get(sect, 0)
            v5 = r['total_change_yi']
            v10 = rm10.get(sect, 0)
            v20 = rm20d.get(sect, 0)
            self._write(
                f"  {sect:<12} {v3:>+11.2f}亿 "
                f"{v5:>+11.2f}亿 "
                f"{r['change_rate_pct']:>+8.2f}% "
                f"{v10:>+11.2f}亿 "
                f"{_vs20(v5, v20):>8}"
            )

        # TOP 10 净流出（5日累计）
        outflow = sorted(rolling_5d or [], key=lambda x: x['total_change_yi'])[:10]
        self._write(f"\n  ── 5日净流出 TOP10 ──")
        self._write(f"  {'板块':<12} {'3日累计':>12} {'5日累计':>12} {'变动率':>9} {'10日累计':>12} {'vs20日':>8}")
        self._write(THIN_SEP)
        for r in outflow:
            sect = r['sector']
            v3 = rm3.get(sect, 0)
            v5 = r['total_change_yi']
            v10 = rm10.get(sect, 0)
            v20 = rm20d.get(sect, 0)
            self._write(
                f"  {sect:<12} {v3:>+11.2f}亿 "
                f"{v5:>+11.2f}亿 "
                f"{r['change_rate_pct']:>+8.2f}% "
                f"{v10:>+11.2f}亿 "
                f"{_vs20(v5, v20):>8}"
            )

        # 方向反转：3日与5日符号相反，且绝对值 > 1亿
        reversals = []
        for r in rolling_5d or []:
            sect = r['sector']
            v3 = rm3.get(sect, 0)
            v5 = r['total_change_yi']
            if v3 * v5 < 0 and abs(v5) > 1:
                reversals.append((sect, v3, v5, rm10.get(sect, 0)))
        if reversals:
            reversals.sort(key=lambda x: abs(x[2]), reverse=True)
            self._write(f"\n  ── 方向反转（3日与5日方向相反）──")
            self._write(f"  {'板块':<12} {'强度':>4} {'3日累计':>14} {'5日累计':>14} {'10日累计':>14} {'vs20日':>8}")
            self._write(THIN_SEP)
            for sect, v3, v5, v10 in reversals:
                v20 = rm20d.get(sect, 0)
                abs_v3 = abs(v3)
                if abs_v3 >= 5:
                    strength = "强"
                elif abs_v3 >= 2:
                    strength = "中"
                else:
                    strength = "弱"
                self._write(
                    f"  {sect:<12} {strength:>4} {v3:>+13.2f}亿  {v5:>+13.2f}亿  {v10:>+13.2f}亿  {_vs20(v5, v20):>8}"
                )

        # ==================== 资金轮动（大额流出→流入对照）====================
        if rolling_5d:
            sorted_5d = sorted(rolling_5d, key=lambda x: x['total_change_yi'])
            top_out = sorted_5d[:5]
            top_in = sorted_5d[-5:]
            top_in.reverse()
            self._write("")
            self._write(SEP)
            self._write(f"  资金轮动（5日流出TOP5 → 流入TOP5）")
            self._write(SEP)
            self._write(f"  {'←←← 流出板块':<30} {'流入板块 →→→':<30}")
            self._write(THIN_SEP)
            for out_s, in_s in zip(top_out, top_in):
                out_str = f"{out_s['sector']:<12} {out_s['total_change_yi']:>+.1f}亿"
                in_str = f"{in_s['sector']:<12} {in_s['total_change_yi']:>+.1f}亿"
                self._write(f"  {out_str:<30} {in_str:<30}")

        # ==================== 信号榜 ====================
        if signals:
            self._write("")
            self._write(SEP)
            self._write(f"  建仓/抱团 信号榜")
            self._write(SEP)
            self._write(f"{'板块':<12} {'ETF数':>6} {'建仓信号':>10} {'抱团信号':>10} {'出货信号':>10} {'分歧度':>6} {'评分':>6}")
            self._write(THIN_SEP)

            for s in signals:
                self._write(
                    f"{s['sector']:<12} {s['etf_count']:>6}  "
                    f"{s['建仓信号']:>10}  {s['抱团信号']:>10}  "
                    f"{s['出货信号']:>10}  {s.get('分歧度', '-'):>6}  {_fmt_score(s['综合评分']):>6}"
                )

            # ==================== 信号变化摘要 ====================
            notable_changes = [s for s in signals
                               if s.get('新出现', 0) + s.get('加速', 0)
                               + s.get('消退', 0) + s.get('转出货', 0)
                               + s.get('转入震荡', 0) + s.get('转入弱势', 0)
                               + s.get('转为抱团', 0) + s.get('出货中止', 0)
                               + s.get('其他变化', 0) > 0]
            if notable_changes:
                self._write("")
                self._write(SEP)
                self._write(f"  信号变化摘要")
                self._write(SEP)
                self._write(f"{'板块':<12} {'新出现':>6} {'加速':>6} {'消退':>6} "
                             f"{'转出货':>6} {'衰减':>6} {'转抱团':>6} {'出货停':>6} {'其他':>6}")
                self._write(THIN_SEP)
                for s in notable_changes:
                    decay = s.get('转入震荡', 0) + s.get('转入弱势', 0)
                    self._write(
                        f"{s['sector']:<12} "
                        f"{s.get('新出现', 0):>6} {s.get('加速', 0):>6} "
                        f"{s.get('消退', 0):>6} {s.get('转出货', 0):>6} "
                        f"{decay:>6} {s.get('转为抱团', 0):>6} "
                        f"{s.get('出货中止', 0):>6} {s.get('其他变化', 0):>6}"
                    )
                    # 新出现信号详情：列出具体ETF
                    new_etfs = s.get('new_signal_etfs', [])
                    if new_etfs:
                        for etf_name in new_etfs[:3]:
                            self._write(f"  {'':12} {etf_name}")
                        if len(new_etfs) > 3:
                            self._write(f"  {'':12} …… 及其他 {len(new_etfs)-3} 只")
        # ==================== ETF信号亮点 ====================
        if etf_signals:
            self._write("")
            self._write(SEP)
            self._write(f"  ETF 信号全景（全量）")
            self._write(SEP)

            order = {"建仓早期": 0, "建仓观察": 1, "抱团": 2, "抱团观察": 3,
                     "出货": 4, "弱势": 5, "震荡": 6}
            by_sector = defaultdict(list)
            for e in etf_signals:
                by_sector[e.get('sector', '其他')].append(e)

            total_shown = 0
            for sector in sorted(by_sector.keys()):
                etfs = by_sector[sector]
                etfs.sort(key=lambda x: (
                    order.get(x.get('pattern', '震荡'), 99),
                    -x.get('rolling', {}).get('10日', 0)))
                self._write(f"  ── {sector} ({len(etfs)}只) ──")
                for e in etfs:
                    name = e.get('name', '')[:14]
                    p = e.get('pattern', '')
                    r10 = e.get('rolling', {}).get('10日', 0)
                    self._write(f"    {e['code']:>8} {name:<16} {p}  (10日 {r10:>+.2f}亿)")
                    total_shown += 1
            self._write(f"  --- 共 {total_shown} 只ETF ---")

        self._write("")
        self._write(SEP)
        self._write(f"  评分规则: 建仓早期×3 + 建仓观察×1 + 抱团×2 + 抱团观察×1 - 出货×3 - 弱势×1")
        self._write(f"  信号变化: 新出现(无信号→建仓) 加速(建仓观察→早期) 消退(建仓/抱团减弱)")
        self._write(f"           转出货(→出货) 衰减(转入震荡+弱势) 转抱团(建仓→抱团) 出货停(出货结束) 其他")
        self._write(f"  信号基准: 建仓/出货看3日份额累计, 抱团看10日份额累计, 价格位置看50日高低点")
        self._write(f"  归一化: 3日/10日变动率%过滤大ETF常规波动, 小ETF用绝对亿兜底")
        self._write(f"  集中度: 当日板块内TOP3 ETF份额变动绝对值占比，越高说明资金越集中在少数ETF")
        self._write(f"  vs20日: (5日均值/20日均值-1)×100%，↑加速 →平稳 ↓减速")
        self._write(SEP)
        self._write(f"  数据来源: 集思录 (jisilu.cn)")
        self._write(f"  免责: 本报告信号基于份额变动统计模型，仅供参考，不构成投资建议")
        self._write(SEP)

        return "\n".join(self.lines)

    # ==================== CSV 导出 ====================

    def _write_csv(self, path: str, rows: List, header: List):
        """写CSV（直接写入，遇锁则覆盖重试）"""
        import time
        for attempt in range(3):
            try:
                with open(path, 'w', encoding='utf-8-sig', newline='') as f:
                    w = csv.writer(f)
                    w.writerow(header)
                    for row in rows:
                        w.writerow(row)
                logger.info(f"CSV已写入: {path}")
                return
            except (PermissionError, OSError):
                if attempt < 2:
                    time.sleep(1)
                    continue
                # 最后一试：尝试先删除再写
                try:
                    os.remove(path)
                    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
                        w = csv.writer(f)
                        w.writerow(header)
                        for row in rows:
                            w.writerow(row)
                    logger.info(f"CSV已写入(删除重试): {path}")
                    return
                except (PermissionError, OSError):
                    raise

    def save_sector_ranking_csv(self, rolling_5d: List[Dict], date: str):
        """板块排行 CSV"""
        path = os.path.join(config.CSV_DIR, f"sector_ranking_{date}.csv")
        header = ["板块", "ETF数", "5日累计份额(万)", "5日累计份额(亿)",
                  "5日资金净流入(元)", "变动率%", "日均变动率%"]
        rows = [[
            r['sector'], r.get('etf_count', ''),
            r.get('total_change_wan', 0), r.get('total_change_yi', 0),
            r.get('total_flow', 0),
            r.get('change_rate_pct', 0),
            round(r.get('change_rate_pct', 0) / 5, 2) if r.get('change_rate_pct') is not None else '',
        ] for r in rolling_5d]
        self._write_csv(path, rows, header)

    def save_signals_csv(self, signals: List[Dict], date: str):
        """信号榜 CSV"""
        path = os.path.join(config.CSV_DIR, f"sector_signals_{date}.csv")
        header = ["板块", "ETF数", "建仓信号", "抱团信号", "出货信号",
                  "弱势", "分歧度", "5日累计份额(亿)", "10日累计份额(亿)", "综合评分",
                  "新出现", "加速", "消退", "转出货",
                  "转入震荡", "转入弱势", "转为抱团", "出货中止", "其他变化"]
        rows = [[
            s['sector'], s['etf_count'],
            s['建仓信号'], s['抱团信号'], s['出货信号'],
            s['弱势'], s.get('分歧度', ''),
            s['5日累计份额(亿)'], s['10日累计份额(亿)'], s['综合评分'],
            s.get('新出现', 0), s.get('加速', 0), s.get('消退', 0), s.get('转出货', 0),
            s.get('转入震荡', 0), s.get('转入弱势', 0),
            s.get('转为抱团', 0), s.get('出货中止', 0), s.get('其他变化', 0),
        ] for s in signals]
        self._write_csv(path, rows, header)

    def save_daily_detail_csv(self, daily_data: List[Dict], date: str,
                               etf_signals: Optional[List[Dict]] = None):
        """全量ETF明细 CSV，可传入 etf_signals 追加多日累计列和信号列"""
        # 构建 code → info 查找表
        signal_lookup = {}
        if etf_signals:
            for e in etf_signals:
                signal_lookup[e['code']] = e

        fieldnames = ['代码', '名称', '板块', '类型', '日期',
                      '份额(万份)', '份额变动(万份)', '份额变动%',
                      '价格', 'ETF涨跌%', '成交量',
                      '净值', '溢价率%', '指数涨跌%',
                      '2日累计(亿)', '3日累计(亿)', '4日累计(亿)',
                      '5日累计(亿)', '10日累计(亿)',
                      '3日变动率%', '10日变动率%',
                      '信号', '信号变化', '折溢价信号', '折溢价率%']
        # 预构建所有行
        rows = [fieldnames]
        for d in daily_data:
            info = signal_lookup.get(d.get('code', ''), {})
            rolling = info.get('rolling', {})
            rows.append([
                d.get('code', ''), d.get('name', ''), d.get('sector', ''),
                d.get('type', ''), d.get('date', ''),
                d.get('shares', ''), d.get('shares_change', ''),
                d.get('change_rate', ''), d.get('price', ''),
                d.get('change_pct', ''), d.get('volume', ''),
                d.get('nav', ''), d.get('discount_rt', ''),
                d.get('idx_incr_rt', ''),
                rolling.get('2日', ''),
                rolling.get('3日', ''),
                rolling.get('4日', ''),
                rolling.get('5日', ''),
                rolling.get('10日', ''),
                info.get('change_pct_3d', ''),
                info.get('change_pct_10d', ''),
                info.get('pattern', ''),
                info.get('signal_change', ''),
                info.get('premium_signal', ''),
                info.get('avg_discount', ''),
            ])

        dst = os.path.join(config.CSV_DIR, f"etf_detail_{date}.csv")
        try:
            self._write_csv(dst, rows[1:], rows[0])
        except PermissionError:
            fallback = os.path.join(config.CSV_DIR, f"etf_detail_{date}_new.csv")
            self._write_csv(fallback, rows[1:], rows[0])
            logger.warning(f"原文件被锁定，已写入: {fallback}")

    def save_daily_quick_csv(self, date: str, daily_data: List[Dict],
                              sector_ranking: List[Dict],
                              rolling_3d: Optional[List] = None,
                              rolling_5d: Optional[List] = None,
                              rolling_10d: Optional[List] = None,
                              signals: Optional[List] = None,
                              etf_signals: Optional[List] = None):
        """
        每日快报CSV导出。与txt报告结构一致：
        市场概览(含逆势吸筹) → 板块排行(宽基/行业分列) → 多日趋势(流入/流出/方向反转)
        → 资金轮动 → 信号榜 → 信号变化 → ETF信号明细
        """
        rows = []

        # 空行分隔
        def _sep(): rows.append([])

        # ========== 1. 市场概览 ==========
        if daily_data:
            incr = sum(1 for d in daily_data if d.get('shares_change', 0) > 0)
            decr = sum(1 for d in daily_data if d.get('shares_change', 0) < 0)
            net = sum(d['shares_change'] for d in daily_data if d['shares_change'])
            net_yi = config.wan_to_yi(abs(net))
            summary = (f"监控ETF{len(daily_data)};份额增加{incr};份额减少{decr};"
                       f"无变动{len(daily_data)-incr-decr};全市场净份额(万){net:+.0f}")
            rows.append(['市场概览', summary])

            # 逆势吸筹
            if net < -50000 and sector_ranking:
                contra = [s for s in sector_ranking if s.get('total_change', 0) > 0]
                if contra:
                    contra.sort(key=lambda x: x['total_change'], reverse=True)
                    rows.append(['逆势吸筹', f"市场整体净流出{net_yi:.0f}亿"])
                    for s in contra:
                        change_yi = config.wan_to_yi(s['total_change'])
                        rows.append(['', f"{s['sector']} {change_yi:+.2f}亿 {s.get('avg_change_pct', 0):+.2f}%"])
            _sep()

        # ========== 2. 板块净申购排行 ==========
        # 宽基指数
        broad = [s for s in sector_ranking if _is_broad_base(s['sector'])]
        if broad:
            rows.append(['【宽基指数】', '板块', 'ETF数', '当日份额(亿)',
                         '集中度(%)', '变动率(%)', '资金流向(元)', '涨跌幅(%)', '', '', '', ''])
            for s in broad:
                change_pct = (s['total_change'] / s['total_shares'] * 100
                              if s.get('total_shares', 0) > 0 else 0)
                rows.append([
                    '【宽基指数】', s['sector'], str(s['etf_count']),
                    f"{config.wan_to_yi(s['total_change']):+.2f}",
                    f"{s.get('top3_concentration', 0):.1f}",
                    f"{change_pct:+.2f}",
                    f"{s['total_flow']:+.0f}",
                    f"{s['avg_change_pct']:+.2f}",
                    '', '', '', '',
                ])
            _sep()

        # 行业板块
        industry = [s for s in sector_ranking if not _is_broad_base(s['sector'])]
        if industry:
            rows.append(['【行业板块】', '板块', 'ETF数', '当日份额(亿)',
                         '集中度(%)', '变动率(%)', '资金流向(元)', '涨跌幅(%)', '', '', '', ''])
            for s in industry:
                change_pct = (s['total_change'] / s['total_shares'] * 100
                              if s.get('total_shares', 0) > 0 else 0)
                rows.append([
                    '【行业板块】', s['sector'], str(s['etf_count']),
                    f"{config.wan_to_yi(s['total_change']):+.2f}",
                    f"{s.get('top3_concentration', 0):.1f}",
                    f"{change_pct:+.2f}",
                    f"{s['total_flow']:+.0f}",
                    f"{s['avg_change_pct']:+.2f}",
                    '', '', '', '',
                ])
            _sep()

        # ========== 3. 多日趋势 ==========
        if rolling_5d:
            rm3_csv = {r['sector']: r['total_change_yi'] for r in (rolling_3d or [])}
            rm10_csv = {r['sector']: r['total_change_yi'] for r in (rolling_10d or [])}

            # 5日净流入 TOP10
            inflow = sorted(rolling_5d, key=lambda x: x['total_change_yi'], reverse=True)[:10]
            rows.append(['5日净流入TOP10', '板块', '3日累计(亿)', '5日累计(亿)',
                         '变动率(%)', '10日累计(亿)', '', '', '', '', '', ''])
            for r in inflow:
                rows.append(['5日净流入TOP10', r['sector'],
                             f"{rm3_csv.get(r['sector'], 0):+.2f}",
                             f"{r['total_change_yi']:+.2f}",
                             f"{r['change_rate_pct']:+.2f}",
                             f"{rm10_csv.get(r['sector'], 0):+.2f}",
                             '', '', '', '', '', ''])

            # 5日净流出 TOP10
            outflow = sorted(rolling_5d, key=lambda x: x['total_change_yi'])[:10]
            rows.append(['5日净流出TOP10', '板块', '3日累计(亿)', '5日累计(亿)',
                         '变动率(%)', '10日累计(亿)', '', '', '', '', '', ''])
            for r in outflow:
                rows.append(['5日净流出TOP10', r['sector'],
                             f"{rm3_csv.get(r['sector'], 0):+.2f}",
                             f"{r['total_change_yi']:+.2f}",
                             f"{r['change_rate_pct']:+.2f}",
                             f"{rm10_csv.get(r['sector'], 0):+.2f}",
                             '', '', '', '', '', ''])

            # 方向反转（3日与5日方向相反）
            reversals = []
            for r in rolling_5d or []:
                sect = r['sector']
                v3 = rm3_csv.get(sect, 0)
                v5 = r['total_change_yi']
                if v3 * v5 < 0 and abs(v5) > 1:
                    reversals.append((sect, v3, v5, rm10_csv.get(sect, 0)))
            if reversals:
                reversals.sort(key=lambda x: abs(x[2]), reverse=True)
                rows.append(['方向反转', '板块', '3日累计(亿)', '5日累计(亿)',
                             '10日累计(亿)', '', '', '', '', '', '', ''])
                for sect, v3, v5, v10 in reversals:
                    rows.append(['方向反转', sect,
                                 f'{v3:+.2f}', f'{v5:+.2f}', f'{v10:+.2f}',
                                 '', '', '', '', '', '', ''])
            _sep()

        # ========== 4. 资金轮动 ==========
        if rolling_5d:
            sorted_5d = sorted(rolling_5d, key=lambda x: x['total_change_yi'])
            top_out = sorted_5d[:5]
            top_in = sorted_5d[-5:]
            top_in.reverse()
            rows.append(['资金轮动', '流出板块', '流出额', '流入板块', '流入额',
                         '', '', '', '', '', '', ''])
            for i in range(max(len(top_out), len(top_in))):
                out_s = top_out[i]['sector'] if i < len(top_out) else ''
                out_v = f"{top_out[i]['total_change_yi']:+.1f}亿" if i < len(top_out) else ''
                in_s = top_in[i]['sector'] if i < len(top_in) else ''
                in_v = f"{top_in[i]['total_change_yi']:+.1f}亿" if i < len(top_in) else ''
                rows.append(['资金轮动', out_s, out_v, in_s, in_v,
                             '', '', '', '', '', '', ''])
            _sep()

        # ========== 5. 信号榜 ==========
        if signals:
            rows.append(['信号榜', '板块', 'ETF数', '建仓信号', '抱团信号',
                         '出货信号', '分歧度', '综合评分', '5日累计(亿)',
                         '10日累计(亿)', '', ''])
            for s in signals:
                rows.append([
                    '信号榜', s['sector'], str(s['etf_count']),
                    str(s['建仓信号']), str(s['抱团信号']), str(s['出货信号']),
                    str(s.get('分歧度', '')), str(s['综合评分']),
                    str(s['5日累计份额(亿)']), str(s['10日累计份额(亿)']),
                    '', '',
                ])
            _sep()

        # ========== 6. 信号变化摘要 ==========
        if signals:
            rows.append(['信号变化', '板块', '新出现', '加速', '消退', '转出货',
                         '转入震荡', '转入弱势', '转为抱团', '出货中止', '其他变化', ''])
            for s in signals:
                if s.get('新出现', 0) + s.get('加速', 0) + s.get('消退', 0) \
                   + s.get('转出货', 0) + s.get('转入震荡', 0) + s.get('转入弱势', 0) \
                   + s.get('转为抱团', 0) + s.get('出货中止', 0) + s.get('其他变化', 0) > 0:
                    rows.append([
                        '信号变化', s['sector'],
                        str(s.get('新出现', 0)), str(s.get('加速', 0)),
                        str(s.get('消退', 0)), str(s.get('转出货', 0)),
                        str(s.get('转入震荡', 0)), str(s.get('转入弱势', 0)),
                        str(s.get('转为抱团', 0)), str(s.get('出货中止', 0)),
                        str(s.get('其他变化', 0)), '',
                    ])
            _sep()

        # ========== 7. ETF信号明细（按板块分组） ==========
        if etf_signals:
            order = {"建仓早期": 0, "建仓观察": 1, "抱团": 2, "抱团观察": 3,
                     "出货": 4, "弱势": 5, "震荡": 6}
            sorted_etfs = sorted(etf_signals,
                                 key=lambda x: (order.get(x.get('pattern', '震荡'), 99),
                                                -x.get('rolling', {}).get('10日', 0)))
            # 按板块分组
            sector_groups = {}
            for e in sorted_etfs:
                sg = e.get('sector', '其他')
                sector_groups.setdefault(sg, []).append(e)

            rows.append(['ETF信号全景', '板块', '代码', '名称', '信号',
                         '10日累计(亿)', '信号变化', '', '', '', '', ''])
            for sector_name in sorted(sector_groups.keys()):
                etfs = sector_groups[sector_name]
                rows.append(['ETF信号全景', f'── {sector_name} ({len(etfs)}只) ──',
                             '', '', '', '', '', '', '', '', '', ''])
                for e in etfs:
                    name = e.get('name', '')[:14]
                    p = e.get('pattern', '')
                    r10 = e.get('rolling', {}).get('10日', 0)
                    rows.append([
                        'ETF信号全景', sector_name,
                        e['code'], name, p,
                        f'{r10:+.2f}亿',
                        e.get('signal_change', ''),
                        '', '', '', '', '',
                    ])

        # 写CSV
        path = os.path.join(config.CSV_DIR, f"daily_quick_{date}.csv")
        try:
            self._write_csv(path, rows[1:], rows[0])
        except PermissionError:
            fallback = os.path.join(config.CSV_DIR, f"daily_quick_{date}_new.csv")
            self._write_csv(fallback, rows[1:], rows[0])
            logger.warning(f"原文件被锁定，已写入: {fallback}")

    def save_etf_signals_csv(self, date: str, etf_signals: List[Dict]):
        """
        ETF逐只信号明细CSV导出。
        全量输出，每只ETF一行，包含板块分组信息。
        """
        rows = []
        order = {"建仓早期": 0, "建仓观察": 1, "抱团": 2, "抱团观察": 3,
                 "出货": 4, "弱势": 5, "震荡": 6}
        sorted_etfs = sorted(etf_signals,
                             key=lambda x: (order.get(x.get('pattern', '震荡'), 99),
                                            -x.get('rolling', {}).get('10日', 0)))

        for e in sorted_etfs:
            rolling = e.get('rolling', {})
            rows.append([
                e['code'], e.get('name', ''), e.get('sector', ''),
                e.get('pattern', ''),
                f"{rolling.get('2日', 0):+.2f}",
                f"{rolling.get('3日', 0):+.2f}",
                f"{rolling.get('4日', 0):+.2f}",
                f"{rolling.get('5日', 0):+.2f}",
                f"{rolling.get('10日', 0):+.2f}",
                f"{rolling.get('20日', 0):+.2f}",
                e.get('signal_change', ''), e.get('premium_signal', ''),
                e.get('change_pct_3d', ''), e.get('change_pct_10d', ''),
                e.get('avg_discount', ''),
            ])

        path = os.path.join(config.CSV_DIR, f"etf_signals_{date}.csv")
        header = ['代码', '名称', '板块', '信号',
                  '2日累计(亿)', '3日累计(亿)', '4日累计(亿)',
                  '5日累计(亿)', '10日累计(亿)', '20日累计(亿)',
                  '信号变化', '折溢价', '3日变动率%', '10日变动率%', '折溢价率%']
        try:
            self._write_csv(path, rows, header)
        except PermissionError:
            fallback = os.path.join(config.CSV_DIR, f"etf_signals_{date}_new.csv")
            self._write_csv(fallback, rows, header)
            logger.warning(f"原文件被锁定，已写入: {fallback}")

    def _write_csv_safe(self, path: str, rows: List, header: List):
        """写CSV，文件被锁时自动 fallback 到 _new 文件名"""
        try:
            self._write_csv(path, rows[1:], rows[0])
        except PermissionError:
            base, ext = os.path.splitext(path)
            fallback = f"{base}_new{ext}"
            self._write_csv(fallback, rows[1:], rows[0])
            logger.warning(f"原文件被锁定，已写入: {fallback}")

    # ==================== ETF信号明细报告 ====================

    def _trend_label(self, v3: float, v5: float, v10: float, pattern: str) -> str:
        """生成趋势标签"""
        if pattern in ("建仓早期", "建仓观察"):
            return f"建仓{ARROW_UP}"
        elif pattern in ("抱团", "抱团观察"):
            return f"抱团{ARROW_FLAT}"
        elif pattern == "出货":
            return f"出货{ARROW_DOWN}"
        elif pattern == "弱势":
            return f"弱势{ARROW_FLAT}"
        return f"震荡{ARROW_FLAT}"

    def build_etf_signal_report(self, etf_signals: List[Dict]) -> str:
        """
        生成每只ETF的详细信号报告（全量，不过滤）。
        """
        self.lines = []
        now = datetime.now()

        self._write(SEP)
        self._write(f"  ETF 逐只信号明细（全量）")
        self._write(f"  生成时间: {now.strftime('%Y-%m-%d %H:%M:%S')}")
        self._write(f"  ETF总数: {len(etf_signals)} 只")
        self._write(SEP)
        self._write("")
        self._write(f"{'ETF代码':>8} {'ETF名称':<18} {'板块':<10} "
                     f"{'3日累计':>10} {'5日累计':>10} {'10日累计':>10} "
                     f"{'趋势':>10} {'变化':>8} {'折溢价':>8}")
        self._write(THIN_SEP)

        # 按板块分组（全量）
        by_sector = defaultdict(list)
        for etf in etf_signals:
            by_sector[etf.get('sector', '其他')].append(etf)

        count = 0
        for sector in sorted(by_sector.keys()):
            etfs = by_sector[sector]
            # 板块内按信号优先级排序
            order = {"建仓早期": 0, "建仓观察": 1, "抱团": 2, "抱团观察": 3,
                     "出货": 4, "弱势": 5, "震荡": 6}
            etfs.sort(key=lambda x: (order.get(x.get('pattern', '震荡'), 99),
                                     -x.get('rolling', {}).get('10日', 0)))

            self._write(f"  ── {sector} ({len(etfs)}只) ──")
            for etf in etfs:
                code = etf['code']
                name = etf.get('name', '')[:14]
                rolling = etf.get('rolling', {})
                v3 = rolling.get('3日', 0)
                v5 = rolling.get('5日', 0)
                v10 = rolling.get('10日', 0)
                pattern = etf.get('pattern', '震荡')
                trend = self._trend_label(v3, v5, v10, pattern)
                sc = etf.get('signal_change', '')
                ps = etf.get('premium_signal', '')
                self._write(
                    f"{code:>8} {name:<16} {etf.get('sector', ''):<10} "
                    f"{v3:>+9.2f}亿 {v5:>+9.2f}亿 {v10:>+9.2f}亿 "
                    f"{trend:>8} {sc:>8} {ps:>8}"
                )
                count += 1

        self._write("")
        self._write(SEP)
        self._write(f"  合计: {count} 只ETF")
        self._write(SEP)

        return "\n".join(self.lines)


# ==================== 快捷函数 ====================

def save_text_report(report_text: str, filename: str) -> str:
    """保存文本报告到文件"""
    path = os.path.join(config.REPORT_DIR, filename)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(report_text)
    logger.info(f"报告已保存: {path}")
    return path
