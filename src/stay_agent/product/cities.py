from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class City:
    name: str
    english: str
    center: tuple[float, float]  # (lat, lon), WGS84
    amap_city: str
    default_origin: str
    default_origin_point: tuple[float, float]


CITIES: dict[str, City] = {
    "上海": City(
        name="上海",
        english="Shanghai",
        center=(31.2304, 121.4737),
        amap_city="上海",
        default_origin="上海虹桥站",
        default_origin_point=(31.1940, 121.3200),
    ),
    "广州": City(
        name="广州",
        english="Guangzhou",
        center=(23.1291, 113.2644),
        amap_city="广州",
        default_origin="广州南站",
        default_origin_point=(22.9890, 113.2690),
    ),
    "深圳": City(
        name="深圳",
        english="Shenzhen",
        center=(22.5431, 114.0579),
        amap_city="深圳",
        default_origin="深圳北站",
        default_origin_point=(22.6100, 114.0290),
    ),
}


def get_city(name: str) -> City:
    try:
        return CITIES[name]
    except KeyError as exc:
        supported = "、".join(CITIES)
        raise ValueError(f"unsupported city: {name!r}; supported: {supported}") from exc
