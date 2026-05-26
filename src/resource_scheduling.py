"""
模块5：简单应急资源调度模型
===========================

目标：
1. 输入灾害点（经纬度或地址）
2. 指定资源类型与需求数量
3. 自动筛选最近的3个可用资源点
4. 计算距离与预估时间
5. 输出最优调度方案，并生成路线地图

算法说明
- 我们把“灾害点 + 资源点”看成图中的节点。
- 节点之间的边权重是“直线距离”。
- 用 Dijkstra 算法求最短路径（在这个简化模型里，通常是直接连线最短）。
- 若提供 amap_key，会用高德驾车路径生成路线（仅用于地图绘制与展示）。
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import folium
import networkx as nx
import pandas as pd
import requests
from scipy.spatial.distance import cdist

from src.map_base import build_base_map


# 平均行驶速度（km/h），用于估算时间。
AVERAGE_SPEED_KMH = 40.0

# 当资源数据中没有“可调度数量”字段时，给一个教学演示默认值。
DEFAULT_CAPACITY: Dict[str, int] = {
    "医院": 5,
    "消防站": 3,
    "应急避难所": 20,
    "应急物资储备库": 50,
    "加油站": 10,
    "大型超市": 30,
}


# -----------------------------
# 一、基础地理计算
# -----------------------------

def haversine_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """计算两点球面距离（km）。"""
    earth_r = 6371.0
    lon1, lat1, lon2, lat2 = map(math.radians, [lon1, lat1, lon2, lat2])
    dlon = lon2 - lon1
    dlat = lat2 - lat1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    c = 2 * math.asin(math.sqrt(a))
    return earth_r * c


def geocode_address(address: str, amap_key: str) -> Tuple[float, float]:
    """
    使用高德地理编码 API 将地址转经纬度。

    地址输入模式需要 amap_key。
    """
    url = "https://restapi.amap.com/v3/geocode/geo"
    params = {"key": amap_key, "address": address}
    resp = requests.get(url, params=params, timeout=15)
    resp.raise_for_status()
    data = resp.json()

    if str(data.get("status")) != "1" or int(data.get("count", 0)) == 0:
        raise ValueError(f"地址解析失败：{address}")

    location = data["geocodes"][0]["location"]
    lon_text, lat_text = location.split(",")
    return float(lon_text), float(lat_text)


def decode_amap_polyline(polyline_text: str) -> List[List[float]]:
    """解析高德 polyline 为 folium 可用的 [lat, lon] 列表。"""
    points: List[List[float]] = []
    for pair in polyline_text.split(";"):
        if not pair:
            continue
        lon_text, lat_text = pair.split(",")
        points.append([float(lat_text), float(lon_text)])
    return points


def fetch_amap_driving_route(
    origin_lon: float,
    origin_lat: float,
    dest_lon: float,
    dest_lat: float,
    amap_key: str,
) -> Optional[dict]:
    """获取高德驾车路径，返回距离/时间与路线点位。"""
    if not amap_key:
        return None

    url = "https://restapi.amap.com/v3/direction/driving"
    params = {
        "key": amap_key,
        "origin": f"{origin_lon},{origin_lat}",
        "destination": f"{dest_lon},{dest_lat}",
        "extensions": "base",
        "strategy": "0",
    }

    try:
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
    except requests.RequestException:
        return None

    data = resp.json()
    if str(data.get("status")) != "1":
        return None

    route = data.get("route", {})
    paths = route.get("paths") or []
    if not paths:
        return None

    path = paths[0]
    distance_m = int(path.get("distance", 0))
    duration_s = int(path.get("duration", 0))
    polyline_points: List[List[float]] = []

    for step in path.get("steps", []) or []:
        polyline_text = step.get("polyline", "")
        if not polyline_text:
            continue
        polyline_points.extend(decode_amap_polyline(polyline_text))

    if not polyline_points:
        return None

    return {
        "distance_km": round(distance_m / 1000, 3) if distance_m else None,
        "duration_min": round(duration_s / 60, 1) if duration_s else None,
        "polyline": polyline_points,
    }


# -----------------------------
# 二、调度核心
# -----------------------------

def prepare_resources(df: pd.DataFrame, resource_type: str) -> pd.DataFrame:
    """
    过滤资源类型，并补齐“可调度数量”字段。
    """
    resource_df = df[df["资源类型"] == resource_type].copy()

    if resource_df.empty:
        raise ValueError(f"没有找到资源类型：{resource_type}")

    # 如果没有该字段，则按默认值填充。
    if "可调度数量" not in resource_df.columns:
        resource_df["可调度数量"] = DEFAULT_CAPACITY.get(resource_type, 1)

    resource_df["可调度数量"] = pd.to_numeric(resource_df["可调度数量"], errors="coerce").fillna(0).astype(int)
    resource_df = resource_df[resource_df["可调度数量"] > 0].reset_index(drop=True)

    if resource_df.empty:
        raise ValueError(f"资源类型 {resource_type} 没有可调度点位。")

    return resource_df


def build_dispatch_graph(disaster_lon: float, disaster_lat: float, resource_df: pd.DataFrame) -> nx.Graph:
    """
    构建调度图：
    - 一个灾害点节点：DISASTER
    - 多个资源点节点：RES_i
    - 边权重：两点直线距离（km）
    """
    graph = nx.Graph()
    graph.add_node("DISASTER", lon=disaster_lon, lat=disaster_lat)

    for idx, row in resource_df.iterrows():
        node_id = f"RES_{idx}"
        graph.add_node(node_id, lon=float(row["经度"]), lat=float(row["纬度"]))

    # 简化模型：灾害点与所有资源点直接连边。
    for idx, row in resource_df.iterrows():
        node_id = f"RES_{idx}"
        dist_km = haversine_km(
            disaster_lon,
            disaster_lat,
            float(row["经度"]),
            float(row["纬度"]),
        )
        graph.add_edge("DISASTER", node_id, weight=dist_km)

    # 资源点之间也连边（展示完整图思想，Dijkstra更具教学意义）。
    coords = resource_df[["经度", "纬度"]].to_numpy(dtype=float)
    if len(coords) >= 2:
        # cdist先算“欧式距离（经纬度度数）”，这里只用于快速遍历配对；
        # 真正边权仍用 haversine_km 计算。
        _ = cdist(coords, coords, metric="euclidean")
        for i in range(len(resource_df)):
            for j in range(i + 1, len(resource_df)):
                dist_km = haversine_km(
                    float(resource_df.loc[i, "经度"]),
                    float(resource_df.loc[i, "纬度"]),
                    float(resource_df.loc[j, "经度"]),
                    float(resource_df.loc[j, "纬度"]),
                )
                graph.add_edge(f"RES_{i}", f"RES_{j}", weight=dist_km)

    return graph


def schedule_resources(
    city: str,
    district: str,
    resource_type: str,
    quantity: int,
    output_dir: Path,
    disaster_lon: Optional[float] = None,
    disaster_lat: Optional[float] = None,
    disaster_address: Optional[str] = None,
    amap_key: str = "",
    use_route: bool = True,
) -> Dict[str, Path]:
    """
    执行调度流程，并输出：
    - 调度方案 JSON
    - 调度路线 HTML 地图
    """
    if quantity <= 0:
        raise ValueError("需求数量 quantity 必须大于0")

    # 若只提供地址，调用地理编码。
    if disaster_address and (disaster_lon is None or disaster_lat is None):
        if not amap_key:
            raise ValueError("地址模式需要提供 --amap-key")
        disaster_lon, disaster_lat = geocode_address(disaster_address, amap_key)

    if disaster_lon is None or disaster_lat is None:
        raise ValueError("请提供灾害点经纬度，或提供灾害地址 + amap_key")

    resource_csv = output_dir / f"{city}_{district}_应急资源数据.csv"
    if not resource_csv.exists():
        raise FileNotFoundError(f"未找到资源数据文件：{resource_csv}")

    df = pd.read_csv(resource_csv)
    df["经度"] = pd.to_numeric(df["经度"], errors="coerce")
    df["纬度"] = pd.to_numeric(df["纬度"], errors="coerce")
    df = df.dropna(subset=["经度", "纬度"]).reset_index(drop=True)

    resource_df = prepare_resources(df, resource_type)

    # 构建图并计算从灾害点到各资源点的最短路径长度。
    graph = build_dispatch_graph(disaster_lon, disaster_lat, resource_df)

    candidate_records: List[dict] = []
    for idx, row in resource_df.iterrows():
        node_id = f"RES_{idx}"
        dist_km = nx.shortest_path_length(graph, source="DISASTER", target=node_id, weight="weight")
        eta_min = dist_km / AVERAGE_SPEED_KMH * 60

        candidate_records.append(
            {
                "node_id": node_id,
                "资源名称": row["资源名称"],
                "资源类型": row["资源类型"],
                "详细地址": row.get("详细地址", ""),
                "经度": float(row["经度"]),
                "纬度": float(row["纬度"]),
                "可调度数量": int(row["可调度数量"]),
                "最短距离_km": round(dist_km, 3),
                "预估时间_min": round(eta_min, 1),
            }
        )

    # 先按距离排序，再取最近3个可用点。
    candidates_df = pd.DataFrame(candidate_records).sort_values(by=["最短距离_km", "可调度数量"], ascending=[True, False])
    nearest_three = candidates_df.head(3).copy()

    # 在最近3点中进行“需求分配”：优先分配给最近点。
    remaining = quantity
    dispatch_plan = []

    for _, row in nearest_three.iterrows():
        alloc = min(int(row["可调度数量"]), remaining)
        if alloc <= 0:
            continue

        dispatch_plan.append(
            {
                "资源名称": row["资源名称"],
                "资源类型": row["资源类型"],
                "分配数量": alloc,
                "可调度数量": int(row["可调度数量"]),
                "最短距离_km": float(row["最短距离_km"]),
                "预估时间_min": float(row["预估时间_min"]),
                "经度": float(row["经度"]),
                "纬度": float(row["纬度"]),
                "详细地址": row["详细地址"],
            }
        )

        remaining -= alloc
        if remaining <= 0:
            break

    # 生成调度结果对象。
    result_obj = {
        "城市": city,
        "区县": district,
        "灾害点": {
            "经度": disaster_lon,
            "纬度": disaster_lat,
            "地址": disaster_address or "(经纬度输入)",
        },
        "需求": {"资源类型": resource_type, "需求数量": quantity},
        "调度方案": dispatch_plan,
        "是否满足需求": remaining <= 0,
        "未满足数量": max(0, remaining),
        "候选最近3点": nearest_three.to_dict(orient="records"),
    }

    # 保存JSON结果。
    reports_dir = output_dir / "reports"
    maps_dir = output_dir / "maps"
    reports_dir.mkdir(parents=True, exist_ok=True)
    maps_dir.mkdir(parents=True, exist_ok=True)

    json_path = reports_dir / f"{city}_{district}_调度方案.json"
    with json_path.open("w", encoding="utf-8") as f:
        json.dump(result_obj, f, ensure_ascii=False, indent=2)

    # 生成路线地图。
    fmap = build_base_map(center_lat=disaster_lat, center_lon=disaster_lon, zoom_start=12)

    # 灾害点（红色）
    folium.Marker(
        location=[disaster_lat, disaster_lon],
        popup="灾害发生点",
        icon=folium.Icon(color="red", icon="warning-sign"),
    ).add_to(fmap)

    # 资源点 + 路线（蓝色）
    route_overlays: List[Optional[dict]] = []
    if use_route and amap_key:
        for item in dispatch_plan:
            route_overlays.append(
                fetch_amap_driving_route(
                    origin_lon=float(item["经度"]),
                    origin_lat=float(item["纬度"]),
                    dest_lon=disaster_lon,
                    dest_lat=disaster_lat,
                    amap_key=amap_key,
                )
            )
    else:
        route_overlays = [None] * len(dispatch_plan)

    for item, route_info in zip(dispatch_plan, route_overlays):
        route_distance = route_info.get("distance_km") if route_info else None
        route_duration = route_info.get("duration_min") if route_info else None

        if route_distance is not None and route_duration is not None:
            distance_text = f"行驶距离：{route_distance} km<br>"
            duration_text = f"行驶时间：{route_duration} 分钟<br>"
            distance_text += f"直线距离：{item['最短距离_km']} km<br>"
        else:
            distance_text = f"距离：{item['最短距离_km']} km<br>"
            duration_text = f"预估时间：{item['预估时间_min']} 分钟<br>"

        folium.Marker(
            location=[item["纬度"], item["经度"]],
            popup=(
                f"调度点：{item['资源名称']}<br>"
                f"分配数量：{item['分配数量']}<br>"
                f"{distance_text}"
                f"{duration_text}"
            ),
            icon=folium.Icon(color="blue", icon="plus-sign"),
        ).add_to(fmap)

        if route_info and route_info.get("polyline"):
            route_locations = route_info["polyline"]
        else:
            route_locations = [[disaster_lat, disaster_lon], [item["纬度"], item["经度"]]]

        folium.PolyLine(
            locations=route_locations,
            color="blue",
            weight=3,
            opacity=0.8,
            tooltip=f"{item['资源名称']} -> 灾害点",
        ).add_to(fmap)

    map_path = maps_dir / f"{city}_{district}_调度路线图.html"
    fmap.save(str(map_path))

    return {"dispatch_json": json_path, "dispatch_map": map_path}


def build_arg_parser() -> argparse.ArgumentParser:
    """命令行参数定义。"""
    parser = argparse.ArgumentParser(description="简单应急资源调度模型（Dijkstra）")
    parser.add_argument("--city", required=True, help="城市名称，例如：深圳市")
    parser.add_argument("--district", required=True, help="区县名称，例如：南山区")
    parser.add_argument("--resource-type", required=True, help="资源类型，例如：医院")
    parser.add_argument("--quantity", type=int, required=True, help="需求数量，例如：2")

    # 两种输入方式：
    # 方式1：直接经纬度
    parser.add_argument("--disaster-lat", type=float, default=None, help="灾害点纬度")
    parser.add_argument("--disaster-lon", type=float, default=None, help="灾害点经度")

    # 方式2：地址 + amap_key
    parser.add_argument("--disaster-address", default="", help="灾害点地址（可选）")
    parser.add_argument("--amap-key", default="", help="地址解析/路径规划需要高德Key")

    parser.add_argument("--no-route", action="store_true", help="禁用路径规划，使用直线连接")

    parser.add_argument("--output-dir", default="output", help="输出目录，默认 output")
    return parser


def main() -> None:
    """脚本入口。"""
    args = build_arg_parser().parse_args()

    result = schedule_resources(
        city=args.city,
        district=args.district,
        resource_type=args.resource_type,
        quantity=args.quantity,
        output_dir=Path(args.output_dir),
        disaster_lon=args.disaster_lon,
        disaster_lat=args.disaster_lat,
        disaster_address=args.disaster_address or None,
        amap_key=args.amap_key,
        use_route=not args.no_route,
    )

    print("调度完成，输出文件：")
    for k, v in result.items():
        print(f"- {k}: {v}")


if __name__ == "__main__":
    main()
