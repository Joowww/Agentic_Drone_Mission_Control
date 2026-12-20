import json
import math
from pathlib import Path

from mission_control.domain.mission import (
    ConstraintDefinition,
    EnvironmentDefinition,
    FailsafeDefinition,
    GeoPoint,
    MissionDefinition,
    ObjectiveDefinition,
    RouteDefinition,
    VehicleDefinition,
    Waypoint,
)
from mission_control.adapters.qgc.import_context import (
    QGroundControlImportContext,
    QGroundControlImportResult,
)

MAV_CMD_NAV_WAYPOINT = 16
MAV_CMD_NAV_LOITER_TIME = 19
MAV_CMD_NAV_RETURN_TO_LAUNCH = 20
MAV_CMD_NAV_LAND = 21
MAV_CMD_NAV_TAKEOFF = 22
MAV_CMD_DO_CHANGE_SPEED = 178


MULTIROTOR_TYPES = {
    2,
    3,
    4,
    13,
    14,
    15,
    29,
    35,
    43,
}


VTOL_TYPES = {
    19,
    20,
    21,
    22,
    23,
    24,
}


def _vehicle_type_from_mavlink(
    vehicle_type: int,
) -> str:
    if vehicle_type == 1:
        return "fixed_wing"

    if vehicle_type in MULTIROTOR_TYPES:
        return "multirotor"

    if vehicle_type in VTOL_TYPES:
        return "vtol"

    if vehicle_type == 10:
        return "ugv"

    raise ValueError(
        "Unsupported QGroundControl MAV_TYPE: "
        f"{vehicle_type}"
    )


def _autopilot_from_mavlink(
    firmware_type: int,
) -> str:
    if firmware_type == 12:
        return "PX4"

    if firmware_type == 3:
        return "ArduPilot"

    return "unknown"


def _get_default_speed_kmh(
    mission_data: dict,
    vehicle_type: str,
) -> float:
    if vehicle_type == "multirotor":
        speed_mps = mission_data.get(
            "hoverSpeed"
        )

    else:
        speed_mps = mission_data.get(
            "cruiseSpeed"
        )

    if (
        speed_mps is None
        or speed_mps <= 0
    ):
        raise ValueError(
            "QGroundControl plan does not contain "
            "a valid vehicle speed."
        )

    return round(
        float(speed_mps) * 3.6,
        2,
    )


def _relative_altitude_m(
    altitude: float,
    frame: int,
    home_amsl_m: float,
) -> float:
    if frame in {
        3,
        6,
    }:
        return float(
            altitude
        )

    if frame in {
        0,
        5,
    }:
        return float(
            altitude
        ) - home_amsl_m

    if frame in {
        10,
        11,
    }:
        raise ValueError(
            "Terrain-relative QGroundControl "
            "altitude frames are not supported yet."
        )

    raise ValueError(
        "Unsupported MAVLink coordinate frame: "
        f"{frame}"
    )


def _extract_coordinate(
    item: dict,
    home_amsl_m: float,
) -> tuple[
    float,
    float,
    float,
]:
    params = item.get(
        "params"
    )

    if (
        not isinstance(
            params,
            list,
        )
        or len(params) < 7
    ):
        raise ValueError(
            "QGroundControl SimpleItem "
            "contains invalid params."
        )

    latitude = params[4]
    longitude = params[5]

    if (
        latitude is None
        or longitude is None
        or params[6] is None
    ):
        raise ValueError(
            "QGroundControl navigation item "
            "does not contain a complete position."
        )

    relative_altitude = _item_altitude_m(
        item,
        home_amsl_m,
    )

    return (
        float(
            latitude
        ),
        float(
            longitude
        ),
        relative_altitude,
    )


# QGroundControl AltitudeMode -> the MAVLink frames it is written with.
# 3 (calculated above terrain) and 4 (terrain frame) carry a terrain intent
# the mission model cannot represent.
ALTITUDE_MODE_FRAMES = {
    1: {3, 6},
    2: {0, 5},
}


