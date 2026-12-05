"""
OurAirports MCP server - simple version.

Data source: OurAirports open data (public domain) - https://ourairports.com/data/
On the first start the two CSV files are downloaded into the ./data folder,
later starts read them from disk.

Start:  python airports_server.py
Endpoint: http://127.0.0.1:8001/mcp
"""

import csv
import math
from pathlib import Path
from typing import Annotated, Literal

import httpx
from fastmcp import FastMCP
from pydantic import Field

HOST = "127.0.0.1"
PORT = 8001

DATA_DIR = Path(__file__).parent / "data"
DATA_URL = "https://davidmegginson.github.io/ourairports-data/"

AirportType = Literal[
    "large_airport",
    "medium_airport",
    "small_airport",
    "heliport",
    "seaplane_base",
    "balloonport",
    "closed_airport",
]

# Bigger airports come first in the search results
TYPE_ORDER = ["large_airport", "medium_airport", "small_airport", "seaplane_base",
              "heliport", "balloonport", "closed_airport"]

mcp = FastMCP("OurAirports")


# ---------------------------------------------------------------------------
# Load the data once, when the server starts
# ---------------------------------------------------------------------------

# Download the CSV files if they are not in ./data yet
DATA_DIR.mkdir(exist_ok=True)
for file_name in ("airports.csv", "runways.csv"):
    if not (DATA_DIR / file_name).exists():
        print(f"Downloading {file_name} ...")
        response = httpx.get(DATA_URL + file_name, timeout=120, follow_redirects=True)
        response.raise_for_status()
        (DATA_DIR / file_name).write_bytes(response.content)

with open(DATA_DIR / "airports.csv", encoding="utf-8", newline="") as f:
    AIRPORTS = list(csv.DictReader(f))
with open(DATA_DIR / "runways.csv", encoding="utf-8", newline="") as f:
    RUNWAY_ROWS = list(csv.DictReader(f))

# Prepare every airport: coordinates as numbers, all its codes, and a short
# summary (without empty values) that the tools return to the LLM
for a in AIRPORTS:
    a["lat"] = float(a["latitude_deg"])
    a["lon"] = float(a["longitude_deg"])
    a["codes"] = {c.upper() for c in (a["ident"], a.get("icao_code"), a["iata_code"], a["gps_code"]) if c}
    a["summary"] = {key: value for key, value in {
        "ident": a["ident"],
        "icao_code": a.get("icao_code") or a["gps_code"],
        "iata_code": a["iata_code"],
        "name": a["name"],
        "type": a["type"],
        "municipality": a["municipality"],
        "country": a["iso_country"],
        "latitude": a["lat"],
        "longitude": a["lon"],
        "elevation_ft": a["elevation_ft"],
    }.items() if value not in (None, "")}

# Runways grouped by airport ident: {"LHBP": [{...}, {...}], ...}
RUNWAYS = {}
for r in RUNWAY_ROWS:
    RUNWAYS.setdefault(r["airport_ident"], []).append({key: value for key, value in {
        "designator": f"{r['le_ident']}/{r['he_ident']}".strip("/"),
        "length_ft": r["length_ft"],
        "width_ft": r["width_ft"],
        "surface": r["surface"],
        "lighted": r["lighted"] == "1",
        "closed": r["closed"] == "1",
        "heading_deg": r["le_heading_degT"],
    }.items() if value not in (None, "")})

