"""
模块2：应急资源爬虫核心代码
=================================

功能目标
1. 输入城市和区县，自动抓取6类应急资源。
2. 主数据源使用高德地图 POI 搜索 API（第一优先级）。
3. 可选补充政府官网公开名单（第二优先级，示例为通用正则提取）。
4. 自动去重、过滤无效数据。
5. 支持断点续爬（避免重复请求）。
6. 请求失败自动重试3次，且每次请求间隔1秒。
7. 输出 CSV 文件给后续分析模块使用。

合规声明：
- 本脚本仅用于教学与科研学习。
- 请遵守高德开放平台服务条款，不得用于商业用途。
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd
import requests


# -----------------------------
# 一、全局常量与基础配置
# -----------------------------

# 资源类型与关键词映射：
# 每个资源大类可以对应多个关键词，提升检索完整度。
RESOURCE_KEYWORDS: Dict[str, List[str]] = {
    "医院": ["综合医院", "社区卫生服务中心"],
    "消防站": ["消防站", "消防救援站"],
    "应急避难所": ["应急避难场所", "应急避难所", "避难所"],
    "应急物资储备库": ["应急物资储备库", "救灾物资储备库", "应急物资仓库"],
    "加油站": ["加油站"],
    "大型超市": ["大型超市", "连锁超市", "购物中心"],
}

# 高德 POI 搜索 API 地址。
AMAP_POI_URL = "https://restapi.amap.com/v3/place/text"

# 每页最多 20 条，符合高德文本搜索API常见参数。
POI_PAGE_SIZE = 20

# 请求间隔（秒）。
REQUEST_INTERVAL_SECONDS = 1

# 最大重试次数。
MAX_RETRY = 3


@dataclass
class CrawlConfig:
    """爬虫配置对象，统一管理参数。"""

    city: str
    district: str
    amap_key: str
    output_dir: Path
    gov_urls: Optional[List[str]] = None


def setup_logging(log_dir: Path, city: str, district: str) -> logging.Logger:
    """
    初始化日志系统。

    参数:
        log_dir: 日志目录
        city: 城市名称
        district: 区县名称

    返回:
        配置好的 logger 对象
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / f"{city}_{district}_crawler.log"

    logger = logging.getLogger("emergency_crawler")
    logger.setLevel(logging.INFO)

    # 避免重复添加 handler（多次调用函数时会重复输出）。
    if logger.handlers:
        return logger

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    return logger


def safe_request(url: str, params: dict, logger: logging.Logger) -> Optional[dict]:
    """
    带重试机制的 HTTP GET 请求。

    重试策略：最多 3 次，每次失败后等待 1 秒。
    """
    for attempt in range(1, MAX_RETRY + 1):
        try:
            response = requests.get(url, params=params, timeout=15)
            response.raise_for_status()
            data = response.json()
            return data
        except (requests.RequestException, ValueError) as exc:
            logger.warning("请求失败（第 %s/%s 次）：%s", attempt, MAX_RETRY, exc)
            if attempt < MAX_RETRY:
                time.sleep(1)
            else:
                logger.error("请求最终失败，已超过最大重试次数。")
                return None


def parse_location(location_text: str) -> Tuple[Optional[float], Optional[float]]:
    """
    解析高德返回的 location 字段（格式通常是 "经度,纬度"）。
    """
    if not location_text or "," not in location_text:
        return None, None

    parts = location_text.split(",")
    if len(parts) != 2:
        return None, None

    try:
        lon = float(parts[0])
        lat = float(parts[1])
        return lon, lat
    except ValueError:
        return None, None


def simple_progress(current: int, total: int, prefix: str = "进度") -> None:
    """
    用纯标准库输出一个简单进度条（避免额外依赖）。
    """
    bar_length = 30
    ratio = 0 if total == 0 else current / total
    filled = int(bar_length * ratio)
    bar = "#" * filled + "-" * (bar_length - filled)
    print(f"\r{prefix}: [{bar}] {current}/{total}", end="", flush=True)
    if current >= total:
        print()


def load_checkpoint(checkpoint_file: Path) -> dict:
    """读取断点文件，如果不存在则返回空状态。"""
    if checkpoint_file.exists():
        with checkpoint_file.open("r", encoding="utf-8") as f:
            return json.load(f)
    return {"completed": {}, "records": []}


