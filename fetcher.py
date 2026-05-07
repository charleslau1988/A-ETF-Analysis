# -*- coding: utf-8 -*-
"""
数据获取层：封装集思录 API 调用。
  列表API  → 全市场当日数据（1次调用）
  详情API  → 单只ETF历史份额（最多50天，用于首次回填）
"""

import logging
import threading
import concurrent.futures
import requests
import time
import random
from typing import List, Dict, Optional
from functools import wraps

from config import (
    JISILU_LIST_URL, JISILU_DETAIL_URL,
    COOKIES, HEADERS, get_sector,
)

logger = logging.getLogger(__name__)


# ============ 请求重试装饰器 ============

def _retry_request(func):
    """请求重试装饰器：网络错误后等3s/6s重试，最多3次（非网络异常不重试）"""
    @wraps(func)
    def wrapper(*args, **kwargs):
        for attempt in range(3):
            try:
                return func(*args, **kwargs)
            except (requests.ConnectionError, requests.Timeout) as e:
                if attempt == 2:
                    raise
                wait = 3 * (2 ** attempt) + random.uniform(0, 2)
                logger.warning(f"  {func.__name__} 第{attempt+1}次失败: {e}, {wait:.1f}s后重试...")
                time.sleep(wait)
    return wrapper


# ============ 工具函数 ============

def safe_float(v, default=0.0) -> float:
    """安全转 float"""
    try:
        if v is None or v == '-' or v == '--':
            return default
        return float(str(v).replace(',', ''))
    except (ValueError, TypeError):
        return default


def safe_int(v, default=0) -> int:
    try:
        if v is None or v == '-':
            return default
        return int(float(str(v).replace(',', '')))
    except (ValueError, TypeError):
        return default


# ============ HTTP Session ============

def create_session() -> requests.Session:
    """创建带Cookie的requests Session"""
    s = requests.Session()
    s.headers.update(HEADERS)
    s.cookies.update(COOKIES)
    return s


# ============ 列表API（全市场当日数据） ============

@_retry_request
def fetch_all_etfs(session: Optional[requests.Session] = None) -> List[Dict]:
    """
    从集思录拉取全量ETF当日数据（一次API调取所有类型）
    返回解析后的结构化列表
    """
    if session is None:
        session = create_session()

    # 只请求type=2一次，类型在parse_list_data中根据名称/代码判断
    time.sleep(random.uniform(0.3, 0.8))
    try:
        r = session.post(
            JISILU_LIST_URL,
            data={"type": "2", "is_search": "1", "page": "1", "limit": "2000"},
            timeout=30,
        )
        j = r.json()
        rows = j.get('rows', [])
        all_etfs = []
        for row in rows:
            cell = row['cell']
            cell['_type_label'] = '指数ETF'  # 临时标记，后续在parse_list_data中覆盖
            all_etfs.append(cell)
        logger.info(f"  全量ETF: {len(rows)} 只")
    except Exception as e:
        logger.error(f"拉取ETF列表失败: {e}")
        all_etfs = []

    return all_etfs


def parse_list_data(raw_etfs: List[Dict]) -> List[Dict]:
    """
    将列表API的原始数据解析为结构化记录，
    同时为主推板块ETF标记板块分类。
    根据ETF名称关键词和代码范围确定type：
    - 名称含"货币" → 货币ETF
    - 代码511开头且名称含"短融"/"债券" → 货币ETF
    - 名称含"黄金" → 黄金ETF
    - 其余 → 指数ETF
    """
    parsed = []
    for e in raw_etfs:
        code = e.get('fund_id', '')
        name = e.get('fund_nm', '')
        amount = safe_float(e.get('amount'))
        incr = safe_float(e.get('amount_incr'))
        rate = safe_float(e.get('amount_increase_rt'))
        price = safe_float(e.get('price'))
        volume = safe_float(e.get('volume'))
        increase_rt = safe_float(e.get('increase_rt'))
        pre_close = safe_float(e.get('pre_close'))
        nav = safe_float(e.get('fund_nav'))
        discount = e.get('iopv_discount_rt', '-')

        # 解析带%号的折溢价
        discount_val = 0.0
        if isinstance(discount, str) and discount.endswith('%'):
            try:
                discount_val = float(discount.replace('%', ''))
            except ValueError:
                pass
        elif isinstance(discount, (int, float)):
            discount_val = float(discount)

        # 根据名称和代码确定ETF类型
        etf_type = '指数ETF'  # 默认
        if '货币' in name:
            etf_type = '货币ETF'
        elif code.startswith('511') and ('短融' in name or '债券' in name):
            etf_type = '货币ETF'
        elif '黄金' in name:
            etf_type = '黄金ETF'

        record = {
            'code': code,
            'name': name,
            'type': etf_type,
            'sector': get_sector(code, e.get('index_nm', '')),
            'issuer': e.get('issuer_nm', '-'),
            'index_name': e.get('index_nm', '-'),
            'fee': safe_float(e.get('fee')),
            'm_fee': safe_float(e.get('m_fee')),
            't_fee': safe_float(e.get('t_fee')),
            'creation_unit': e.get('creation_unit', '-'),
            't0': e.get('t0', '-'),
            # ---- 日频数据 ----
            'date': (e.get('amount_dt', '') or '')[:10],
            'shares': amount,
            'shares_change': incr,
            'change_rate': rate,
            'price': price,
            'pre_close': pre_close,
            'change_pct': increase_rt,
            'volume': volume,
            'nav': nav,
            'nav_date': e.get('nav_dt', ''),
            'discount_rt': discount_val,
            'idx_incr_rt': safe_float(e.get('index_increase_rt')),
        }
        parsed.append(record)
    return parsed


