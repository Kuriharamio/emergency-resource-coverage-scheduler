"""
深圳市南山区完整演示脚本
========================

用途：
- 一次性串联执行 4 个核心模块（爬虫 -> 分析 -> 地图 -> 调度）。
- 便于课堂演示“从数据到结论”的完整流程。

运行示例：
python run_demo_shenzhen_nanshan.py --amap-key 你的Key
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 确保从项目根目录运行时，也能导入 src 下的模块。
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.coverage_analysis import run_coverage_analysis
from src.emergency_resource_crawler import CrawlConfig, crawl_emergency_resources
from src.map_visualization import generate_map
from src.resource_scheduling import schedule_resources


def build_arg_parser() -> argparse.ArgumentParser:
    """命令行参数定义。"""
    parser = argparse.ArgumentParser(description="深圳龙岗全流程演示")
    parser.add_argument("--amap-key", required=True, help="高德Web服务API Key")
    parser.add_argument("--output-dir", default="output", help="输出目录，默认 output")
    return parser


def main() -> None:
    """按顺序执行完整流程。"""
    args = build_arg_parser().parse_args()

    city = "深圳市"
    district = "南山区"
    output_dir = Path(args.output_dir)

    print("[1/4] 开始抓取应急资源数据...")
    crawl_emergency_resources(
        CrawlConfig(
            city=city,
            district=district,
            amap_key=args.amap_key,
            output_dir=output_dir,
            gov_urls=None,
        )
    )

    print("[2/4] 开始覆盖分析...")
    run_coverage_analysis(city, district, output_dir)

    print("[3/4] 生成交互式地图...")
    map_path = generate_map(city, district, output_dir)

    print("[4/4] 运行应急调度演示...")
    dispatch_result = schedule_resources(
        city=city,
        district=district,
        resource_type="医院",
        quantity=2,
        output_dir=output_dir,
        disaster_lat=22.7200,
        disaster_lon=114.2478,
        amap_key=args.amap_key,
    )

    print("\n=== 演示完成 ===")
    print(f"资源地图：{map_path}")
    print(f"调度方案：{dispatch_result['dispatch_json']}")
    print(f"调度路线：{dispatch_result['dispatch_map']}")


if __name__ == "__main__":
    main()