def _item_altitude_m(
    item: dict,
    home_amsl_m: float,
) -> float:
    """Altitude relative to the planned home, or a ValueError.

    Nothing is assumed: the frame must be stated, the item's own
    ``Altitude`` (when present) must equal ``params[6]``, and the
    ``AltitudeMode`` (when present) must agree with the frame.
    """
    params = item.get(
        "params"
    ) or []

    altitude = (
        params[6]
        if len(params) >= 7
        else None
    )

    command = item.get(
        "command"
    )

    if altitude is None:
        raise ValueError(
            f"QGroundControl item {command} "
            "has no altitude (params[6])."
        )

    if "frame" not in item:
        raise ValueError(
            f"QGroundControl item {command} has no "
            "frame: the altitude reference is unknown."
        )

    frame = item["frame"]
    if type(frame) is not int:
        raise ValueError("QGroundControl coordinate frame must be a JSON integer.")
    if type(altitude) not in (int, float) or not math.isfinite(altitude):
        raise ValueError("QGroundControl altitude must be a finite JSON number.")

    stated = item.get(
        "Altitude"
    )

    if stated is not None and (type(stated) not in (int, float) or not math.isfinite(stated)):
        raise ValueError("QGroundControl Altitude must be a finite JSON number.")

    if (
        stated is not None
        and abs(
            float(stated)
            - float(altitude)
        ) > 1e-6
    ):
        raise ValueError(
            f"QGroundControl item {command} is "
            f"ambiguous: Altitude {stated} differs "
            f"from params[6] {altitude}."
        )

    mode = item.get(
        "AltitudeMode"
    )

    if mode is not None:
        if type(mode) is not int:
            raise ValueError("QGroundControl AltitudeMode must be a JSON integer.")

        if mode in {
            3,
            4,
        }:
            raise ValueError(
                f"QGroundControl item {command} uses "
                f"terrain AltitudeMode {mode}; "
                "terrain-relative altitudes are not "
                "supported yet."
            )

        if frame not in ALTITUDE_MODE_FRAMES.get(
            mode,
            set(),
        ):
            raise ValueError(
                f"QGroundControl item {command}: "
                f"AltitudeMode {mode} does not match "
                f"frame {frame}."
            )

    return _relative_altitude_m(
        altitude=float(
            altitude
        ),
        frame=frame,
        home_amsl_m=home_amsl_m,
    )


