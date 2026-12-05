"""
AviationWeather.gov MCP server - METAR observations and TAF forecasts, simple version.

Data source: NOAA Aviation Weather Center Data API (no API key)
Docs: https://aviationweather.gov/data/api/
Rate limit: 100 requests/minute per IP. Every tool call sends a new request.

FOR EDUCATIONAL USE ONLY - not for real flight planning.

Start:  python aviationweather_server.py
Endpoint: http://127.0.0.1:8003/mcp
"""

import re
from typing import Annotated

import httpx
from fastmcp import FastMCP
from pydantic import Field

HOST = "127.0.0.1"
PORT = 8003

BASE_URL = "https://aviationweather.gov/api/data/"
HEADERS = {"User-Agent": "BME-MCP-Lab/1.0 (educational use)"}
MAX_STATIONS = 10

mcp = FastMCP("AviationWeather")


@mcp.tool
def get_metar(
    airports: Annotated[str, Field(description="One or more 4-letter ICAO airport codes separated by comma or space, e.g. 'LHBP' or 'LHBP,LOWW' (max 10). Use the airport tools to find the ICAO code of a city or airport name.")],
    hours: Annotated[int, Field(ge=1, le=24, description="How many hours back to return observations; 1 returns only the latest report")] = 1,
) -> dict:
    """Return current and recent METAR weather observations measured at airports:
    wind direction and speed, gusts, visibility, clouds, temperature, dewpoint, pressure
    and the flight category (VFR, MVFR, IFR, LIFR). The raw METAR text is included as well.

    Educational use only - not for real flight planning.
    """
    # 'LHBP, LOWW' -> ['LHBP', 'LOWW'], then check the codes
    ids = [code.upper() for code in re.split(r"[,\s]+", airports.strip()) if code]
    invalid = [code for code in ids if not re.fullmatch(r"[A-Z0-9]{4}", code)]
    if not ids or invalid or len(ids) > MAX_STATIONS:
        return {"error": f"Give 1-{MAX_STATIONS} valid 4-letter ICAO codes, e.g. LHBP. Invalid: {', '.join(invalid) or '-'}"}

    try:
        response = httpx.get(BASE_URL + "metar", params={"ids": ",".join(ids), "hours": hours, "format": "json"},
                             headers=HEADERS, timeout=20)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return {"error": str(exc)}
    if response.status_code == 204:  # valid request, but no data
        return {"airports": ids, "observations": [], "note": "No METAR available for these airports."}

    observations = []
    for m in response.json():
        clouds = [f"{c['cover']} {c['base']} ft" if c.get("base") is not None else c.get("cover")
                  for c in (m.get("clouds") or [])]
        observations.append({key: value for key, value in {
            "station": m.get("icaoId"),
            "name": m.get("name"),
            "observed": m.get("reportTime"),
            "flight_category": m.get("fltCat"),  # VFR / MVFR / IFR / LIFR
            "temperature_c": m.get("temp"),
            "dewpoint_c": m.get("dewp"),
            "wind_dir_deg": m.get("wdir"),
            "wind_speed_kt": m.get("wspd"),
            "wind_gust_kt": m.get("wgst"),
            "visibility": m.get("visib"),
            "pressure_hpa": m.get("altim"),
            "weather": m.get("wxString"),
            "clouds": clouds,
            "raw": m.get("rawOb"),
        }.items() if value not in (None, "", [])})
    return {"airports": ids, "observations": observations}


@mcp.tool
def get_taf(
    airports: Annotated[str, Field(description="One or more 4-letter ICAO airport codes separated by comma or space, e.g. 'LHBP' or 'LHBP,LOWW'")],
) -> dict:
    """Return the current TAF (terminal aerodrome forecast) for airports, usually valid for 24-30 hours.
    The forecast is split into periods with wind, visibility, weather and clouds.
    Small airports often have no TAF. For the current measured weather use get_metar instead.

    Educational use only - not for real flight planning.
    """
    # 'LHBP, LOWW' -> ['LHBP', 'LOWW'], then check the codes
    ids = [code.upper() for code in re.split(r"[,\s]+", airports.strip()) if code]
    invalid = [code for code in ids if not re.fullmatch(r"[A-Z0-9]{4}", code)]
    if not ids or invalid or len(ids) > MAX_STATIONS:
        return {"error": f"Give 1-{MAX_STATIONS} valid 4-letter ICAO codes, e.g. LHBP. Invalid: {', '.join(invalid) or '-'}"}

    try:
        response = httpx.get(BASE_URL + "taf", params={"ids": ",".join(ids), "format": "json"},
                             headers=HEADERS, timeout=20)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return {"error": str(exc)}
    if response.status_code == 204:  # valid request, but no data
        return {"airports": ids, "forecasts": [], "note": "No TAF available. Small airports often have no TAF."}

    forecasts = []
    for t in response.json():
        periods = []
        for p in t.get("fcsts") or []:
            clouds = [f"{c['cover']} {c['base']} ft" if c.get("base") is not None else c.get("cover")
                      for c in (p.get("clouds") or [])]
            periods.append({key: value for key, value in {
                "from": p.get("timeFrom"),
                "to": p.get("timeTo"),
                "change": p.get("fcstChange"),
                "probability": p.get("probability"),
                "wind_dir_deg": p.get("wdir"),
                "wind_speed_kt": p.get("wspd"),
                "wind_gust_kt": p.get("wgst"),
                "visibility": p.get("visib"),
                "weather": p.get("wxString"),
                "clouds": clouds,
            }.items() if value not in (None, "", [])})
        forecasts.append({key: value for key, value in {
            "station": t.get("icaoId"),
            "name": t.get("name"),
            "issued": t.get("issueTime"),
            "valid_from": t.get("validTimeFrom"),
            "valid_to": t.get("validTimeTo"),
            "periods": periods,
            "raw": t.get("rawTAF"),
        }.items() if value not in (None, "", [])})
    return {"airports": ids, "forecasts": forecasts}


@mcp.tool
def get_station_info(
    airports: Annotated[str, Field(description="One or more 4-letter ICAO codes separated by comma or space, e.g. 'LHBP'")],
) -> dict:
    """Return information about weather reporting stations: name, country, position, elevation
    and the available products (e.g. METAR, TAF). Use it to check whether a station reports METAR or TAF."""
    # 'LHBP, LOWW' -> ['LHBP', 'LOWW'], then check the codes
    ids = [code.upper() for code in re.split(r"[,\s]+", airports.strip()) if code]
    invalid = [code for code in ids if not re.fullmatch(r"[A-Z0-9]{4}", code)]
    if not ids or invalid or len(ids) > MAX_STATIONS:
        return {"error": f"Give 1-{MAX_STATIONS} valid 4-letter ICAO codes, e.g. LHBP. Invalid: {', '.join(invalid) or '-'}"}

    try:
        response = httpx.get(BASE_URL + "stationinfo", params={"ids": ",".join(ids), "format": "json"},
                             headers=HEADERS, timeout=20)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return {"error": str(exc)}
    if response.status_code == 204:  # valid request, but no data
        return {"airports": ids, "stations": []}

    stations = []
    for s in response.json():
        stations.append({key: value for key, value in {
            "station": s.get("icaoId"),
            "name": s.get("site"),
            "country": s.get("country"),
            "latitude": s.get("lat"),
            "longitude": s.get("lon"),
            "elevation_m": s.get("elev"),
            "products": s.get("siteType"),
        }.items() if value not in (None, "", [])})
    return {"airports": ids, "stations": stations}


if __name__ == "__main__":
    mcp.run(transport="http", host=HOST, port=PORT)
