"""
地图底图工具模块
================

目的：
- 统一管理 folium 地图底图配置。
- 避免使用默认 OpenStreetMap（可能触发 Referer 403 限制）。
- 使用与高德 POI（GCJ-02）更匹配的高德在线瓦片。
"""

from __future__ import annotations

import folium


def build_base_map(center_lat: float, center_lon: float, zoom_start: int = 12) -> folium.Map:
    """
    创建项目统一底图。

    关键点：
    1) tiles=None，避免 folium 自动加载 OpenStreetMap 默认瓦片。
    2) 添加高德矢量与高德影像两个图层，用户可在图层控制中切换。
    """
    fmap = folium.Map(
        location=[center_lat, center_lon],
        zoom_start=zoom_start,
        tiles=None,
        control_scale=True,
    )

    # 高德矢量底图（推荐默认显示，和 GCJ-02 数据坐标体系匹配更好）。
    folium.TileLayer(
        tiles=(
            "https://webrd0{s}.is.autonavi.com/appmaptile?"
            "lang=zh_cn&size=1&scale=1&style=7&x={x}&y={y}&z={z}"
        ),
        attr="高德地图",
        name="高德-矢量底图",
        subdomains="1234",
        overlay=False,
        control=True,
    ).add_to(fmap)

    # 高德影像底图（可选切换）。
    folium.TileLayer(
        tiles=(
            "https://webst0{s}.is.autonavi.com/appmaptile?"
            "style=6&x={x}&y={y}&z={z}"
        ),
        attr="高德地图",
        name="高德-影像底图",
        subdomains="1234",
        overlay=False,
        control=True,
        show=False,
    ).add_to(fmap)

    return fmap
