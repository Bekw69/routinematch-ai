"""Care tips for today's weather. Data: Open-Meteo, free and without a key. Only city coordinates are sent."""

from __future__ import annotations

import time
from typing import Any, Optional

import httpx

# Kazakhstan: cities of republican significance and regional centres
CITIES: dict[str, tuple[str, float, float]] = {
    "almaty": ("Алматы", 43.24, 76.89), "astana": ("Астана", 51.17, 71.43), "shymkent": ("Шымкент", 42.32, 69.59),
    "aktau": ("Актау", 43.65, 51.17), "aktobe": ("Актобе", 50.28, 57.21), "atyrau": ("Атырау", 47.11, 51.92),
    "zhezkazgan": ("Жезказган", 47.80, 67.71), "karaganda": ("Караганда", 49.80, 73.10), "kokshetau": ("Кокшетау", 53.28, 69.39),
    "konaev": ("Конаев", 43.87, 77.06), "kostanay": ("Костанай", 53.21, 63.62), "kyzylorda": ("Кызылорда", 44.85, 65.51),
    "pavlodar": ("Павлодар", 52.29, 76.97), "petropavl": ("Петропавловск", 54.87, 69.16), "semey": ("Семей", 50.41, 80.23),
    "taldykorgan": ("Талдыкорган", 45.02, 78.37), "taraz": ("Тараз", 42.90, 71.37), "turkistan": ("Туркестан", 43.30, 68.24),
    "oral": ("Уральск", 51.23, 51.37), "oskemen": ("Усть-Каменогорск", 49.95, 82.61),
}
URL = "https://api.open-meteo.com/v1/forecast"
CACHE_SECONDS = 1800
_cache: dict[str, tuple[float, dict[str, float]]] = {}


def load(city: str) -> Optional[dict[str, float]]:
    """Current values, or None when there is no connection. The page works without them."""
    saved = _cache.get(city)
    if saved and time.monotonic() - saved[0] < CACHE_SECONDS:
        return saved[1]
    _, latitude, longitude = CITIES[city]
    try:
        with httpx.Client(timeout=4.0) as client:
            response = client.get(URL, params={
                "latitude": latitude, "longitude": longitude, "timezone": "auto", "forecast_days": 1,
                "current": "temperature_2m,relative_humidity_2m,wind_speed_10m", "daily": "uv_index_max",
            })
            response.raise_for_status()
            data = response.json()
        values = {
            "temperature": float(data["current"]["temperature_2m"]),
            "humidity": float(data["current"]["relative_humidity_2m"]),
            "wind": float(data["current"]["wind_speed_10m"]),
            "uv": float(data["daily"]["uv_index_max"][0] or 0),
        }
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
        return None
    _cache[city] = (time.monotonic(), values)
    return values


def tips(values: dict[str, float], owned: set[str]) -> list[str]:
    """At most two tips, the most useful first. UV 3 is where the WHO advises sun protection."""
    result = []
    if values["uv"] >= 3:
        spf = "нанесите SPF утром" if "sunscreen" in owned else "нужен SPF, на полке его нет"
        again = " и обновляйте каждые 2 часа на улице" if values["uv"] >= 6 and "sunscreen" in owned else ""
        result.append(f"Солнце активное, {spf}{again}.")
    if values["temperature"] <= 0:
        have = [name for slot, name in (("moisturizer", "крем для лица"), ("lip_balm", "бальзам для губ"), ("hand_cream", "крем для рук")) if slot in owned]
        result.append("Мороз сушит кожу" + (f": не пропускайте {' и '.join(have[:2])}." if have else ", пригодятся плотный крем и бальзам для губ."))
    elif values["humidity"] <= 30:
        result.append("Воздух сухой, увлажняющий слой сегодня важнее обычного.")
    if values["temperature"] >= 28:
        result.append("Жарко, лучше лёгкие текстуры: гель или флюид вместо плотного крема.")
    if values["wind"] >= 30 and len(result) < 2:
        result.append("Сильный ветер, защитите губы и руки.")
    return result[:2]
