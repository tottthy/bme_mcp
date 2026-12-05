"""
adsb.lol MCP server - live aircraft positions (ADS-B), simple version.

Data source: https://api.adsb.lol (open data, no API key). Docs: https://api.adsb.lol/docs
Every tool call sends a new request to adsb.lol.

Start:  python adsb_server.py
Endpoint: http://127.0.0.1:8002/mcp
"""

import math
from typing import Annotated

import httpx
from fastmcp import FastMCP
from pydantic import Field

HOST = "127.0.0.1"
PORT = 8002

BASE_URL = "https://api.adsb.lol/v2"
HEADERS = {"User-Agent": "BME-MCP-Lab/1.0 (educational use)"}

# Fields returned to the LLM: our name -> field name in the adsb.lol answer
FIELDS = {
    "icao_hex": "hex",
    "callsign": "flight",
    "registration": "r",
    "type": "t",
    "description": "desc",
    "altitude_ft": "alt_baro",  # number, or "ground"
    "ground_speed_kt": "gs",
    "track_deg": "track",
    "vertical_rate_fpm": "baro_rate",
    "latitude": "lat",
    "longitude": "lon",
    "squawk": "squawk",
    "seen_s_ago": "seen",
}

mcp = FastMCP("ADSB")


@mcp.tool
def get_aircraft_nearby(
    latitude: Annotated[float, Field(ge=-90, le=90, description="Latitude of the search center")],
    longitude: Annotated[float, Field(ge=-180, le=180, description="Longitude of the search center")],
    radius_nm: Annotated[int, Field(ge=1, le=250, description="Search radius in nautical miles (1 NM = 1.852 km, max 250)")] = 25,
    limit: Annotated[int, Field(ge=1, le=100)] = 20,
) -> dict:
    """List aircraft currently flying (or on the ground) around a geographic position,
    sorted by distance with the closest aircraft first. Each entry includes the distance in NM."""
    try:
        response = httpx.get(f"{BASE_URL}/point/{latitude}/{longitude}/{radius_nm}", headers=HEADERS, timeout=20)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return {"error": f"adsb.lol request failed: {exc}"}

    nearby = []
    for ac in response.json().get("ac") or []:
        if ac.get("lat") is None or ac.get("lon") is None:
            continue
        # Great-circle distance (haversine formula), Earth radius 3440.065 NM
        p1, p2 = math.radians(latitude), math.radians(ac["lat"])
        dp, dl = math.radians(ac["lat"] - latitude), math.radians(ac["lon"] - longitude)
        h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        distance = 2 * 3440.065 * math.asin(math.sqrt(h))

        info = {key: ac.get(field) for key, field in FIELDS.items() if ac.get(field) not in (None, "")}
        info["distance_nm"] = round(distance, 1)
        nearby.append(info)

    nearby.sort(key=lambda info: info["distance_nm"])
    return {
        "position": {"latitude": latitude, "longitude": longitude, "radius_nm": radius_nm},
        "total": len(nearby),
        "aircraft": nearby[:limit],
    }


@mcp.tool
def get_aircraft_by_callsign(
    callsign: Annotated[str, Field(description="Flight callsign as broadcast by the aircraft, e.g. 'WZZ1234' or 'MAH703'")],
) -> dict:
    """Find an aircraft by its flight callsign and return its current live position.
    Empty if the flight is not airborne."""
    callsign = callsign.strip().upper()
    try:
        response = httpx.get(f"{BASE_URL}/callsign/{callsign}", headers=HEADERS, timeout=20)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return {"error": f"adsb.lol request failed: {exc}"}

    aircraft = response.json().get("ac") or []
    return {
        "callsign": callsign,
        "total": len(aircraft),
        "aircraft": [{key: ac.get(field) for key, field in FIELDS.items() if ac.get(field) not in (None, "")}
                     for ac in aircraft[:10]],
    }


@mcp.tool
def get_aircraft_by_registration(
    registration: Annotated[str, Field(description="Aircraft registration (tail number), e.g. 'HA-LXA' or 'D-AIBL'")],
) -> dict:
    """Find an aircraft by its registration (tail number) and return its current live position.
    Empty if it is not tracked."""
    registration = registration.strip().upper()
    try:
        response = httpx.get(f"{BASE_URL}/reg/{registration}", headers=HEADERS, timeout=20)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return {"error": f"adsb.lol request failed: {exc}"}

    aircraft = response.json().get("ac") or []
    return {
        "registration": registration,
        "total": len(aircraft),
        "aircraft": [{key: ac.get(field) for key, field in FIELDS.items() if ac.get(field) not in (None, "")}
                     for ac in aircraft[:10]],
    }


@mcp.tool
def get_aircraft_by_hex(
    icao_hex: Annotated[str, Field(description="24-bit ICAO transponder address (6 hex characters), e.g. '471f8d'")],
) -> dict:
    """Find an aircraft by its unique ICAO 24-bit transponder address.
    Use it when the hex code is already known."""
    icao_hex = icao_hex.strip().lower()
    try:
        response = httpx.get(f"{BASE_URL}/hex/{icao_hex}", headers=HEADERS, timeout=20)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return {"error": f"adsb.lol request failed: {exc}"}

    aircraft = response.json().get("ac") or []
    return {
        "icao_hex": icao_hex,
        "total": len(aircraft),
        "aircraft": [{key: ac.get(field) for key, field in FIELDS.items() if ac.get(field) not in (None, "")}
                     for ac in aircraft[:10]],
    }


@mcp.tool
def get_aircraft_by_type(
    aircraft_type: Annotated[str, Field(description="ICAO aircraft type designator, e.g. 'A320', 'B738', 'A21N', 'B77W'")],
    limit: Annotated[int, Field(ge=1, le=100, description="Maximum number of aircraft to return")] = 20,
) -> dict:
    """List aircraft of a given type that are currently tracked worldwide,
    with position, altitude and speed."""
    aircraft_type = aircraft_type.strip().upper()
    try:
        response = httpx.get(f"{BASE_URL}/type/{aircraft_type}", headers=HEADERS, timeout=20)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        return {"error": f"adsb.lol request failed: {exc}"}

    aircraft = response.json().get("ac") or []
    return {
        "aircraft_type": aircraft_type,
        "total": len(aircraft),
        "aircraft": [{key: ac.get(field) for key, field in FIELDS.items() if ac.get(field) not in (None, "")}
                     for ac in aircraft[:limit]],
    }


if __name__ == "__main__":
    mcp.run(transport="http", host=HOST, port=PORT)