def load_qgroundcontrol_plan(
    file_path: str,
    context: QGroundControlImportContext,
) -> QGroundControlImportResult:
    path = Path(
        file_path
    )

    if not path.exists():
        raise FileNotFoundError(
            f"QGroundControl plan not found: {file_path}"
        )

    if not path.is_file():
        raise ValueError(
            "QGroundControl path is not a file."
        )

    if path.suffix.lower() != ".plan":
        raise ValueError(
            "QGroundControl plan must use "
            "the .plan extension."
        )

    try:
        with path.open(
            "r",
            encoding="utf-8",
        ) as file:
            data = json.load(
                file
            )

    except json.JSONDecodeError as error:
        raise ValueError(
            f"Invalid QGroundControl JSON: {error}"
        ) from error

    if data.get(
        "fileType"
    ) != "Plan":
        raise ValueError(
            "File is not a QGroundControl Plan."
        )

    mission_data = data.get(
        "mission"
    )

    if not isinstance(
        mission_data,
        dict,
    ):
        raise ValueError(  # noqa: TRY004
            "QGroundControl Plan has no "
            "valid mission object."
        )

    # Only the format versions the importer was written for (Plan file
    # version 1, mission version 2, as the project's exporter writes them).
    # Another version is refused instead of being read field by field.
    # A version is a JSON integer: true/false (Python bool is an int and
    # True == 1), 1.0, "1", null or an absent field are not versions.
    def _is_version(
        value,
        supported: int,
    ) -> bool:
        return (
            type(value) is int
            and value == supported
        )

    if not _is_version(
        data.get("version"),
        1,
    ) or not _is_version(
        mission_data.get("version"),
        2,
    ):
        raise ValueError(
            "Unsupported QGroundControl Plan version: "
            f"file {data.get('version')!r}, "
            f"mission {mission_data.get('version')!r} "
            "(supported: file 1, mission 2; JSON integers)."
        )

    # geoFence and rallyPoints are not imported into the mission model.
    # When present they must be the version the exporter writes (2).
    # Inclusion polygons are accepted only if the whole route lies inside
    # them (checked below); circles, exclusions and rally points are
    # refused, since they would otherwise be dropped without notice.
    fence_polygons = []
    fence = data.get("geoFence")
    if isinstance(fence, dict) and _is_version(fence.get("version"), 2):
        fence_polygons = fence.get("polygons") or []
        if not isinstance(fence_polygons, list) or not all(
            isinstance(f, dict) and f.get("inclusion") is True
            for f in fence_polygons
        ):
            raise ValueError(
                "QGroundControl geoFence: only inclusion polygons "
                "are supported."
            )
    for section, content_keys in (
        ("geoFence", ("circles",)),
        ("rallyPoints", ("points",)),
    ):
        if section not in data:
            continue

        value = data[section]

        if (
            not isinstance(
                value,
                dict,
            )
            or not _is_version(
                value.get("version"),
                2,
            )
        ):
            raise ValueError(
                f"Unsupported QGroundControl {section}: "
                f"version {value.get('version') if isinstance(value, dict) else None!r} "
                "(supported: 2, a JSON integer)."
            )

        if any(
            value.get(key)
            for key in content_keys
        ):
            raise ValueError(
                f"QGroundControl {section} content is not "
                "imported: remove it from the plan or "
                "declare it in the site description."
            )

    home = mission_data.get(
        "plannedHomePosition"
    )

    if (
        not isinstance(
            home,
            list,
        )
        or len(home) < 3
    ):
        raise ValueError(
            "QGroundControl mission has no "
            "valid plannedHomePosition."
        )

    # Three finite JSON numbers. float(None) raised TypeError, which
    # escapes callers that handle structural errors as ValueError;
    # a bool or a string is not a coordinate either.
    for index, name in enumerate(
        ("latitude", "longitude", "altitude")
    ):
        value = home[index]

        if type(value) not in (
            int,
            float,
        ) or not math.isfinite(value):
            raise ValueError(
                "QGroundControl mission "
                f"plannedHomePosition {name} is not "
                f"a finite number: {value!r}."
            )

    home_latitude = float(
        home[0]
    )

    home_longitude = float(
        home[1]
    )

    home_amsl_m = float(
        home[2]
    )

    items = mission_data.get(
        "items"
    )

    if (
        not isinstance(
            items,
            list,
        )
        or not items
    ):
        raise ValueError(
            "QGroundControl mission "
            "contains no mission items."
        )

    complex_items = [
        item
        for item in items
        if item.get(
            "type"
        ) == "ComplexItem"
    ]

    if complex_items:
        complex_types = sorted(
            {
                str(
                    item.get(
                        "complexItemType",
                        "unknown",
                    )
                )
                for item
                in complex_items
            }
        )

        raise ValueError(
            "This QGroundControl adapter currently "
            "supports SimpleItem missions only. "
            "Unsupported ComplexItem type(s): "
            + ", ".join(
                complex_types
            )
        )

    mav_vehicle_type = int(
        mission_data.get(
            "vehicleType",
            0,
        )
    )

    firmware_type = int(
        mission_data.get(
            "firmwareType",
            0,
        )
    )

    vehicle_type = (
        _vehicle_type_from_mavlink(
            mav_vehicle_type
        )
    )

    autopilot = (
        _autopilot_from_mavlink(
            firmware_type
        )
    )

    default_speed_kmh = (
        _get_default_speed_kmh(
            mission_data,
            vehicle_type,
        )
    )

    current_speed_kmh = (
        default_speed_kmh
    )

    waypoints = []

    warnings = []

    takeoff_altitudes = []

    return_to_home = False

    waypoint_counter = 1

    for item in items:
        if item.get(
            "type"
        ) != "SimpleItem":
            raise ValueError(
                "Unsupported QGroundControl "
                "mission item type."
            )

        command = int(
            item.get(
                "command",
                -1,
            )
        )

        if (
            command
            == MAV_CMD_DO_CHANGE_SPEED
        ):
            params = item.get(
                "params",
                [],
            )

            if (
                len(params) >= 2
                and params[1] is not None
                and float(
                    params[1]
                ) > 0
            ):
                current_speed_kmh = round(
                    float(
                        params[1]
                    )
                    * 3.6,
                    2,
                )

            continue

        if (
            command
            == MAV_CMD_NAV_RETURN_TO_LAUNCH
        ):
            return_to_home = True

            continue

        if (
            command
            == MAV_CMD_NAV_TAKEOFF
        ):
            # The mission model takes off to the first waypoint
            # altitude; a different requested takeoff altitude is
            # compared after the loop instead of being dropped.
            takeoff_altitudes.append(
                _item_altitude_m(
                    item,
                    home_amsl_m,
                )
            )

            warnings.append(
                "MAV_CMD_NAV_TAKEOFF was not "
                "converted into a horizontal waypoint. "
                "Vertical takeoff dynamics are not "
                "modelled yet."
            )

            continue

        if command in {
            MAV_CMD_NAV_WAYPOINT,
            MAV_CMD_NAV_LOITER_TIME,
            MAV_CMD_NAV_LAND,
        }:
            (
                latitude,
                longitude,
                altitude_m,
            ) = _extract_coordinate(
                item,
                home_amsl_m,
            )

            if (
                command
                == MAV_CMD_NAV_LOITER_TIME
            ):
                action = "loiter"

            else:
                action = "navigate"

            waypoint = Waypoint(
                waypoint_id=(
                    f"QGC_WP{waypoint_counter}"
                ),
                latitude=latitude,
                longitude=longitude,
                altitude_m=altitude_m,
                speed_kmh=(
                    current_speed_kmh
                ),
                action=action,
            )

            waypoints.append(
                waypoint
            )

            waypoint_counter += 1

            if (
                command
                == MAV_CMD_NAV_LAND
            ):
                warnings.append(
                    "MAV_CMD_NAV_LAND was converted "
                    "to a navigation endpoint. "
                    "Landing dynamics are not "
                    "modelled yet."
                )

            continue

        warnings.append(
            "Skipped unsupported MAVLink command: "
            f"{command}"
        )

    if not waypoints:
        raise ValueError(
            "No supported positional mission "
            "items could be imported."
        )

    if fence_polygons:
        from mission_control.adapters.qgc.plan_export import (
            fence_problems,
        )

        route = [(home_latitude, home_longitude)] + [
            (w.latitude, w.longitude) for w in waypoints
        ]
        for fence_polygon in fence_polygons:
            problems = fence_problems(
                fence_polygon.get("polygon"), route
            )
            if problems:
                raise ValueError(
                    "QGroundControl " + "; ".join(problems) + "."
                )
        warnings.append(
            f"geoFence: {len(fence_polygons)} inclusion polygon(s) "
            "contain the route; the fence is not part of the "
            "mission model."
        )

    for takeoff_altitude in takeoff_altitudes:
        if abs(
            takeoff_altitude
            - waypoints[0].altitude_m
        ) > 0.01:
            raise ValueError(
                "QGroundControl TAKEOFF altitude "
                f"{takeoff_altitude} m differs from the "
                "first waypoint altitude "
                f"{waypoints[0].altitude_m} m: the mission "
                "model takes off to the first waypoint "
                "altitude, so the requested takeoff "
                "altitude would be changed."
            )

    mission_name = (
        path.stem
        .replace(
            "_",
            " ",
        )
        .title()
    )

    mission_id = (
        "qgc_"
        + path.stem.lower()
    )

    mission = MissionDefinition(
        mission_id=mission_id,

        name=mission_name,

        source="qgroundcontrol",

        vehicle=VehicleDefinition(
            vehicle_id=(
                context.vehicle_id
            ),
            vehicle_type=(
                vehicle_type
            ),
            autopilot=(
                autopilot
            ),
            cruise_speed_kmh=(
                default_speed_kmh
            ),
            battery_percent=(
                context.battery_percent
            ),
            battery_consumption_percent_per_minute=(
                context
                .battery_consumption_percent_per_minute
            ),
        ),

        objective=ObjectiveDefinition(
            objective_type="custom",
            target=path.stem,
            description=(
                "Mission imported from "
                "QGroundControl."
            ),
        ),

        route=RouteDefinition(
            mode="waypoints",

            home=GeoPoint(
                latitude=(
                    home_latitude
                ),
                longitude=(
                    home_longitude
                ),
                altitude_m=0.0,
            ),

            waypoints=waypoints,

            return_to_home=(
                return_to_home
            ),
        ),

        environment=EnvironmentDefinition(
            wind_speed_kmh=(
                context.wind_speed_kmh
            ),
            wind_direction_from_deg=(
                context
                .wind_direction_from_deg
            ),
        ),

        constraints=ConstraintDefinition(
            minimum_battery_reserve_percent=(
                context
                .minimum_battery_reserve_percent
            ),
            maximum_wind_speed_kmh=(
                context
                .maximum_wind_speed_kmh
            ),
            maximum_altitude_m=(
                context.maximum_altitude_m
            ),
        ),

        failsafe=FailsafeDefinition(
            low_battery_action=(
                "RETURN_TO_HOME"
            ),
            unsafe_wind_action=(
                "RETURN_TO_HOME"
            ),
            communication_loss_action=(
                "RETURN_TO_HOME"
            ),
        ),
    )

    return QGroundControlImportResult(
        mission=mission,
        warnings=warnings,
        planned_home_amsl_m=(
            home_amsl_m
        ),
        source_item_count=len(
            items
        ),
        imported_waypoint_count=len(
            waypoints
        ),
    )