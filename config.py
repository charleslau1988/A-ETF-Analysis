# -*- coding: utf-8 -*-
"""
配置中心：路径、Cookie、板块分类映射
"""

import os
import yaml
from datetime import datetime
from dotenv import load_dotenv

# ============ 路径 ============
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
REPORT_DIR = os.path.join(OUTPUT_DIR, "reports")
CSV_DIR = os.path.join(OUTPUT_DIR, "csv")
LOGS_DIR = os.path.join(BASE_DIR, "logs")
DB_PATH = os.path.join(DATA_DIR, "etf_analysis.db")

for d in [DATA_DIR, REPORT_DIR, CSV_DIR, LOGS_DIR]:
    os.makedirs(d, exist_ok=True)

# ============ 加载环境变量 ============
load_dotenv(os.path.join(BASE_DIR, ".env"))

# ============ 集思录 API ============
JISILU_LIST_URL = "https://www.jisilu.cn/data/etf/etf_list/"
JISILU_DETAIL_URL = "https://www.jisilu.cn/data/etf/detail_hists/"

COOKIES = {
    "HMACCOUNT": os.environ.get("JISILU_HMACCOUNT", ""),
    "kbz_newcookie": os.environ.get("JISILU_KBZ_NEWCOOKIE", ""),
    "kbzw__Session": os.environ.get("JISILU_SESSION", ""),
    "kbzw__user_login": os.environ.get("JISILU_USER_LOGIN", ""),
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://www.jisilu.cn/data/etf/",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
}

# ============ 板块分类规则（从 sectors.yaml 加载） ============
_sectors_cfg_path = os.path.join(BASE_DIR, "sectors.yaml")
try:
    with open(_sectors_cfg_path, encoding="utf-8") as _f:
        _sectors_cfg = yaml.safe_load(_f)
except FileNotFoundError:
    raise FileNotFoundError(f"板块配置文件缺失: {_sectors_cfg_path}")
except yaml.YAMLError as e:
    raise ValueError(f"板块配置文件格式错误: {e}")

if not isinstance(_sectors_cfg, dict) or not all(k in _sectors_cfg for k in ("sector_map", "index_sector_rules", "core_sectors")):
    raise ValueError("sectors.yaml 缺少必要字段: sector_map, index_sector_rules, core_sectors")

SECTOR_MAP: dict = _sectors_cfg["sector_map"]
INDEX_SECTOR_RULES: list = _sectors_cfg["index_sector_rules"]
CORE_SECTORS: list = _sectors_cfg["core_sectors"]

# P2-2: 预编译 INDEX_SECTOR_RULES，按关键词长度降序排列
# 确保长关键词优先匹配（如 "科创半导体" > "科创"）
_SORTED_INDEX_SECTOR_RULES = sorted(
    INDEX_SECTOR_RULES, key=lambda x: len(x[0]), reverse=True
)

# 反向映射：板块 → ETF代码列表
SECTOR_ETF_CODES: dict = {}
for _code, _sector in SECTOR_MAP.items():
    SECTOR_ETF_CODES.setdefault(_sector, []).append(_code)

# ============ 分析参数 ============
ROLLING_DAYS = [3, 5, 10, 20]  # 滚动计算周期

# 建仓/抱团/出货 判断阈值
PATTERN_CONFIG = {
    "建仓": {
        "min_rolling_increase_3d": 0.5,    # 3日累计份额变动 > 0.5亿份
        "price_near_low_pct": 20,          # 价格在50日低点附近（距低点 < 20%）
        "volume_increasing": True,         # 成交量趋势放大
    },
    "抱团": {
        "min_rolling_increase_10d": 1.0,   # 10日累计份额变动 > 1亿份
        "price_near_high_pct": 15,         # 价格在50日高点附近（距高点 < 15%）
        "volume_shrinking": True,          # 成交量趋势缩小（锁仓特征）
    },
    "出货": {
        "max_rolling_increase_3d": -0.5,   # 3日累计份额变动 < -0.5亿份
        "price_stable_or_down": True,      # 价格不涨或下跌
    },
}


def get_sector(code, index_nm=''):
    """
    根据ETF代码和指数名称判断板块。
    优先级：指数名关键词 > ETF代码映射 > 其他
    """
    if index_nm:
        # P2-2: 使用预编译的有序列表（长关键词优先匹配）
        for keyword, sector in _SORTED_INDEX_SECTOR_RULES:
            if keyword in index_nm:
                return sector
    return SECTOR_MAP.get(code, "其他")


def today_str():
    return datetime.now().strftime("%Y-%m-%d")


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def wan_to_yi(v_wan):
    """万份 → 亿份"""
    return v_wan / 10000