# -*- coding: utf-8 -*-
"""
分析引擎:
  1. 板块聚合 -- 按板块汇总多日份额变动
  2. 滚动计算 -- N日累计份额变动/资金流向
  3. 模式识别 -- 建仓/抱团/出货信号
"""

import logging
from typing import List, Dict, Any, Optional
from collections import defaultdict

from config import PATTERN_CONFIG
from db import Database

logger = logging.getLogger(__name__)


class Analyzer:
    """分析引擎"""

    def __init__(self, db: Database):
        self.db = db

    def _get_sector(self, code: str) -> str:
        """查询ETF所属板块(从数据库中读取已分类结果)"""
        return self.db.get_etf_sector(code)

    # ==================== 板块聚合 ====================

    def aggregate_sector_daily(self, date: str) -> List[Dict]:
        """
        按板块聚合指定日期的ETF数据。
        返回每个板块的汇总:总份额、总变动、资金流向等。
        """
        daily_data = self.db.get_daily_by_date(date)
        sector_groups = defaultdict(list)

        for record in daily_data:
            # 过滤货币ETF(份额极大,扭曲板块聚合数据)
            if record.get('type') == '货币ETF':
                continue
            sector = record.get('sector', '其他')
            sector_groups[sector].append(record)

        results = []
        for sector, records in sector_groups.items():
            total_shares = sum(r['shares'] for r in records if r['shares'])
            total_change = sum(r['shares_change'] for r in records if r['shares_change'])
            total_flow = sum(
                r['shares_change'] * r['price'] * 10000
                for r in records if r['shares_change'] and r['price']
            )
            # 加权涨跌幅(过滤 price=0 的无效记录,避免被货币ETF/停牌ETF稀释)
            valid = [r for r in records if r.get('price') and r['price'] > 0
                     and r.get('change_pct') is not None]
            if valid:
                weighted_pct = sum(r['change_pct'] * r['price'] for r in valid) / sum(r['price'] for r in valid)
            else:
                weighted_pct = 0

            # 集中度：TOP3 ETF份额变动绝对值占板块总变动绝对值比例
            sorted_records = sorted(records, key=lambda r: abs(r.get('shares_change', 0) or 0), reverse=True)
            top3 = sorted_records[:3]
            top3_abs_change = sum(abs(r.get('shares_change', 0) or 0) for r in top3)
            total_abs_change = sum(abs(r.get('shares_change', 0) or 0) for r in records)
            concentration = round(top3_abs_change / total_abs_change * 100, 1) if total_abs_change > 0 else 0

            results.append({
                'sector': sector,
                'date': date,
                'etf_count': len(records),
                'total_shares': total_shares,
                'total_change': total_change,
                'total_flow': total_flow,
                'avg_change_pct': round(weighted_pct, 2),
                'top3_concentration': concentration,
            })

        return sorted(results, key=lambda x: x['total_change'], reverse=True)

    def aggregate_all_sectors_rolling(self, end_date: str, days: int = 5) -> List[Dict]:
        """
        计算各板块在 end_date 前 N 天的累计份额变动。
        批量加载日期数据后在内存中按板块分组,消除 per-sector-per-date N+1 查询。
        """
        available_dates = self.db.get_available_dates()
        valid_dates = sorted([d for d in available_dates if d <= end_date], reverse=True)
        window_dates = valid_dates[:days]

        if not window_dates:
            return []

        window_asc = sorted(window_dates)  # 最早→最新

        # 批量加载:每日期一次查询(~20次),而非每个板块×每日期(~1640次)
        date_data = {}
        for d in window_asc:
            date_data[d] = self.db.get_daily_by_date(d)

        # 构建 code → {date → shares} 映射,用于计算可比变动率
        code_date_shares: Dict[str, Dict[str, float]] = defaultdict(dict)
        for d in window_asc:
            for r in date_data.get(d, []):
                if r.get('type') == '货币ETF':
                    continue
                if r.get('code') and r.get('shares'):
                    code_date_shares[r['code']][d] = r['shares']

        # 内存中按板块分组聚合
        SectorAgg = Dict[str, Any]
        sector_rolling: Dict[str, SectorAgg] = {}

        for d in window_asc:
            records = date_data.get(d, [])
            # 按板块分组
            by_sector: Dict[str, list] = defaultdict(list)
            for r in records:
                if r.get('type') == '货币ETF':
                    continue
                by_sector[r.get('sector', '其他')].append(r)

            for sector, s_records in by_sector.items():
                day_change = sum(r['shares_change'] for r in s_records if r['shares_change'])
                day_flow = sum(
                    (r['shares_change'] or 0) * (r['price'] or 0) * 10000
                    for r in s_records
                )

                if sector not in sector_rolling:
                    sector_rolling[sector] = {
                        'sector': sector,
                        'total_change': 0,
                        'total_flow': 0,
                        'codes': set(),
                    }

                info = sector_rolling[sector]
                info['total_change'] += day_change
                info['total_flow'] += day_flow
                info['codes'].update(r['code'] for r in s_records if r.get('code'))

        results = []
        window_start = window_asc[0]
        window_end = window_asc[-1]
        for sector, info in sector_rolling.items():
            # P1-1 修复:只计算在 start 和 end 两天都有数据的 ETF 的份额变动率
            # 避免不同日期 ETF 集合不同导致变动率失真
            comparable_start = 0
            comparable_end = 0
            comparable_codes = 0
            for code in info['codes']:
                code_dates = code_date_shares.get(code, {})
                if window_start in code_dates and window_end in code_dates:
                    comparable_start += code_dates[window_start]
                    comparable_end += code_dates[window_end]
                    comparable_codes += 1
            change_rate = 0
            if comparable_start > 0:
                change_rate = (comparable_end - comparable_start) / comparable_start * 100

            net_change_wan = 0
            if comparable_start > 0:
                net_change_wan = comparable_end - comparable_start
            else:
                net_change_wan = info['total_change']  # 回退到累加

            results.append({
                'sector': sector,
                'days': days,
                'etf_count': comparable_codes if comparable_codes > 0 else len(info['codes']),
                'start_date': window_asc[0],
                'end_date': window_asc[-1],
                'total_change_wan': net_change_wan,
                'total_change_yi': net_change_wan / 10000,
                'total_flow': info['total_flow'],  # 元
                'total_flow_yuan': info['total_flow'],  # 元（原名 total_flow_wan 有误导性）
                'total_flow_yi': info['total_flow'] / 100000000,
                'change_rate_pct': round(change_rate, 2),
            })

        return sorted(results, key=lambda x: x['total_flow_yi'], reverse=True)

    # ==================== 个股趋势分析 ====================

    def _analyze_trend_from_records(self, code: str, records: List[Dict],
                                        long_records: Optional[List[Dict]] = None) -> Dict:
        """
        从预加载的记录中分析ETF趋势(不查询数据库)。
        records: 最近20条记录(按日期降序),用于滚动份额/成交量计算。
        long_records: 最近50条记录(按日期降序),用于价格位置计算(50日高低点)。
                     如果为 None,则使用 records 作为回退(兼容旧调用方式)。
        """
        if not records:
            return {'code': code, 'error': '数据不足'}

        records_rev = list(reversed(records))

        # -- 滚动累计 --
        cum_changes = []
        for n in [2, 3, 4, 5, 10, 20]:
            window = records[:n]
            if len(window) >= n:
                cum = sum(r['shares_change'] for r in window if r['shares_change'])
            else:
                cum = 0
            cum_changes.append((f"{n}日", cum / 10000))

        # -- 价格位置(P1-2 修复:用50日数据算高低点)--
        price_source = long_records if long_records else records
        prices = [r['price'] for r in reversed(price_source) if r['price'] and r['price'] > 0]
        if prices:
            low = min(prices)
            high = max(prices)
            current = prices[-1]
            near_low_pct = (current - low) / (high - low + 0.001) * 100 if high > low else 50
            near_high_pct = (high - current) / (high - low + 0.001) * 100 if high > low else 50
        else:
            near_low_pct = 50
            near_high_pct = 50

        # -- 成交量趋势 --
        volumes = [r['volume'] for r in records_rev if r['volume'] and r['volume'] > 0]
        if len(volumes) >= 10:
            recent_avg = sum(volumes[-5:]) / 5
            prev_avg = sum(volumes[-10:-5]) / 5
            volume_trend = recent_avg / prev_avg if prev_avg > 0 else 1.0
        else:
            volume_trend = None  # 数据不足，不阻塞建仓信号

        # -- 份额趋势 + 价格趋势 --
        changes_3 = sum(r['shares_change'] for r in records[:3] if r['shares_change']) / 10000
        changes_10 = sum(r['shares_change'] for r in records[:10] if r['shares_change']) / 10000
        # 规模归一化变动率（相对变动% = 份额变动 / 总份额 × 100）
        current_shares_wan = records[0].get('shares', 0) if records else 0
        chg_3_wan = changes_3 * 10000  # 还原回万份
        chg_10_wan = changes_10 * 10000
        chg_3_pct = (chg_3_wan / current_shares_wan * 100) if current_shares_wan > 0 else 0
        chg_10_pct = (chg_10_wan / current_shares_wan * 100) if current_shares_wan > 0 else 0
        # 3日价格变化用于出货判断
        price_3d_change = 0
        if len(records) >= 3 and records[2].get('price') and records[2]['price'] > 0:
            price_3d_change = (records[0].get('price', 0) - records[2]['price']) / records[2]['price'] * 100

        # -- 折溢价信号（3日均值）--
        discount_rates = [r.get('discount_rt', 0) for r in records[:3] if r.get('discount_rt') is not None]
        avg_discount = sum(discount_rates) / len(discount_rates) if discount_rates else 0
        if avg_discount < -0.3 and changes_3 > 0.3:
            premium_signal = "折价增仓"
        elif avg_discount > 0.3 and changes_3 < -0.3:
            premium_signal = "溢价减仓"
        else:
            premium_signal = ""

        # -- 模式判断 --
        pattern = self._detect_pattern(changes_3, changes_10, near_low_pct, near_high_pct, volume_trend, price_3d_change, chg_3_pct, chg_10_pct)

        return {
            'code': code,
            'name': records[0].get('name', '') or self.db.get_etf_name(code),
            'sector': records[0].get('sector', '') or self._get_sector(code),
            'current_price': prices[-1] if prices else 0,
            'rolling': dict(cum_changes),
            'near_low_pct': round(near_low_pct, 1),
            'near_high_pct': round(near_high_pct, 1),
            'volume_trend': round(volume_trend, 2) if volume_trend is not None else None,
            'change_pct_3d': round(chg_3_pct, 2),
            'change_pct_10d': round(chg_10_pct, 2),
            'avg_discount': round(avg_discount, 2),
            'pattern': pattern,
            'premium_signal': premium_signal,
        }

    def analyze_etf_trend(self, code: str, days: int = 20) -> Dict:
        """分析单只ETF的趋势特征(单只查询,供外部独立调用的兼容入口)"""
        records = self.db.get_rolling_data(code, days)
        return self._analyze_trend_from_records(code, records)

    def _detect_pattern(self, chg_3: float, chg_10: float,
                        near_low: float, near_high: float,
                        vol_trend: float, price_3d_change: float = 0,
                        chg_3_pct: float = 0, chg_10_pct: float = 0) -> str:
        """
        判断ETF当前处于什么阶段。
        优先顺序：出货 > 建仓 > 抱团 > 震荡
        price_3d_change: 近3日价格涨跌幅（%），用于出货判断（价格不涨或下跌才判定为出货）
        chg_3_pct / chg_10_pct: 规模归一化变动率（%），避免大ETF的常规波动被误判为建仓
        """
        cfg = PATTERN_CONFIG

        # 出货：份额持续减少 + 3日价格下跌
        if (chg_3 <= cfg['出货']['max_rolling_increase_3d'] and price_3d_change <= 0):
            return "出货"

        # 出货但价格在涨，改为弱势
        if chg_3 <= cfg['出货']['max_rolling_increase_3d']:
            return "弱势"

        # 建仓:份额增加 + 价格在低位 + 成交量放大(增量资金入场确认)
        # 归一化检查：要求相对变动 > 0.3% 或绝对变动 > 2亿（大ETF有足够绝对值支撑）
        # 成交量趋势: vol_trend=None 表示数据不足，不阻塞信号；否则要求 > 0.9（放宽阈值）
        vol_ok_for_buy = (vol_trend is None or vol_trend > 0.9)
        if (chg_3 >= cfg['建仓']['min_rolling_increase_3d'] and
                near_low <= cfg['建仓']['price_near_low_pct'] and
                vol_ok_for_buy and
                (chg_3_pct > 0.3 or chg_3 > 2)):
            return "建仓早期"

        # 抱团:份额持续增加 + 价在高位 + 量缩小(锁仓)
        # 成交量趋势: 需要实际数据确认缩量（至少10天），None时不触发抱团
        vol_ok_for_hold = (vol_trend is not None and vol_trend < 1.0)
        if (chg_10 >= cfg['抱团']['min_rolling_increase_10d'] and
                near_high <= cfg['抱团']['price_near_high_pct'] and
                vol_ok_for_hold and
                (chg_10_pct > 0.3 or chg_10 > 5)):
            return "抱团"

        # 次级判断:满足部分条件
        if chg_3 > 0 and near_low <= 30:
            return "建仓观察"
        if chg_10 > 0 and near_high <= 30:
            return "抱团观察"
        if chg_3 < 0:
            return "弱势"

        return "震荡"

    @staticmethod
    def _classify_signal_change(prev_pattern: Optional[str], curr_pattern: str) -> str:
        """
        对比前后两日信号，返回变化类型（9类）。
        无变化或无法归类时返回空字符串（不计入变化统计）。
        """
        # 首次出现
        if not prev_pattern:
            return "新出现"

        # 无变化
        if prev_pattern == curr_pattern:
            return ""

        CATEGORIES = {
            # 新出现：从无信号变成有建仓信号
            ("震荡", "建仓早期"): "新出现",
            ("震荡", "建仓观察"): "新出现",
            ("弱势", "建仓早期"): "新出现",
            ("弱势", "建仓观察"): "新出现",
            # 加速：建仓强度提升
            ("建仓观察", "建仓早期"): "加速",
            # 消退：建仓/抱团强度减弱或瓦解
            ("建仓早期", "建仓观察"): "消退",
            ("抱团", "抱团观察"): "消退",
            # 转出货：任何信号转为出货
            ("建仓早期", "出货"): "转出货",
            ("建仓观察", "出货"): "转出货",
            ("抱团", "出货"): "转出货",
            ("抱团观察", "出货"): "转出货",
            ("震荡", "出货"): "转出货",
            ("弱势", "出货"): "转出货",
            # 转入震荡：建仓/抱团信号消失
            ("建仓早期", "震荡"): "转入震荡",
            ("建仓观察", "震荡"): "转入震荡",
            ("抱团", "震荡"): "转入震荡",
            ("抱团观察", "震荡"): "转入震荡",
            # 转入弱势：信号恶化到弱势
            ("建仓早期", "弱势"): "转入弱势",
            ("建仓观察", "弱势"): "转入弱势",
            ("抱团", "弱势"): "转入弱势",
            ("抱团观察", "弱势"): "转入弱势",
            ("出货", "弱势"): "转入弱势",
            ("震荡", "弱势"): "转入弱势",
            # 转为抱团：建仓成功进入锁仓
            ("建仓早期", "抱团"): "转为抱团",
            ("建仓早期", "抱团观察"): "转为抱团",
            ("建仓观察", "抱团"): "转为抱团",
            ("建仓观察", "抱团观察"): "转为抱团",
            # 出货中止：抛压结束，转为正面信号
            ("出货", "建仓早期"): "出货中止",
            ("出货", "建仓观察"): "出货中止",
            ("出货", "抱团"): "出货中止",
            ("出货", "抱团观察"): "出货中止",
            ("出货", "震荡"): "出货中止",
        }

        return CATEGORIES.get((prev_pattern, curr_pattern), "其他变化")

    # ==================== 全市场扫描 ====================

    def scan_all_etfs(self, max_etfs: int = 2000) -> List[Dict]:
        """
        扫描所有ETF的趋势状态。
        批量预加载20天数据后在内存中分析,消除 per-ETF N+1 查询。
        """
        # 获取所有ETF代码(直接从数据库获取全量,避免遗漏)
        all_codes = set(self.db.get_all_etf_codes())

        codes_list = list(all_codes)[:max_etfs]

        # 批量预加载:获取最新50个交易日全量数据
        # P1-2 修复:从20天扩展到50天,使价格位置计算(50日高低点)有足够数据
        all_dates = self.db.get_available_dates()
        if not all_dates:
            return []
        latest_dates = sorted(all_dates, reverse=True)[:50]
        batch = self.db.get_daily_by_dates(latest_dates)  # ← 1次查询替代 N 次

        # 按 code 分组(保证按日期降序)
        code_records: Dict[str, List[Dict]] = {}
        for d in latest_dates:  # 降序遍历,保持 per-code 数据也是降序
            for record in batch.get(d, []):
                c = record['code']
                if c in all_codes:
                    code_records.setdefault(c, []).append(record)

        # 从内存分析
        # P1-2: 50日数据用于价格位置,最近20日用于滚动份额/成交量
        results = []
        for code in codes_list:
            all_records = code_records.get(code, [])
            # 最近20条用于滚动份额和成交量计算
            short_records = all_records[:20]
            trend = self._analyze_trend_from_records(code, short_records, all_records)
            if 'error' not in trend:
                # 计算前一日信号（跳过最新一天）
                prev_records = all_records[1:]  # records[0] 是最近一天
                if prev_records:
                    prev_short = prev_records[:20]
                    prev_trend = self._analyze_trend_from_records(code, prev_short, prev_records)
                    if 'error' not in prev_trend:
                        trend['prev_pattern'] = prev_trend['pattern']
                # 信号变化分类
                trend['signal_change'] = self._classify_signal_change(
                    trend.get('prev_pattern'), trend['pattern']
                )
                results.append(trend)

        # 按信号排序:建仓 > 抱团 > 其他
        pattern_order = {"建仓早期": 0, "建仓观察": 1, "抱团": 2, "抱团观察": 3,
                         "震荡": 4, "弱势": 5, "出货": 6}
        results.sort(key=lambda x: (pattern_order.get(x.get('pattern', '震荡'), 99),
                                     -x.get('rolling', {}).get('10日', 0)))

        return results

    # ==================== 板块信号聚合 ====================

    def aggregate_sector_signals(self, etf_signals: Optional[List[Dict]] = None) -> List[Dict]:
        """
        将个股趋势按板块聚合,输出板块级建仓/抱团信号。
        可传入预计算的 etf_signals(避免调用方重复 scan_all_etfs)。
        """
        if etf_signals is None:
            etf_signals = self.scan_all_etfs()

        sector_signals = defaultdict(lambda: {
            '建仓': 0, '建仓早期': 0, '建仓观察': 0,
            '抱团': 0, '抱团观察': 0,
            '出货': 0, '弱势': 0, '震荡': 0,
            'total': 0, 'total_change_5d': 0, 'total_change_10d': 0,
            '新出现': 0, '加速': 0, '消退': 0, '转出货': 0,
            '转入震荡': 0, '转入弱势': 0, '转为抱团': 0, '出货中止': 0, '其他变化': 0,
            'new_signal_etfs': [],  # 新出现信号的ETF名称列表
        })

        for etf in etf_signals:
            sector = etf.get('sector', '其他')
            pattern = etf.get('pattern', '震荡')
            sector_signals[sector][pattern] += 1
            sector_signals[sector]['total'] += 1
            sector_signals[sector]['total_change_5d'] += etf.get('rolling', {}).get('5日', 0)
            sector_signals[sector]['total_change_10d'] += etf.get('rolling', {}).get('10日', 0)
            # 信号变化计数（9类）
            sc = etf.get('signal_change', '')
            if sc in ('新出现', '加速', '消退', '转出货', '转入震荡', '转入弱势', '转为抱团', '出货中止', '其他变化'):
                sector_signals[sector][sc] += 1
                if sc == '新出现':
                    sector_signals[sector]['new_signal_etfs'].append(
                        f"{etf.get('code', '')} {etf.get('name', '')}"[:20]
                    )

        results = []
        for sector, signals in sector_signals.items():
            if signals['total'] == 0:
                continue

            # 综合评分:建仓+,出货-
            score = (signals['建仓早期'] * 3 + signals['建仓观察'] * 1 +
                     signals['抱团'] * 2 + signals['抱团观察'] * 1 -
                     signals['出货'] * 3 - signals['弱势'] * 1)

            # 板块内信号分歧度：1 - (最集中信号占比)
            # 0 = 全部信号一致，越高=分歧越大
            signal_dist = [signals['建仓早期'], signals['建仓观察'], signals['抱团'],
                           signals['抱团观察'], signals['出货'], signals['弱势'], signals['震荡']]
            max_sig = max(signal_dist)
            divergence = round(1 - max_sig / signals['total'], 2) if signals['total'] > 0 else 0

            results.append({
                'sector': sector,
                'etf_count': signals['total'],
                '建仓信号': signals['建仓早期'] + signals['建仓观察'],
                '抱团信号': signals['抱团'] + signals['抱团观察'],
                '出货信号': signals['出货'],
                '弱势': signals['弱势'],
                '分歧度': divergence,
                '5日累计份额(亿)': round(signals['total_change_5d'], 2),
                '10日累计份额(亿)': round(signals['total_change_10d'], 2),
                '综合评分': score,
                '新出现': signals['新出现'],
                '加速': signals['加速'],
                '消退': signals['消退'],
                '转出货': signals['转出货'],
                '转入震荡': signals['转入震荡'],
                '转入弱势': signals['转入弱势'],
                '转为抱团': signals['转为抱团'],
                '出货中止': signals['出货中止'],
                '其他变化': signals['其他变化'],
                'new_signal_etfs': signals['new_signal_etfs'],
            })

        return sorted(results, key=lambda x: x['综合评分'], reverse=True)
