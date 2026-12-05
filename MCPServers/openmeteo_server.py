"""
Open-Meteo MCP server - weather forecast for any location, simple version.

Data source: https://open-meteo.com (no API key, non-commercial use,
< 10,000 calls/day, < 600 calls/minute). Weather data by Open-Meteo.com, CC BY 4.0.
Every tool call sends a new request.

Start:  python openmeteo_server.py
Endpoint: http://127.0.0.1:8004/mcp
"""

from typing import Annotated, Literal

import httpx
from fastmcp import FastMCP
from pydantic import Field

HOST = "127.0.0.1"
PORT = 8004

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
HEADERS = {"User-Agent": "BME-MCP-Lab/1.0 (educational use)"}
ATTRIBUTION = "Weather data by Open-Meteo.com (CC BY 4.0)"

WindUnit = Literal["kmh", "kn", "ms"]

# WMO weather codes used by Open-Meteo
WEATHER_CODES = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Depositing rime fog",
    51: "Light drizzle", 53: "Moderate drizzle", 55: "Dense drizzle",
    56: "Light freezing drizzle", 57: "Dense freezing drizzle",
    61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
    66: "Light freezing rain", 67: "Heavy freezing rain",
    71: "Slight snow", 73: "Moderate snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Slight rain showers", 81: "Moderate rain showers", 82: "Violent rain showers",
    85: "Slight snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm with slight hail", 99: "Thunderstorm with heavy hail",
}

CURRENT_VARS = "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,cloud_cover,pressure_msl,wind_speed_10m,wind_direction_10m,wind_gusts_10m"
HOURLY_VARS = "temperature_2m,precipitation_probability,precipitation,weather_code,cloud_cover,visibility,wind_speed_10m,wind_direction_10m,wind_gusts_10m"
DAILY_VARS = "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max,wind_speed_10m_max,wind_gusts_10m_max,sunrise,sunset"
# Pressure levels 850 / 700 / 500 hPa = approx. 1,500 m / 3,000 m / 5,500 m
UPPER_WIND_VARS = "wind_speed_850hPa,wind_direction_850hPa,temperature_850hPa,wind_speed_700hPa,wind_direction_700hPa,temperature_700hPa,wind_speed_500hPa,wind_direction_500hPa,temperature_500hPa"

mcp = FastMCP("OpenMeteo")


@mcp.tool
def geocode(
    name: Annotated[str, Field(description="Name of a city, town or place to look up, e.g. 'Budapest' or 'Debrecen'")],
    count: Annotated[int, Field(ge=1, le=10, description="Maximum number of matching places to return")] = 5,
    language: Annotated[str, Field(description="Language of the returned place names, e.g. 'en' or 'hu'")] = "en",
) -> dict:
    """Convert a place name into geographic coordinates (latitude and longitude),
    with region, country, elevation and timezone. Call this first, because the forecast tools need coordinates."""
    try:
        response = httpx.get(GEOCODING_URL, params={"name": name, "count": count, "language": language, "format": "json"},
                             headers=HEADERS, timeout=20)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return {"error": f"Open-Meteo request failed: {exc}"}

    places = []
    for p in response.json().get("results") or []:
        places.append({key: value for key, value in {
            "name": p.get("name"),
            "region": p.get("admin1"),
            "country": p.get("country"),
            "latitude": p.get("latitude"),
            "longitude": p.get("longitude"),
            "elevation_m": p.get("elevation"),
            "timezone": p.get("timezone"),
        }.items() if value is not None})

    if not places:
        return {"query": name, "places": [], "note": "No place found. Try another spelling."}
    return {"query": name, "places": places}


@mcp.tool
def get_current_weather(
    latitude: Annotated[float, Field(ge=-90, le=90, description="Latitude")],
    longitude: Annotated[float, Field(ge=-180, le=180, description="Longitude")],
    wind_speed_unit: Annotated[WindUnit, Field(description="Wind speed unit")] = "kmh",
) -> dict:
    """Return the current weather at a position: temperature, humidity, wind, clouds and precipitation.
    For later hours use get_hourly_forecast."""
    params = {"latitude": latitude, "longitude": longitude, "current": CURRENT_VARS,
              "wind_speed_unit": wind_speed_unit, "timezone": "auto"}
    try:
        response = httpx.get(FORECAST_URL, params=params, headers=HEADERS, timeout=20)
        if response.status_code == 400:  # Open-Meteo explains bad parameters in "reason"
            return {"error": f"Open-Meteo request failed: {response.json().get('reason')}"}
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return {"error": f"Open-Meteo request failed: {exc}"}

    data = response.json()
    current = data.get("current", {})
    if current.get("weather_code") is not None:
        current["weather"] = WEATHER_CODES.get(int(current["weather_code"]), "Unknown")
    return {
        "location": {"latitude": data.get("latitude"), "longitude": data.get("longitude"),
                     "elevation_m": data.get("elevation"), "timezone": data.get("timezone")},
        "units": data.get("current_units"),
        "current": current,
        "attribution": ATTRIBUTION,
    }