def save_checkpoint(checkpoint_file: Path, state: dict) -> None:
    """保存断点文件。"""
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    with checkpoint_file.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def fetch_poi_by_keyword(
    city: str,
    district: str,
    keyword: str,
    amap_key: str,
    logger: logging.Logger,
) -> List[dict]:
    """
    按关键词分页抓取 POI。

    返回该关键词抓取到的原始 POI 列表。
    """
    all_pois: List[dict] = []
    page = 1

    while True:
        params = {
            "key": amap_key,
            "keywords": keyword,
            "city": city,
            "citylimit": "true",
            "offset": POI_PAGE_SIZE,
            "page": page,
            "extensions": "all",
            # region 用“区县名”提高命中率；若接口忽略也不会报错。
            "region": district,
        }

        data = safe_request(AMAP_POI_URL, params, logger)
        time.sleep(REQUEST_INTERVAL_SECONDS)

        if data is None:
            # 请求失败，直接结束当前关键词。
            break

        # status=1 代表成功；否则记录后退出。
        if str(data.get("status")) != "1":
            logger.warning("高德返回非成功状态：%s", data)
            break

        pois = data.get("pois", [])
        if not pois:
            # 当前页没有数据，说明翻页结束。
            break

        all_pois.extend(pois)
        logger.info("关键词[%s] 第 %s 页抓取 %s 条", keyword, page, len(pois))

        if len(pois) < POI_PAGE_SIZE:
            # 不满一页时通常说明已到末页。
            break

        page += 1

    return all_pois


def transform_poi_to_record(poi: dict, resource_type: str) -> Optional[dict]:
    """
    将原始 POI 转换为统一记录结构。

    返回 None 表示该条数据无效（例如缺少坐标）。
    """
    lon, lat = parse_location(poi.get("location", ""))
    if lon is None or lat is None:
        return None

    def normalize_text(value: object) -> str:
        """
        将任意类型安全转换为字符串。

        兼容场景：
        - value 是字符串：去首尾空白
        - value 是列表/元组：把元素转字符串后用分号拼接
        - value 是 None：返回空字符串
        - 其他类型：直接 str() 后去空白
        """
        if value is None:
            return ""
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, (list, tuple, set)):
            parts = [str(item).strip() for item in value if str(item).strip()]
            return ";".join(parts)
        return str(value).strip()

    # 高德里电话字段常为 "tel"，但可能不是纯字符串。
    tel = normalize_text(poi.get("tel"))

    # 评分常在 biz_ext 中，格式如 {"rating": "4.3", ...}
    rating = ""
    biz_ext = poi.get("biz_ext")
    if isinstance(biz_ext, dict):
        rating = normalize_text(biz_ext.get("rating", ""))

    return {
        "资源名称": normalize_text(poi.get("name", "")),
        "资源类型": resource_type,
        "详细地址": normalize_text(poi.get("address", "")),
        "经度": lon,
        "纬度": lat,
        "联系电话": tel,
        "评分": rating,
        "数据来源": "高德地图POI",
    }


def fetch_government_supplement(gov_urls: List[str], logger: logging.Logger) -> List[dict]:
    """
    第二优先级：政府官网补充抓取（示例通用版）。

    说明：
    - 各地政府网站结构差异很大，这里采用“通用正则提取”思路。
    - 建议学生在本地把本地区应急管理局公开名单页面URL填到 --gov-url 参数。

    抽取逻辑（演示级）：
    - 在页面文本里匹配“名称 + 地址”样式信息。
    - 若无经纬度，后续可由人工补全或再做地理编码。
    """
    records: List[dict] = []

    # 这个正则只是示例规则：抓取“某某避难所/储备库 + 地址”。
    pattern = re.compile(
        r"(?P<name>[\u4e00-\u9fa5A-Za-z0-9（）()·\-]{4,40}(避难所|避难场所|储备库|储备点))"
        r"[\s\S]{0,30}?(地址|位于)[:：]?"
        r"(?P<addr>[\u4e00-\u9fa5A-Za-z0-9（）()·\-#号室区路街道社区镇乡]{6,80})"
    )

    for url in gov_urls:
        try:
            resp = requests.get(url, timeout=15)
            resp.raise_for_status()
            # 尽量保证中文解码正常。
            if not resp.encoding:
                resp.encoding = "utf-8"
            html = resp.text

            matches = pattern.finditer(html)
            count = 0
            for m in matches:
                name = m.group("name").strip()
                addr = m.group("addr").strip()
                res_type = "应急避难所" if "避" in name else "应急物资储备库"

                records.append(
                    {
                        "资源名称": name,
                        "资源类型": res_type,
                        "详细地址": addr,
                        "经度": "",
                        "纬度": "",
                        "联系电话": "",
                        "评分": "",
                        "数据来源": f"政府官网:{url}",
                    }
                )
                count += 1

            logger.info("政府官网补充抓取：%s，提取 %s 条", url, count)
            time.sleep(REQUEST_INTERVAL_SECONDS)
        except requests.RequestException as exc:
            logger.warning("政府官网抓取失败：%s，原因：%s", url, exc)

    return records


def clean_and_deduplicate(df: pd.DataFrame) -> pd.DataFrame:
    """
    数据清洗与去重：
    1. 名称为空的数据剔除
    2. 坐标缺失的数据剔除（政府补充数据若无坐标会被剔除）
    3. 按“资源名称+详细地址+资源类型”去重
    """
    cleaned = df.copy()

    # 去除名称空值。
    cleaned = cleaned[cleaned["资源名称"].astype(str).str.strip() != ""]

    # 坐标转数值，无法转换的变 NaN。
    cleaned["经度"] = pd.to_numeric(cleaned["经度"], errors="coerce")
    cleaned["纬度"] = pd.to_numeric(cleaned["纬度"], errors="coerce")

    # 过滤坐标缺失。
    cleaned = cleaned.dropna(subset=["经度", "纬度"])

    # 基于关键字段去重。
    cleaned = cleaned.drop_duplicates(subset=["资源名称", "详细地址", "资源类型"], keep="first")

    # 重置索引，方便后续处理。
    cleaned = cleaned.reset_index(drop=True)
    return cleaned


