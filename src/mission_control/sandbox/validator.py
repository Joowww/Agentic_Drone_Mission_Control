"""Bounded QGC SimpleItem analysis, stdlib only, shared by both executors.

VALIDATED means this restricted analysis profile passed, never flight authorization.
No input is evaluated as Python, shell, a filename, URL, or vehicle instruction.
"""
import base64
import hashlib
import json
import math
import re
from fractions import Fraction

MAX_BYTES = 262144
MAX_ITEMS = 500
OPERATION = "ANALYZE_QGC_PLAN"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def strict_json(data):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result: raise ValueError("duplicate JSON key")
            result[key] = value
        return result
    def invalid(_): raise ValueError("non-finite JSON constant")
    return json.loads(data, object_pairs_hook=pairs, parse_constant=invalid)


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def distance(a, b):
    p, q = math.radians(a[0]), math.radians(b[0])
    h = math.sin((q-p)/2)**2 + math.cos(p)*math.cos(q)*math.sin(math.radians(b[1]-a[1])/2)**2
    return 6371008.8 * 2 * math.asin(math.sqrt(min(1, max(0, h))))


def segment_intersects_box(a, b, box):
    """Closed segment/closed rectangle in the declared linear latitude/longitude model.

    Exact rational slab clipping of the parsed decimal coordinates. Touching an edge/corner is forbidden.
    This checks planned segments, not curved autopilot trajectories or physical clearance.
    """
    if any(max(a[i],b[i])<box[i] or min(a[i],b[i])>box[i+2] for i in (0,1)):
        return False
    lo, hi = Fraction(0), Fraction(1)
    for i in (0,1):
        start,end,low,high = (Fraction(str(v)) for v in (a[i],b[i],box[i],box[i+2]))
        delta=end-start
        if delta==0:
            if not low<=start<=high:return False
            continue
        t0,t1=sorted(((low-start)/delta,(high-start)/delta))
        lo,hi=max(lo,t0),min(hi,t1)
        if lo>hi:return False
    return True


