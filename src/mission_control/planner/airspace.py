"""The UAS geographical zones of ENAIRE that each drone route crosses, and how high it may fly.

ENAIRE publishes the zones of Spanish airspace (RD 517/2024) as an ArcGIS feature service with
three layers: aeronautical zones (airports, CTR, TMA...), infrastructures and urban areas. Each
zone has a lower limit: below it the zone does not apply. The Planner reads the zones crossed
by every drone route and takes the lowest of those limits as the height to stay under.

Urban zones only say that the place may be an urban environment, which the operator has to
check on the ground; they set no height. The official map is drones.enaire.es; this check is
informative and replaces neither that map nor the coordination or authorisation a zone asks for.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request

from mission_control.planner import mission as pm
from mission_control.planner import terrain

SERVICE = "https://servais.enaire.es/insigniads/rest/services/NSF_SRV/SRV_UAS_ZG_data_V2/FeatureServer"
LAYERS = {0: "infraestructura", 2: "aeronáutica", 3: "urbana"}
URBAN = 3
SOURCE = "ENAIRE, zonas geográficas UAS"
OFFICIAL_MAP = "https://drones.enaire.es"
TIMEOUT_S = 15.0
FIELDS = "identifier,name,type,reasons,lower,lowerReference,upper,upperReference,uom"


def enaire_query(layer: int, path: list[tuple[float, float]]) -> list[dict]:
    """Attributes of the zones of one layer that the (lat, lon) path crosses."""
    geometry = {"paths": [[[lon, lat] for lat, lon in path]], "spatialReference": {"wkid": 4326}}
    body = urllib.parse.urlencode({
        "geometry": json.dumps(geometry), "geometryType": "esriGeometryPolyline", "inSR": 4326,
        "spatialRel": "esriSpatialRelIntersects", "outFields": FIELDS, "returnGeometry": "false",
        "f": "json",
    }).encode()
    with urllib.request.urlopen(f"{SERVICE}/{layer}/query", data=body, timeout=TIMEOUT_S) as reply:
        data = json.loads(reply.read().decode("utf-8"))
    if "error" in data:
        raise OSError(f"ENAIRE: {data['error'].get('message', data['error'])}")
    return [f["attributes"] for f in data.get("features", [])]


def lower_agl(zone: dict, ground_amsl: float | None) -> float | None:
    """The zone's lower limit in metres above the ground at the take-off, or None if unknown."""
    value = zone.get("lower")
    if value is None:
        return 0.0  # no lower limit: the zone starts at the ground
    if (zone.get("uom") or "M").upper() in ("FT", "FEET"):
        value *= 0.3048
    if (zone.get("lowerReference") or "AGL").upper() == "AMSL":
        return None if ground_amsl is None else value - ground_amsl
    return float(value)


def check(mission, query=enaire_query, ground=terrain.fetch) -> dict:
    """Per drone: the zones crossed, the lowest lower limit among them and whether the route
    goes above it. Heights are compared with the route's heights over the take-off spot."""
    pm.validate(mission)
    drones = [v for v in mission["vehicles"] if v["kind"] == "drone"]
    out = {}
    try:
        for vehicle in drones:
            path = [(lat, lon) for lat, lon, _ in terrain.samples(mission, vehicle, step_m=50.0)]
            path = [terrain.home_of(vehicle)] + path
            if len(path) < 2:
                path = path * 2
            home = terrain.home_of(vehicle)
            ground_amsl = ground(terrain.TERRAIN, *home)
            if ground_amsl is None:
                ground_amsl = ground(terrain.IGN_TERRAIN, *home)
            zones, seen = [], set()
            for layer, kind in LAYERS.items():
                for z in query(layer, path):
                    key = (layer, z.get("identifier"), z.get("name"))
                    if key in seen:
                        continue
                    seen.add(key)
                    zones.append({"id": z.get("identifier"), "name": z.get("name") or z.get("identifier"),
                                  "type": z.get("type"), "reasons": z.get("reasons"), "layer": kind,
                                  "lower_m": None if layer == URBAN else lower_agl(z, ground_amsl)})
            limiting = [z for z in zones if z["layer"] != "urbana"]
            known = [z for z in limiting if z["lower_m"] is not None]
            worst = min(known, key=lambda z: z["lower_m"], default=None)
            planned = max((alt for _, _, alt in terrain.samples(mission, vehicle)), default=0.0)
            limit = None if worst is None else max(0.0, round(worst["lower_m"], 1))
            out[vehicle["id"]] = {
                "zones": sorted(zones, key=lambda z: (z["lower_m"] is None, z["lower_m"] or 0)),
                "limit_m": limit,
                "limit_zone": None if worst is None else worst["name"],
                "from_ground": limit is not None and limit <= 0,
                "unknown_limit": [z["name"] for z in limiting if z["lower_m"] is None],
                "urban": any(z["layer"] == "urbana" for z in zones),
                "planned_max_m": planned,
                "over": limit is not None and planned > limit,
            }
    except OSError as exc:
        return {"ok": False, "error": f"sin conexión con ENAIRE: {exc}"}
    return {"ok": True, "source": SOURCE, "official_map": OFFICIAL_MAP, "drones": out}