def crawl_emergency_resources(config: CrawlConfig) -> Path:
    """
    主流程函数：执行完整抓取、清洗、保存。

    返回：输出 CSV 路径。
    """
    output_dir = config.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    checkpoint_dir = output_dir / "checkpoints"
    log_dir = output_dir / "logs"

    logger = setup_logging(log_dir, config.city, config.district)
    logger.info("开始抓取：城市=%s，区县=%s", config.city, config.district)

    checkpoint_file = checkpoint_dir / f"{config.city}_{config.district}_checkpoint.json"
    state = load_checkpoint(checkpoint_file)

    # 从断点里读取已完成状态和历史记录。
    completed = state.get("completed", {})
    all_records: List[dict] = state.get("records", [])

    # 计算总关键词数用于进度显示。
    total_keywords = sum(len(v) for v in RESOURCE_KEYWORDS.values())
    done_keywords = 0

    # 先统计已经完成的关键词数。
    for resource_type, keywords in RESOURCE_KEYWORDS.items():
        for keyword in keywords:
            key = f"{resource_type}::{keyword}"
            if completed.get(key):
                done_keywords += 1

    simple_progress(done_keywords, total_keywords, prefix="关键词抓取进度")

    # 第一优先级：高德POI抓取。
    for resource_type, keywords in RESOURCE_KEYWORDS.items():
        for keyword in keywords:
            key = f"{resource_type}::{keyword}"
            if completed.get(key):
                logger.info("跳过已完成关键词：%s", key)
                continue

            logger.info("开始抓取关键词：%s", key)
            pois = fetch_poi_by_keyword(
                city=config.city,
                district=config.district,
                keyword=keyword,
                amap_key=config.amap_key,
                logger=logger,
            )

            converted_count = 0
            for poi in pois:
                record = transform_poi_to_record(poi, resource_type)
                if record is not None:
                    all_records.append(record)
                    converted_count += 1

            logger.info("关键词 %s 转换有效记录 %s 条", key, converted_count)

            # 标记关键词完成，并立刻保存断点（防止中途断电/断网）。
            completed[key] = True
            state = {"completed": completed, "records": all_records}
            save_checkpoint(checkpoint_file, state)

            done_keywords += 1
            simple_progress(done_keywords, total_keywords, prefix="关键词抓取进度")

    # 第二优先级：政府官网补充（可选）。
    if config.gov_urls:
        logger.info("开始政府官网补充抓取，共 %s 个URL", len(config.gov_urls))
        gov_records = fetch_government_supplement(config.gov_urls, logger)
        all_records.extend(gov_records)

    # 转 DataFrame 并清洗。
    if not all_records:
        raise RuntimeError("未抓取到任何数据，请检查城市/区县/API Key 是否正确。")

    raw_df = pd.DataFrame(all_records)
    cleaned_df = clean_and_deduplicate(raw_df)

    # 输出CSV。
    output_csv = output_dir / f"{config.city}_{config.district}_应急资源数据.csv"
    cleaned_df.to_csv(output_csv, index=False, encoding="utf-8-sig", quoting=csv.QUOTE_MINIMAL)

    logger.info("抓取完成：原始 %s 条，清洗后 %s 条", len(raw_df), len(cleaned_df))
    logger.info("CSV已保存：%s", output_csv)

    return output_csv


def build_arg_parser() -> argparse.ArgumentParser:
    """命令行参数解析。"""
    parser = argparse.ArgumentParser(description="应急资源爬虫（高德API优先）")
    parser.add_argument("--city", required=True, help="城市名称，例如：深圳市")
    parser.add_argument("--district", required=True, help="区县名称，例如：南山区")
    parser.add_argument(
        "--amap-key",
        default=os.getenv("AMAP_KEY", ""),
        help="高德Web服务Key；不传则尝试读取环境变量 AMAP_KEY",
    )
    parser.add_argument(
        "--gov-url",
        action="append",
        default=[],
        help="政府官网公开名单URL（可重复传入多个），用于补充抓取",
    )
    parser.add_argument(
        "--output-dir",
        default="output",
        help="输出目录，默认 output",
    )
    return parser


def main() -> None:
    """脚本入口。"""
    parser = build_arg_parser()
    args = parser.parse_args()

    if not args.amap_key:
        raise ValueError("未检测到高德API Key，请通过 --amap-key 或环境变量 AMAP_KEY 提供。")

    config = CrawlConfig(
        city=args.city,
        district=args.district,
        amap_key=args.amap_key,
        output_dir=Path(args.output_dir),
        gov_urls=args.gov_url if args.gov_url else None,
    )

    crawl_emergency_resources(config)


if __name__ == "__main__":
    main()