@mcp.tool
def get_hourly_forecast(
    latitude: Annotated[float, Field(ge=-90, le=90, description="Latitude")],
    longitude: Annotated[float, Field(ge=-180, le=180, description="Longitude")],
    hours: Annotated[int, Field(ge=1, le=168, description="Number of hours to forecast from now (max 168 = 7 days)")] = 24,
    wind_speed_unit: Annotated[WindUnit, Field(description="Wind speed unit")] = "kmh",
) -> dict:
    """Return an hourly weather forecast starting from the current hour: temperature,
    precipitation probability, clouds, visibility and wind for each hour.
    The weather code is also translated to a short text."""
    params = {"latitude": latitude, "longitude": longitude, "hourly": HOURLY_VARS, "forecast_hours": hours,
              "wind_speed_unit": wind_speed_unit, "timezone": "auto"}
    try:
        response = httpx.get(FORECAST_URL, params=params, headers=HEADERS, timeout=20)
        if response.status_code == 400:  # Open-Meteo explains bad parameters in "reason"
            return {"error": f"Open-Meteo request failed: {response.json().get('reason')}"}
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return {"error": f"Open-Meteo request failed: {exc}"}

    data = response.json()
    # Open-Meteo returns columns: {"time": [t1, t2], "temperature_2m": [5, 6]}
    # -> convert them into rows: [{"time": t1, "temperature_2m": 5}, ...]
    columns = data.get("hourly", {})
    rows = [{key: values[i] for key, values in columns.items()} for i in range(len(columns.get("time", [])))]
    for row in rows:
        if row.get("weather_code") is not None:
            row["weather"] = WEATHER_CODES.get(int(row["weather_code"]), "Unknown")
    return {
        "location": {"latitude": data.get("latitude"), "longitude": data.get("longitude"),
                     "elevation_m": data.get("elevation"), "timezone": data.get("timezone")},
        "units": data.get("hourly_units"),
        "hourly": rows,
        "attribution": ATTRIBUTION,
    }


@mcp.tool
def get_daily_forecast(
    latitude: Annotated[float, Field(ge=-90, le=90, description="Latitude")],
    longitude: Annotated[float, Field(ge=-180, le=180, description="Longitude")],
    days: Annotated[int, Field(ge=1, le=16, description="Number of days to forecast (max 16)")] = 7,
    wind_speed_unit: Annotated[WindUnit, Field(description="Wind speed unit")] = "kmh",
) -> dict:
    """Return a daily forecast for up to 16 days: minimum and maximum temperature,
    precipitation, maximum wind and gusts, sunrise and sunset."""
    params = {"latitude": latitude, "longitude": longitude, "daily": DAILY_VARS, "forecast_days": days,
              "wind_speed_unit": wind_speed_unit, "timezone": "auto"}
    try:
        response = httpx.get(FORECAST_URL, params=params, headers=HEADERS, timeout=20)
        if response.status_code == 400:  # Open-Meteo explains bad parameters in "reason"
            return {"error": f"Open-Meteo request failed: {response.json().get('reason')}"}
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return {"error": f"Open-Meteo request failed: {exc}"}

    data = response.json()
    # Columns -> rows, see get_hourly_forecast
    columns = data.get("daily", {})
    rows = [{key: values[i] for key, values in columns.items()} for i in range(len(columns.get("time", [])))]
    for row in rows:
        if row.get("weather_code") is not None:
            row["weather"] = WEATHER_CODES.get(int(row["weather_code"]), "Unknown")
    return {
        "location": {"latitude": data.get("latitude"), "longitude": data.get("longitude"),
                     "elevation_m": data.get("elevation"), "timezone": data.get("timezone")},
        "units": data.get("daily_units"),
        "daily": rows,
        "attribution": ATTRIBUTION,
    }


@mcp.tool
def get_upper_winds(
    latitude: Annotated[float, Field(ge=-90, le=90, description="Latitude")],
    longitude: Annotated[float, Field(ge=-180, le=180, description="Longitude")],
    hours: Annotated[int, Field(ge=1, le=72, description="Number of hours to forecast from now (max 72)")] = 12,
    wind_speed_unit: Annotated[WindUnit, Field(description="Wind speed unit, knots by default")] = "kn",
) -> dict:
    """Return the forecast wind direction, wind speed and temperature aloft at the 850, 700 and 500 hPa
    pressure levels (approx. 1,500 m, 3,000 m and 5,500 m altitude) for each hour.
    Useful for flights."""
    params = {"latitude": latitude, "longitude": longitude, "hourly": UPPER_WIND_VARS, "forecast_hours": hours,
              "wind_speed_unit": wind_speed_unit, "timezone": "auto"}
    try:
        response = httpx.get(FORECAST_URL, params=params, headers=HEADERS, timeout=20)
        if response.status_code == 400:  # Open-Meteo explains bad parameters in "reason"
            return {"error": f"Open-Meteo request failed: {response.json().get('reason')}"}
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return {"error": f"Open-Meteo request failed: {exc}"}

    data = response.json()
    # Columns -> rows, see get_hourly_forecast
    columns = data.get("hourly", {})
    rows = [{key: values[i] for key, values in columns.items()} for i in range(len(columns.get("time", [])))]
    return {
        "location": {"latitude": data.get("latitude"), "longitude": data.get("longitude"),
                     "elevation_m": data.get("elevation"), "timezone": data.get("timezone")},
        "units": data.get("hourly_units"),
        "hourly": rows,
        "attribution": ATTRIBUTION,
    }


if __name__ == "__main__":
    mcp.run(transport="http", host=HOST, port=PORT)
