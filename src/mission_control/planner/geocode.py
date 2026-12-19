"""Find a place by its name with OpenStreetMap (Nominatim), or read coordinates typed by hand.

Only the text typed is sent, with a generic application name, as the Nominatim usage policy asks
(https://operations.osmfoundation.org/policies/nominatim/): one search per request, never automatic.
Without internet the search fails and coordinates still work.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

URL = "https://nominatim.openstreetmap.org/search"
AGENT = "SafeFlight-Planner/1.0"
COORDINATES = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")
MAX_RESULTS = 5


def coordinates(text: str):
    match = COORDINATES.match(text or "")
    if not match:
        return None
    lat, lon = float(match[1]), float(match[2])
    return (lat, lon) if -90 <= lat <= 90 and -180 <= lon <= 180 else None


def search(text: str, opener=urllib.request.urlopen, timeout: float = 8.0) -> list[dict]:
    """[{name, detail, lat, lon}]; typed coordinates come back as the only result."""
    text = (text or "").strip()
    if not 2 <= len(text) <= 200:
        raise ValueError("Escribe entre 2 y 200 caracteres.")
    typed = coordinates(text)
    if typed:
        return [{"name": f"{typed[0]:.6f}, {typed[1]:.6f}", "detail": "coordenadas", "lat": typed[0], "lon": typed[1]}]
    query = urllib.parse.urlencode({"q": text, "format": "jsonv2", "limit": MAX_RESULTS})
    request = urllib.request.Request(f"{URL}?{query}", headers={"User-Agent": AGENT, "Accept-Language": "es"})
    with opener(request, timeout=timeout) as response:
        found = json.loads(response.read().decode("utf-8"))
    results = []
    for item in found[:MAX_RESULTS]:
        name = item.get("name") or item.get("display_name", "").split(",")[0]
        detail = ", ".join(part.strip() for part in item.get("display_name", "").split(",")[1:3])
        results.append({"name": name, "detail": detail, "lat": float(item["lat"]), "lon": float(item["lon"])})
    return results
