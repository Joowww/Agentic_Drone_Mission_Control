"""Data contract compatible with a FUTURE OpenMCT dashboard, from the same normalized telemetry PlotJuggler uses.

No dashboard is built here (PlotJuggler stays the viewer). Two plain-JSON documents an OpenMCT telemetry plugin can
serve as-is: a dictionary (objects with their value/time metadata, OpenMCT's ``telemetry.values`` with domain and range
hints) and the historical points per key ({id, timestamp ms UTC, value}). Times are the HOST_UTC midpoints of the
recorded reads; ROS header stamps are not mixed in. Only recorded points are emitted (no interpolation).
"""
from __future__ import annotations

from datetime import datetime, timedelta

SERIES = {  # key -> (normalized table, column, units)
    "pos.north": ("positions", "north_m", "m"), "pos.east": ("positions", "east_m", "m"),
    "pos.up": ("positions", "up_m", "m"), "nav.cross_track": ("tracking", "cross_track_m", "m"),
    "nav.dist_h_to_target": ("tracking", "dist_h_to_target_m", "m"),
}


def dictionary(normalized: dict, *, namespace: str = "tfg.telemetry") -> dict:
    vehicle = normalized["vehicle_id"]
    return {"name": f"TFG {vehicle} (recorded SITL)", "key": f"{namespace}.{vehicle}", "measurements": [
        {"name": key, "key": key, "source": f"{table}.{column}",
         "values": [{"key": "value", "name": column, "units": units, "format": "float", "hints": {"range": 1}},
                    {"key": "utc", "source": "timestamp", "name": "Timestamp (host UTC midpoint of the read)",
                     "format": "utc", "hints": {"domain": 1}}]}
        for key, (table, column, units) in SERIES.items()]}


def history(normalized: dict) -> dict:
    t0 = datetime.fromisoformat(normalized["t0_utc"].replace("Z", "+00:00"))
    out = {}
    for key, (table, column, _) in SERIES.items():
        out[key] = [{"id": key, "timestamp": int((t0 + timedelta(seconds=row["t_s"])).timestamp() * 1000),
                     "value": row[column]} for row in normalized[table] if row.get(column) is not None]
    return out