def analyze(request):
    result = {"schema": "tfg.sandbox.analysis/1", "mission_id": request.get("mission_id"),
              "operation": OPERATION, "status": "REJECTED", "authorized_for_execution": False,
              "plan_hash": None, "errors": [], "warnings": [], "metrics": {}, "waypoints": [],
              "assessments": {"structure":"NOT_CONFIRMED", "constraints":"NOT_CONFIRMED",
                              "mission_contract":"NOT_REQUESTED", "authorization":"NOT_GRANTED",
                              "execution":"NOT_OBSERVED", "safe_completion":"NOT_CONFIRMED"},
              "geometry_model":"LINEAR_LAT_LON_SEGMENTS_CLOSED_BOXES"}
    def reject(code):
        result["errors"].append(code)
        if code in {"OUTSIDE_BOUNDS","ALTITUDE_LIMIT","ROVER_ALTITUDE","BATTERY_INSUFFICIENT",
                    "WIND_EXCESSIVE","SPEED_EXCESSIVE_OR_INVALID","FORBIDDEN_SEGMENT_INTERSECTION",
                    "ROUTE_DISTANCE_LIMIT","GEOMETRY_AMBIGUOUS_ANTIMERIDIAN"}:
            result["assessments"]["constraints"]="FAIL"
        elif code.startswith('MISSING_'):
            result["assessments"]["mission_contract"]="FAIL"
        return result
    try:
        if set(request) != {"mission_id", "plan_hash", "operation", "constraints", "timeout_s", "input_b64"}:
            return reject("REQUEST_SCHEMA")
        if not isinstance(request["mission_id"], str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", request["mission_id"]):
            return reject("MISSION_ID")
        if request["operation"] != OPERATION: return reject("OPERATION_NOT_ALLOWED")
        if not number(request["timeout_s"]) or not .05 <= request["timeout_s"] <= 10: return reject("TIME_LIMIT")
        encoded = request["input_b64"]
        if not isinstance(encoded, str) or len(encoded) > ((MAX_BYTES+2)//3)*4: return reject("INPUT_TOO_LARGE")
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > MAX_BYTES: return reject("INPUT_TOO_LARGE")
        result["plan_hash"] = digest(raw)
        if not isinstance(request["plan_hash"], str) or request["plan_hash"] != result["plan_hash"]:
            return reject("INPUT_HASH_MISMATCH")
        c = request["constraints"]
        if not isinstance(c, dict) or set(c) - {"max_items", "bbox", "max_speed_mps", "max_altitude_m",
                "max_route_m", "battery_percent", "wind_mps", "forbidden_boxes", "completion_policy"}: return reject("CONSTRAINT_SCHEMA")
        completion=c.get('completion_policy')
        if completion is not None:
            if (not isinstance(completion,dict) or set(completion)!={'terminal_commands','require_disarm'}
                or type(completion['require_disarm'])is not bool
                or not isinstance(completion['terminal_commands'],list) or not completion['terminal_commands']
                or any(type(cmd)is not int or cmd not in (20,21) for cmd in completion['terminal_commands'])
                or len(set(completion['terminal_commands']))!=len(completion['terminal_commands'])):
                return reject('CONSTRAINT_SCHEMA')
            result['assessments']['mission_contract']='NOT_CONFIRMED'
            result['completion_requirements']=completion
        limits = {"max_items": (1, MAX_ITEMS, 100), "max_speed_mps": (.01, 30, 2),
                  "max_altitude_m": (0, 120, 120), "max_route_m": (0, 20000, 10000)}
        for key, (lo, hi, default) in limits.items():
            value = c.get(key, default)
            if not number(value) or not lo <= value <= hi or (key=="max_items" and type(value) is not int):
                return reject("CONSTRAINT_RANGE")
        def box_valid(box):
            return (isinstance(box, list) and len(box)==4 and all(number(x) for x in box)
                    and -90<=box[0]<=box[2]<=90 and -180<=box[1]<=box[3]<=180)
        box = c.get("bbox", [-90,-180,90,180])
        forbidden = c.get("forbidden_boxes", [])
        if not box_valid(box) or not isinstance(forbidden,list) or len(forbidden)>16 or not all(map(box_valid,forbidden)):
            return reject("BOUNDS_SCHEMA")
        for key, hi in [("battery_percent",100), ("wind_mps",200)]:
            value = c.get(key)
            if value is not None and (not number(value) or not 0<=value<=hi): return reject("CONTEXT_RANGE")
        for key in ["battery_percent","wind_mps"]:
            if c.get(key) is None: result["warnings"].append(key.upper()+"_NOT_ASSESSED")
        p = strict_json(raw)
        if not isinstance(p,dict) or set(p)-{"fileType","version","groundStation","mission","geoFence","rallyPoints"}:
            return reject("PLAN_SCHEMA")
        if p.get("fileType")!="Plan" or type(p.get("version")) is not int or p["version"]!=1 or p.get("groundStation")!="QGroundControl":
            return reject("PLAN_HEADER")
        for key, collection in [("geoFence", ["circles","polygons"]),("rallyPoints",["points"])]:
            obj=p.get(key)
            if not isinstance(obj,dict) or set(obj)!=set(["version"]+collection) or type(obj["version"]) is not int or obj["version"]!=2:
                return reject("AUXILIARY_SCHEMA")
            if any(obj[k]!=[] for k in collection): return reject("UNSUPPORTED_FENCE_OR_RALLY")
        m=p.get("mission")
        if not isinstance(m,dict) or set(m)-{"version","items","plannedHomePosition","vehicleType","firmwareType","cruiseSpeed","hoverSpeed","globalPlanAltitudeMode"}:
            return reject("MISSION_SCHEMA")
        if not {"version","items","plannedHomePosition","vehicleType","firmwareType","cruiseSpeed","hoverSpeed"} <= set(m):
            return reject("MISSION_REQUIRED_FIELDS")
        if type(m["version"]) is not int or m["version"]!=2 or type(m["vehicleType"]) is not int or m["vehicleType"] not in (2,10) or type(m["firmwareType"]) is not int or m["firmwareType"]!=3:
            return reject("MISSION_PROFILE_UNSUPPORTED")
        if "globalPlanAltitudeMode" in m and m["globalPlanAltitudeMode"]!=1: return reject("ALTITUDE_MODE_UNSUPPORTED")
        for speed in (m["cruiseSpeed"],m["hoverSpeed"]):
            if not number(speed) or speed<=0: return reject("SPEED_EXCESSIVE_OR_INVALID")
        home=m["plannedHomePosition"]
        if not isinstance(home,list) or len(home)!=3 or not all(map(number,home)) or not -90<=home[0]<=90 or not -180<=home[1]<=180:
            return reject("HOME_INVALID")
        items=m["items"]
        if not isinstance(items,list) or not 1<=len(items)<=c.get("max_items",100): return reject("ITEM_COUNT")
        ids=set()
        speed_values=[m["cruiseSpeed"],m["hoverSpeed"]]
        for item in items:
            if not isinstance(item,dict) or set(item)-{"type","command","frame","params","autoContinue","doJumpId","Altitude","AltitudeMode","AMSLAltAboveTerrain"}:
                return reject("ITEM_SCHEMA")
            if not {"type","command","frame","params","autoContinue","doJumpId"}<=set(item): return reject("ITEM_REQUIRED_FIELDS")
            if item["type"]!="SimpleItem" or type(item["command"]) is not int or item["command"] not in (16,21,22,178):
                return reject("COMMAND_NOT_ALLOWED")
            if type(item["frame"]) is not int or item["frame"] not in (0,2,3): return reject("FRAME_UNSUPPORTED")
            if type(item["doJumpId"]) is not int or item["doJumpId"]<=0 or item["doJumpId"] in ids or type(item["autoContinue"]) is not bool:
                return reject("ITEM_ID_OR_CONTINUE")
            ids.add(item["doJumpId"])
            params=item["params"]
            if not isinstance(params,list) or len(params)!=7 or any(not number(v) and not (i==3 and v is None) for i,v in enumerate(params)):
                return reject("PARAMETERS_INVALID")
            for key in ("Altitude","AMSLAltAboveTerrain"):
                if item.get(key) is not None and not number(item[key]): return reject("ALTITUDE_INVALID")
            if "AltitudeMode" in item and (type(item["AltitudeMode"]) is not int or item["AltitudeMode"]!=1): return reject("ALTITUDE_MODE_UNSUPPORTED")
            if m["vehicleType"]==10 and item["command"] in (21,22): return reject("ROVER_COMMAND_UNSUPPORTED")
            if item["command"]==178:
                if params[0] not in (0,1) or (m["vehicleType"]==10 and params[0]!=1): return reject("SPEED_TYPE_UNSUPPORTED")
                if item["frame"]!=2 or params[1]<=0: return reject("SPEED_EXCESSIVE_OR_INVALID")
                speed_values.append(params[1])
            elif item["command"] in (16,21,22):
                if item["frame"]!=3: return reject("RELATIVE_ALTITUDE_REQUIRED")
                lat,lon,alt=params[4:7]
                if not (-90<=lat<=90 and -180<=lon<=180): return reject("COORDINATES_INVALID")
                if alt<0:return reject("ALTITUDE_LIMIT")
                if "Altitude" in item and item["Altitude"]!=alt: return reject("ALTITUDE_REPRESENTATION_MISMATCH")
                result["waypoints"].append({"lat":lat,"lon":lon,"alt_m":alt,"item_id":item["doJumpId"]})
        result['assessments']['structure']='PASS'
        if c.get("battery_percent") is not None and c["battery_percent"] < 20: return reject("BATTERY_INSUFFICIENT")
        if c.get("wind_mps") is not None and c["wind_mps"] > 10: return reject("WIND_EXCESSIVE")
        if any(speed>c.get('max_speed_mps',2) for speed in speed_values): return reject('SPEED_EXCESSIVE_OR_INVALID')
        if not (box[0]<=home[0]<=box[2] and box[1]<=home[1]<=box[3]): return reject('OUTSIDE_BOUNDS')
        for w in result['waypoints']:
            if not (box[0]<=w['lat']<=box[2] and box[1]<=w['lon']<=box[3]): return reject('OUTSIDE_BOUNDS')
            if not 0<=w['alt_m']<=c.get('max_altitude_m',120): return reject('ALTITUDE_LIMIT')
            if m['vehicleType']==10 and w['alt_m']!=0:return reject('ROVER_ALTITUDE')
        points=[home]+[[w["lat"],w["lon"],w["alt_m"]] for w in result["waypoints"]]
        if len(points)<2: return reject("NO_WAYPOINTS")
        legs=[]
        for a,b in zip(points,points[1:]):
            legs.append(distance(a,b))
            for f in forbidden:
                if abs(a[1]-b[1])>180:return reject('GEOMETRY_AMBIGUOUS_ANTIMERIDIAN')
                if segment_intersects_box(a,b,f):
                    return reject("FORBIDDEN_SEGMENT_INTERSECTION")
        total=sum(legs)
        if total>c.get("max_route_m",10000): return reject("ROUTE_DISTANCE_LIMIT")
        result["metrics"]={"items":len(items),"waypoint_count":len(points)-1,
                           "horizontal_distance_m":total,"max_leg_m":max(legs),"input_bytes":len(raw)}
        result['assessments']['constraints']='PASS'
        if completion is not None:
            nav=[it['command']for it in items if it['command']!=178]
            if m['vehicleType']!=2:return reject('CONSTRAINT_SCHEMA')
            if not nav or nav[-1]not in completion['terminal_commands']:
                return reject('MISSING_LAND' if completion['terminal_commands']==[21] else 'MISSING_REQUIRED_TERMINAL')
            result['assessments']['mission_contract']='PASS'
        result["status"]="VALIDATED"
        return result
    except (ValueError,TypeError,KeyError,OverflowError,RecursionError,UnicodeError):
        return reject("MALFORMED_OR_INVALID_INPUT")
