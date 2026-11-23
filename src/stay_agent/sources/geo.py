from __future__ import annotations

# District centres (WGS84). Good enough for district-level weather/traffic.
SHENZHEN_COORDS: dict[str, tuple[float, float]] = {
    "南山区": (22.5333, 113.9300),
    "福田区": (22.5410, 114.0550),
    "罗湖区": (22.5480, 114.1310),
    "宝安区": (22.5550, 113.8800),
    "龙岗区": (22.7200, 114.2500),
    "盐田区": (22.5570, 114.2370),
    "龙华区": (22.6960, 114.0450),
    "坪山区": (22.6900, 114.3500),
    "光明区": (22.7480, 113.9000),
    "大鹏新区": (22.5900, 114.4700),
}

CITY_CENTER = (22.5431, 114.0579)  # 深圳市民中心


def coords_for(district: str) -> tuple[float, float]:
    if district not in SHENZHEN_COORDS:
        supported = "、".join(SHENZHEN_COORDS)
        raise KeyError(f"unsupported district: {district}; supported: {supported}")
    return SHENZHEN_COORDS[district]


def amap_location(point: tuple[float, float]) -> str:
    """Amap expects 'longitude,latitude'."""
    lat, lon = point
    return f"{lon:.6f},{lat:.6f}"
