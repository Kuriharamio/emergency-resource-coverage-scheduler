"""
模块4：交互式应急资源地图可视化
=================================

功能：
1. 读取资源数据 + 空白网格数据
2. 生成 folium 交互式地图
3. 按资源类型区分颜色标记
4. 绘制服务覆盖圆
5. 高亮显示空白区
6. 支持图层开关
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Dict

import folium
import pandas as pd
from geopy.distance import distance

from src.map_base import build_base_map


# 与分析模块保持一致的服务半径配置（单位：km）。
SERVICE_RADIUS_KM: Dict[str, float] = {
    "医院": 3.0,
    "消防站": 3.0,
    "应急避难所": 5.0,
    "应急物资储备库": 5.0,
    "加油站": 2.0,
    "大型超市": 2.0,
}

# 各资源类型颜色。
RESOURCE_COLORS: Dict[str, str] = {
    "医院": "blue",
    "消防站": "orange",
    "应急避难所": "green",
    "应急物资储备库": "purple",
    "加油站": "cadetblue",
    "大型超市": "darkred",
}


def add_resource_layers(resource_df: pd.DataFrame, fmap: folium.Map) -> None:
    """将资源点与覆盖圈添加到地图图层。"""
    for resource_type, radius_km in SERVICE_RADIUS_KM.items():
        type_df = resource_df[resource_df["资源类型"] == resource_type]
        if type_df.empty:
            continue

        marker_layer = folium.FeatureGroup(name=f"{resource_type}-点位", show=True)
        circle_layer = folium.FeatureGroup(name=f"{resource_type}-覆盖范围", show=False)

        color = RESOURCE_COLORS.get(resource_type, "gray")

        for _, row in type_df.iterrows():
            popup_html = (
                f"<b>名称：</b>{row['资源名称']}<br>"
                f"<b>类型：</b>{row['资源类型']}<br>"
                f"<b>地址：</b>{row.get('详细地址', '')}<br>"
                f"<b>电话：</b>{row.get('联系电话', '')}<br>"
                f"<b>评分：</b>{row.get('评分', '')}"
            )

            # 标记点。
            folium.Marker(
                location=[row["纬度"], row["经度"]],
                popup=folium.Popup(popup_html, max_width=350),
                icon=folium.Icon(color=color, icon="info-sign"),
            ).add_to(marker_layer)

            # 覆盖范围圆。
            folium.Circle(
                location=[row["纬度"], row["经度"]],
                radius=radius_km * 1000,
                color=color,
                weight=1,
                fill=True,
                fill_opacity=0.12,
            ).add_to(circle_layer)

        marker_layer.add_to(fmap)
        circle_layer.add_to(fmap)


def add_blank_grid_layer(blank_df: pd.DataFrame, fmap: folium.Map) -> None:
    """将空白网格绘制为红色半透明方块。"""
    if blank_df.empty:
        return

    blank_layer = folium.FeatureGroup(name="资源空白区", show=True)

    for _, row in blank_df.iterrows():
        center_lat = float(row["center_lat"])
        center_lon = float(row["center_lon"])
        grid_size_km = float(row.get("网格边长_km", 0.5))

        # 半边长 250 米。
        half_side_km = grid_size_km / 2

        # 通过 geopy 计算四角点，保证地理距离更准确。
        north = distance(kilometers=half_side_km).destination((center_lat, center_lon), bearing=0)
        south = distance(kilometers=half_side_km).destination((center_lat, center_lon), bearing=180)
        east = distance(kilometers=half_side_km).destination((center_lat, center_lon), bearing=90)
        west = distance(kilometers=half_side_km).destination((center_lat, center_lon), bearing=270)

        bounds = [[south.latitude, west.longitude], [north.latitude, east.longitude]]

        popup = (
            f"空白网格<br>"
            f"资源类型：{row.get('资源类型', '未知')}<br>"
            f"中心点：({center_lon:.6f}, {center_lat:.6f})"
        )

        folium.Rectangle(
            bounds=bounds,
            color="red",
            fill=True,
            fill_opacity=0.22,
            weight=1,
            popup=popup,
        ).add_to(blank_layer)

    blank_layer.add_to(fmap)


def generate_map(city: str, district: str, output_dir: Path) -> Path:
    """生成交互式地图并保存为 HTML。"""
    resource_csv = output_dir / f"{city}_{district}_应急资源数据.csv"
    blank_csv = output_dir / "reports" / f"{city}_{district}_资源空白网格.csv"

    if not resource_csv.exists():
        raise FileNotFoundError(f"未找到资源数据文件：{resource_csv}")

    resource_df = pd.read_csv(resource_csv)
    resource_df["经度"] = pd.to_numeric(resource_df["经度"], errors="coerce")
    resource_df["纬度"] = pd.to_numeric(resource_df["纬度"], errors="coerce")
    resource_df = resource_df.dropna(subset=["经度", "纬度"]).reset_index(drop=True)

    if resource_df.empty:
        raise RuntimeError("资源数据为空，无法绘图。")

    # 地图中心：用资源点均值。
    center_lat = resource_df["纬度"].mean()
    center_lon = resource_df["经度"].mean()

    fmap = build_base_map(center_lat=center_lat, center_lon=center_lon, zoom_start=11)

    add_resource_layers(resource_df, fmap)

    if blank_csv.exists():
        blank_df = pd.read_csv(blank_csv)
        add_blank_grid_layer(blank_df, fmap)

    folium.LayerControl(collapsed=False).add_to(fmap)

    # 增加标题。
    title_html = f"""
    <h3 align='center' style='font-size:16px;'><b>{city}{district}应急资源覆盖与空白区地图</b></h3>
    """
    fmap.get_root().html.add_child(folium.Element(title_html))

    map_dir = output_dir / "maps"
    map_dir.mkdir(parents=True, exist_ok=True)
    map_path = map_dir / f"{city}_{district}_应急资源地图.html"

    fmap.save(str(map_path))
    return map_path


def build_arg_parser() -> argparse.ArgumentParser:
    """命令行参数解析。"""
    parser = argparse.ArgumentParser(description="应急资源地图可视化")
    parser.add_argument("--city", required=True, help="城市名称，例如：深圳市")
    parser.add_argument("--district", required=True, help="区县名称，例如：南山区")
    parser.add_argument("--output-dir", default="output", help="输出目录，默认 output")
    return parser


def main() -> None:
    """脚本入口。"""
    args = build_arg_parser().parse_args()
    map_path = generate_map(args.city, args.district, Path(args.output_dir))
    print(f"地图已生成：{map_path}")


if __name__ == "__main__":
    main()
