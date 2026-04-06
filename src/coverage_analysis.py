"""
模块3：应急资源覆盖分析与空白区识别
====================================

核心任务：
1. 读取模块2生成的 CSV 数据。
2. 按资源类型设置服务半径，计算覆盖情况。
3. 使用 500m × 500m 网格法识别“空白区”。
4. 输出统计报告与空白网格坐标文件。

说明：
- 这里使用“近似平面网格 + Haversine大圆距离”方法。
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd


# -----------------------------
# 一、参数与常量
# -----------------------------

# 各类资源服务半径（单位：公里）。
SERVICE_RADIUS_KM: Dict[str, float] = {
    "医院": 3.0,
    "消防站": 3.0,
    "应急避难所": 5.0,
    "应急物资储备库": 5.0,
    "加油站": 2.0,
    "大型超市": 2.0,
}

# 网格边长：500米 = 0.5公里。
GRID_SIZE_KM = 0.5


def haversine_distance_km(
    lon1: np.ndarray,
    lat1: np.ndarray,
    lon2: np.ndarray,
    lat2: np.ndarray,
) -> np.ndarray:
    """
    计算两组经纬度之间的大圆距离（单位：公里）。

    支持 numpy 向量化计算，速度较快。
    """
    # 地球平均半径（公里）。
    earth_radius = 6371.0

    lon1_rad = np.radians(lon1)
    lat1_rad = np.radians(lat1)
    lon2_rad = np.radians(lon2)
    lat2_rad = np.radians(lat2)

    dlon = lon2_rad - lon1_rad
    dlat = lat2_rad - lat1_rad

    a = np.sin(dlat / 2.0) ** 2 + np.cos(lat1_rad) * np.cos(lat2_rad) * np.sin(dlon / 2.0) ** 2
    c = 2 * np.arcsin(np.sqrt(a))

    return earth_radius * c


def km_to_lat_degree(km: float) -> float:
    """公里换算为纬度差（度）。"""
    return km / 111.0


def km_to_lon_degree(km: float, latitude: float) -> float:
    """公里换算为经度差（度），与纬度相关。"""
    return km / (111.0 * math.cos(math.radians(latitude)) + 1e-9)


def build_grid_centers(
    min_lon: float,
    max_lon: float,
    min_lat: float,
    max_lat: float,
    grid_size_km: float,
) -> pd.DataFrame:
    """
    按给定边界生成网格中心点。

    返回 DataFrame 字段：
    - grid_id
    - center_lon
    - center_lat
    """
    center_lat_ref = (min_lat + max_lat) / 2

    # 把 0.5km 转换成经纬度步长。
    lat_step = km_to_lat_degree(grid_size_km)
    lon_step = km_to_lon_degree(grid_size_km, center_lat_ref)

    lats = np.arange(min_lat, max_lat + lat_step, lat_step)
    lons = np.arange(min_lon, max_lon + lon_step, lon_step)

    records = []
    grid_id = 0

    # 每个“网格单元”以左下角坐标形成，中心点为 + half step。
    for lat in lats:
        for lon in lons:
            grid_id += 1
            records.append(
                {
                    "grid_id": grid_id,
                    "center_lon": lon + lon_step / 2,
                    "center_lat": lat + lat_step / 2,
                }
            )

    return pd.DataFrame(records)


def classify_resource_types(df: pd.DataFrame) -> pd.DataFrame:
    """
    保证资源类型在我们定义的6类之内。
    未识别类型将过滤掉，保证后续统计一致。
    """
    result = df.copy()
    result = result[result["资源类型"].isin(SERVICE_RADIUS_KM.keys())].reset_index(drop=True)
    return result


def coverage_for_type(resources_df: pd.DataFrame, grid_df: pd.DataFrame, radius_km: float) -> pd.Series:
    """
    计算某一资源类型下，每个网格是否被覆盖。

    覆盖判定：网格中心到“至少一个同类资源点”的距离 <= 服务半径。
    """
    if resources_df.empty:
        return pd.Series(False, index=grid_df.index)

    resource_lons = resources_df["经度"].to_numpy(dtype=float)
    resource_lats = resources_df["纬度"].to_numpy(dtype=float)

    grid_lons = grid_df["center_lon"].to_numpy(dtype=float)
    grid_lats = grid_df["center_lat"].to_numpy(dtype=float)

    covered = np.zeros(len(grid_df), dtype=bool)

    # 对每个网格中心，计算到所有资源点距离；取最小值。
    for i in range(len(grid_df)):
        dists = haversine_distance_km(
            lon1=np.full_like(resource_lons, grid_lons[i]),
            lat1=np.full_like(resource_lats, grid_lats[i]),
            lon2=resource_lons,
            lat2=resource_lats,
        )
        covered[i] = np.min(dists) <= radius_km

    return pd.Series(covered, index=grid_df.index)


def run_coverage_analysis(city: str, district: str, output_dir: Path) -> Dict[str, Path]:
    """
    执行完整覆盖分析流程，并输出文件。

    输出：
    - 覆盖统计 CSV
    - 空白网格 CSV
    - 文本报告 TXT
    """
    input_csv = output_dir / f"{city}_{district}_应急资源数据.csv"
    if not input_csv.exists():
        raise FileNotFoundError(f"未找到输入文件：{input_csv}。请先运行爬虫模块。")

    # 读取数据。
    df = pd.read_csv(input_csv)

    # 基础数据清洗。
    df["经度"] = pd.to_numeric(df["经度"], errors="coerce")
    df["纬度"] = pd.to_numeric(df["纬度"], errors="coerce")
    df = df.dropna(subset=["经度", "纬度"]).reset_index(drop=True)
    df = classify_resource_types(df)

    if df.empty:
        raise RuntimeError("输入数据为空或资源类型不符合预设6类，无法进行覆盖分析。")

    # 根据资源点包围盒生成网格。为避免边缘资源被截断，边界向外扩展 1km。
    margin_km = 1.0
    min_lon = df["经度"].min() - km_to_lon_degree(margin_km, df["纬度"].mean())
    max_lon = df["经度"].max() + km_to_lon_degree(margin_km, df["纬度"].mean())
    min_lat = df["纬度"].min() - km_to_lat_degree(margin_km)
    max_lat = df["纬度"].max() + km_to_lat_degree(margin_km)

    grid_df = build_grid_centers(min_lon, max_lon, min_lat, max_lat, GRID_SIZE_KM)

    summary_records: List[dict] = []
    blank_grid_records: List[dict] = []

    # 分资源类型计算覆盖。
    for resource_type, radius_km in SERVICE_RADIUS_KM.items():
        type_df = df[df["资源类型"] == resource_type]
        covered_mask = coverage_for_type(type_df, grid_df, radius_km)

        total_grid_count = len(grid_df)
        covered_count = int(covered_mask.sum())
        blank_count = total_grid_count - covered_count

        coverage_rate = 0.0 if total_grid_count == 0 else covered_count / total_grid_count * 100
        blank_area = blank_count * (GRID_SIZE_KM * GRID_SIZE_KM)  # km²

        summary_records.append(
            {
                "资源类型": resource_type,
                "资源点数量": len(type_df),
                "服务半径_km": radius_km,
                "网格总数": total_grid_count,
                "覆盖网格数": covered_count,
                "覆盖率_%": round(coverage_rate, 2),
                "空白网格数": blank_count,
                "空白区面积_km2": round(blank_area, 2),
            }
        )

        # 记录空白网格位置（中心点坐标）。
        blank_df = grid_df.loc[~covered_mask, ["grid_id", "center_lon", "center_lat"]].copy()
        blank_df["资源类型"] = resource_type

        # 同时记录网格边长，供地图可视化模块绘制方格时使用。
        blank_df["网格边长_km"] = GRID_SIZE_KM

        blank_grid_records.extend(blank_df.to_dict(orient="records"))

    summary_df = pd.DataFrame(summary_records)
    blank_grid_df = pd.DataFrame(blank_grid_records)

    # 输出目录。
    reports_dir = output_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    summary_csv = reports_dir / f"{city}_{district}_覆盖统计.csv"
    blank_csv = reports_dir / f"{city}_{district}_资源空白网格.csv"
    report_txt = reports_dir / f"{city}_{district}_应急资源覆盖分析报告.txt"

    summary_df.to_csv(summary_csv, index=False, encoding="utf-8-sig")
    blank_grid_df.to_csv(blank_csv, index=False, encoding="utf-8-sig")

    # 生成文字报告。
    lines = []
    lines.append(f"城市应急资源覆盖分析报告 - {city}{district}")
    lines.append("=" * 60)
    lines.append(f"资源点总数：{len(df)}")
    lines.append(f"网格总数：{len(grid_df)}（网格边长 {int(GRID_SIZE_KM * 1000)} 米）")
    lines.append("")

    for _, row in summary_df.iterrows():
        lines.append(f"【{row['资源类型']}】")
        lines.append(f"- 资源点数量：{int(row['资源点数量'])}")
        lines.append(f"- 服务半径：{row['服务半径_km']} km")
        lines.append(f"- 覆盖率：{row['覆盖率_%']}%")
        lines.append(f"- 空白区面积：{row['空白区面积_km2']} km²")

        # 提供最多5个空白网格坐标示例，便于报告引用。
        sample_blanks = blank_grid_df[blank_grid_df["资源类型"] == row["资源类型"]].head(5)
        if not sample_blanks.empty:
            lines.append("- 空白网格示例坐标（中心点，经度/纬度）：")
            for _, blank in sample_blanks.iterrows():
                lines.append(
                    f"  * ({blank['center_lon']:.6f}, {blank['center_lat']:.6f})"
                )
        lines.append("")

    lines.append("说明：空白网格表示该网格中心点不在任何同类资源服务半径内。")

    report_txt.write_text("\n".join(lines), encoding="utf-8")

    return {
        "summary_csv": summary_csv,
        "blank_csv": blank_csv,
        "report_txt": report_txt,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    """命令行参数定义。"""
    parser = argparse.ArgumentParser(description="应急资源覆盖分析与空白区识别")
    parser.add_argument("--city", required=True, help="城市名称，例如：深圳市")
    parser.add_argument("--district", required=True, help="区县名称，例如：南山区")
    parser.add_argument("--output-dir", default="output", help="输出目录，默认 output")
    return parser


def main() -> None:
    """脚本入口。"""
    args = build_arg_parser().parse_args()
    result = run_coverage_analysis(args.city, args.district, Path(args.output_dir))

    print("覆盖分析完成，输出文件：")
    for k, v in result.items():
        print(f"- {k}: {v}")


if __name__ == "__main__":
    main()