print(f"Loaded {len(AIRPORTS)} airports and {len(RUNWAY_ROWS)} runways.")


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool
def search_airports(
    query: Annotated[str, Field(description="Text to search for: airport name, city name, keyword or ICAO/IATA code, e.g. 'Budapest', 'Ferihegy', 'LHBP', 'BUD'")],
    country: Annotated[str | None, Field(description="Optional ISO 3166-1 alpha-2 country code to restrict the search, e.g. 'HU' for Hungary")] = None,
    airport_type: Annotated[AirportType | None, Field(description="Optional airport type filter, e.g. 'large_airport' for major airports only")] = None,
    limit: Annotated[int, Field(ge=1, le=50, description="Maximum number of airports to return")] = 10,
) -> dict:
    """Search airports worldwide by name, city, keyword or ICAO/IATA code.
    Exact code matches come first, then larger airports. Closed airports are excluded unless requested.
    Use this tool to find the ICAO code and the coordinates of an airport."""
    text = query.strip().lower()
    if not text:
        return {"error": "Query must not be empty."}

    matches = []  # (sort key, airport)
    for a in AIRPORTS:
        # Without a type filter every airport is shown except the closed ones
        if airport_type and a["type"] != airport_type:
            continue
        if not airport_type and a["type"] == "closed_airport":
            continue
        if country and a["iso_country"].upper() != country.upper():
            continue

        exact_code = text.upper() in a["codes"]
        in_name = text in f"{a['name']} {a['municipality']} {a['keywords']}".lower()
        if exact_code or in_name:
            size_rank = TYPE_ORDER.index(a["type"]) if a["type"] in TYPE_ORDER else len(TYPE_ORDER)
            matches.append(((0 if exact_code else 1, size_rank), a))

    matches.sort(key=lambda item: item[0])
    return {
        "query": query,
        "total_matches": len(matches),
        "airports": [a["summary"] for _, a in matches[:limit]],
    }


@mcp.tool
def get_airport(
    code: Annotated[str, Field(description="ICAO code (4 letters), IATA code (3 letters) or OurAirports ident code, e.g. 'LHBP' or 'BUD'")],
) -> dict:
    """Return detailed information about one airport identified by its code:
    name, type, location, elevation, scheduled service, Wikipedia link and runways."""
    code = code.strip().upper()
    airport = next((a for a in AIRPORTS if code in a["codes"]), None)
    if airport is None:
        return {"error": f"No airport found with code '{code}'. Use search_airports to find the code."}

    result = dict(airport["summary"])
    result["scheduled_service"] = airport["scheduled_service"] == "yes"
    if airport["wikipedia_link"]:
        result["wikipedia"] = airport["wikipedia_link"]
    result["runways"] = RUNWAYS.get(airport["ident"], [])
    return result


@mcp.tool
def find_nearest_airports(
    latitude: Annotated[float, Field(ge=-90, le=90, description="Latitude of the position")],
    longitude: Annotated[float, Field(ge=-180, le=180, description="Longitude of the position")],
    airport_type: Annotated[AirportType | None, Field(description="Optional airport type filter")] = None,
    max_distance_km: Annotated[float, Field(gt=0, le=2000, description="Maximum search distance in kilometers")] = 200,
    limit: Annotated[int, Field(ge=1, le=50)] = 5,
) -> dict:
    """Find the airports closest to a geographic position, sorted by distance (km).
    Closed airports are excluded unless requested."""
    found = []  # (distance, airport)
    for a in AIRPORTS:
        if airport_type and a["type"] != airport_type:
            continue
        if not airport_type and a["type"] == "closed_airport":
            continue

        # Great-circle distance (haversine formula), Earth radius 6371 km
        p1, p2 = math.radians(latitude), math.radians(a["lat"])
        dp, dl = math.radians(a["lat"] - latitude), math.radians(a["lon"] - longitude)
        h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        distance = 2 * 6371.0 * math.asin(math.sqrt(h))

        if distance <= max_distance_km:
            found.append((distance, a))

    found.sort(key=lambda item: item[0])
    return {
        "position": {"latitude": latitude, "longitude": longitude},
        "airports": [{**a["summary"], "distance_km": round(d, 1)} for d, a in found[:limit]],
    }


@mcp.tool
def get_runways(
    code: Annotated[str, Field(description="ICAO, IATA or OurAirports ident code, e.g. 'LHBP'")],
) -> dict:
    """Return the runways of an airport: designator, length and width in feet,
    surface type, lighting, heading and whether the runway is closed."""
    code = code.strip().upper()
    airport = next((a for a in AIRPORTS if code in a["codes"]), None)
    if airport is None:
        return {"error": f"No airport found with code '{code}'."}
    return {"airport": airport["ident"], "name": airport["name"], "runways": RUNWAYS.get(airport["ident"], [])}


if __name__ == "__main__":
    mcp.run(transport="http", host=HOST, port=PORT)