def parse_detail_row(code: str, cell: Dict, prev_price: Optional[float] = None) -> Dict:
    """解析单条详情API返回的历史记录。
    
    Args:
        code: ETF代码
        cell: 详情API返回的cell数据
        prev_price: 前一交易日的收盘价（用于计算涨跌幅）
    """
    shares = safe_float(cell.get('amount'))
    incr = safe_float(cell.get('amount_incr'))
    rate = safe_float(cell.get('increase_rt'))
    price = safe_float(cell.get('trade_price'))
    volume = safe_float(cell.get('volume'))
    nav = safe_float(cell.get('fund_nav'))

    # 解析折溢价
    disc = cell.get('discount_rt', '-')
    discount_val = 0.0
    if isinstance(disc, str) and disc.endswith('%'):
        try:
            discount_val = float(disc.replace('%', ''))
        except ValueError:
            pass

    # P0-1修复：尝试从API提取涨跌幅和昨收价，避免硬编码0导致虚假出货信号
    # 如果API未提供 increase_rt（None），才尝试用价格推算
    raw_incr = cell.get('increase_rt')
    if raw_incr is not None and raw_incr != '-':
        change_pct = safe_float(raw_incr)
        pre_close = safe_float(cell.get('yesterday_price'))
    else:
        # API未提供涨跌幅，尝试用价格推算
        pre_close = safe_float(cell.get('yesterday_price'))
        if pre_close > 0 and price > 0:
            change_pct = (price - pre_close) / pre_close * 100
        elif prev_price is not None and prev_price > 0 and price > 0:
            change_pct = (price - prev_price) / prev_price * 100
        else:
            change_pct = None

    # pre_close：如果无法从API获取，设为None（不要设为0）
    if pre_close == 0.0:
        if prev_price is not None and prev_price > 0:
            pre_close = prev_price
        else:
            pre_close = None

    return {
        'code': code,
        'date': cell.get('hist_dt', ''),
        'shares': shares,
        'shares_change': incr,
        'change_rate': rate,
        'price': price,
        'volume': volume,
        'nav': nav,
        'nav_date': cell.get('nav_dt', ''),
        'discount_rt': discount_val,
        'idx_incr_rt': safe_float(cell.get('idx_incr_rt')),
        'pre_close': pre_close,
        'change_pct': change_pct,
    }


# ============ 详情API（单只ETF历史） ============

@_retry_request
def fetch_etf_history(code: str, session: Optional[requests.Session] = None,
                      limit: int = 2000) -> List[Dict]:
    """
    获取单只ETF的历史份额数据（集思录最多返回50条）。
    返回按日期从新到旧排列的记录列表。
    """
    if session is None:
        session = create_session()

    # 添加随机间隔避免触发限流
    time.sleep(random.uniform(0.3, 0.8))
    try:
        r = session.post(
            JISILU_DETAIL_URL,
            data={"fund_id": code, "page": "1", "limit": str(limit)},
            timeout=30,
        )
        j = r.json()
        rows = j.get('rows', [])
        records = []
        for i, row in enumerate(rows):
            cell = row.get('cell', {})
            # P0-1：传递前一交易日的价格，用于计算涨跌幅
            prev_price = None
            if i < len(rows) - 1:
                next_cell = rows[i + 1].get('cell', {})
                next_price = safe_float(next_cell.get('trade_price'))
                if next_price > 0:
                    prev_price = next_price
            record = parse_detail_row(code, cell, prev_price)
            records.append(record)
        return records
    except Exception as e:
        logger.error(f"获取 {code} 历史数据失败: {e}")
        return []


def fetch_etfs_history(codes: List[str],
                       session: Optional[requests.Session] = None,  # 保留参数兼容性，但不再用于线程共享
                       max_workers: int = 5) -> Dict[str, List[Dict]]:
    """
    批量获取多只ETF的历史份额数据（并行拉取，ThreadPoolExecutor）。
    返回 {code: [records]}
    注意：每个线程创建独立的 requests.Session，确保线程安全（P1-3修复）。
    """
    result = {}
    total = len(codes)
    completed = 0
    lock = threading.Lock()

    # P1-3 修复：每个线程创建独立 Session，避免 requests.Session 线程不安全
    def _fetch_one(code: str) -> tuple:
        thread_session = create_session()
        records = fetch_etf_history(code, thread_session)
        return code, records

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(_fetch_one, code): code for code in codes}
        for future in concurrent.futures.as_completed(futures):
            code = futures[future]
            try:
                code_result, records = future.result()
                with lock:
                    if records:
                        result[code] = records
                    completed += 1
                    if completed % 50 == 0 or completed == total:
                        logger.info(f"  回填进度 [{completed}/{total}]")
            except Exception as e:
                with lock:
                    completed += 1
                    logger.error(f"  回填 {code} 失败: {e}")

    logger.info(f"  回填完成: {len(result)}/{total} 只ETF有数据")
    return result


# ============ Cookie 验证 ============

def verify_cookie(session: Optional[requests.Session] = None) -> bool:
    """验证当前Cookie是否有效"""
    if session is None:
        session = create_session()
    try:
        r = session.post(
            JISILU_LIST_URL,
            data={"type": "2", "is_search": "1", "page": "1", "limit": "5"},
            timeout=15,
        )
        j = r.json()
        rows = j.get('rows', [])
        valid = len(rows) > 0
        if not valid:
            logger.error("Cookie无效：接口返回空数据")
        return valid
    except Exception as e:
        logger.error(f"Cookie验证失败: {e}")
        return False