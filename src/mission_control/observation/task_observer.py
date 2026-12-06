"""Accredited task observer: what the MAVLink link of ONE bound vehicle shows about ONE task, as a
``tfg.mission-observation/1`` VEHICLE_STATE record with the ``task-snapshot/1`` profile that the adaptation bridge
already consumes. Read-only: it parses tlog frames and reads attributes of the adapter's vehicle object. It never
sends MAVLink, never authorizes and never decides.

Every field of the snapshot is classified (``payload.observer.fields``):
  OBSERVED  value read from one MAVLink message of the bound SYSID, with its receipt UTC and age
  DERIVED   computed from OBSERVED values by a stated rule (e.g. distance to the plan home)
  DECLARED  a constant of the task context, not of the vehicle (the executor's waypoint tolerance)
  UNKNOWN   no fresh message, an identity conflict or no rule; the field is NOT given to the engine

Rules that are never relaxed:
  * Completion is COMPLETED only when ``completion.assess_copter_execution`` confirms the trusted completion report.
    Disarmed, landed or "at the last coordinate" is never enough; a disarmed vehicle that armed earlier and has no
    confirmed report is UNKNOWN.
  * A message older than MAX_FIELD_AGE_S at the observation instant is UNKNOWN (stale), never last-known-good.
  * Times are tlog receipt UTC (wall clock). The adapter's monotonic clock is used only for an age (a duration) and
    to check that the in-memory link and its tlog describe the same heartbeat.
  * Front ends fix the provenance; the caller cannot choose it:
      recorded(...)  REPLAY_RECORDED_SITL, only for a tlog listed with its hash in a sealed SHA256SUMS
      fixture(...)   SYNTHETIC (hand-built MAVLink frames for tests)
      live(...)      LIVE_MAVLINK, only when the adapter's own vehicle object AND its tlog show the same fresh heartbeat
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import struct

from mission_control.execution import completion
from mission_control.observation import mission_observation as mo
from mission_control.authorization import admission
from mission_control.supervisor.adaptation_bridge import PROFILE, task_snapshot
from mission_control.observation.mission_story import tlog_frames
from mission_control.observation.adapter import COPTER_MODES, ROVER_MODES

SCHEMA = "tfg.task-observation/1"
MAX_FIELD_AGE_S = admission.MAX_HEARTBEAT_AGE_S        # the same currency rule as admission (3 s)
START_TOLERANCE_M = 2.0
LANDED = {0: None, 1: True, 2: False, 3: False, 4: False}  # EXTENDED_SYS_STATE.landed_state -> on_ground
LANDED_NAME = {0: "UNDEFINED", 1: "ON_GROUND", 2: "IN_AIR", 3: "TAKEOFF", 4: "LANDING"}
LIVE_CLOCK_SLACK_S, LIVE_CLOCK_RATE = 0.5, 0.05         # WSL2 drift measured at 4-5 % (mission-observation-v1 §3)


class NotObservable(ValueError):
    """The requested observation cannot be produced honestly (no frames, cut outside the recording, not live...)."""


def _utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _dist_m(lat, lon, lat0, lon0) -> float:
    return math.hypot((lat - lat0) * 111320.0, (lon - lon0) * 111320.0 * math.cos(math.radians(lat0)))


# -------------------------------------------------------------------------------------------------- tlog reading
def read_frames(frames, sysid: int, *, until: float) -> dict:
    """Latest decoded message of each kind from the bound autopilot, up to ``until`` (receipt wall time, inclusive),
    plus the history facts the task state needs (was an arm ever observed) and identity conflicts."""
    s = {"frames": 0, "first": None, "last": None, "arm_observed_at": None, "foreign_autopilots": set()}
    for ts, sid, msgid, p in frames:
        if ts > until:
            break
        s["frames"] += 1
        s["first"] = ts if s["first"] is None else s["first"]
        s["last"] = ts
        if msgid == 0:
            custom_mode, mav_type, autopilot, base_mode = struct.unpack("<IBBB", p.ljust(9, b"\0")[:7])
            if autopilot != 3:
                continue                                           # GCS / companion heartbeats are not the vehicle
            if sid != sysid:
                s["foreign_autopilots"].add(sid)
                continue
            s["heartbeat"] = {"t": ts, "custom_mode": custom_mode, "mav_type": mav_type, "autopilot": autopilot,
                              "base_mode": base_mode, "armed": bool(base_mode & 128)}
            if base_mode & 128 and s["arm_observed_at"] is None:
                s["arm_observed_at"] = ts
        elif sid != sysid:
            continue
        elif msgid == 1:                                           # SYS_STATUS
            q = p.ljust(31, b"\0")
            health, = struct.unpack("<I", q[8:12])
            s["sys_status"] = {"t": ts, "battery_remaining": struct.unpack("<b", q[30:31])[0],
                               "prearm_healthy": bool(health & 0x10000000)}
        elif msgid == 24:                                          # GPS_RAW_INT
            s["gps"] = {"t": ts, "fix_type": p.ljust(29, b"\0")[28]}
        elif msgid == 33:                                          # GLOBAL_POSITION_INT
            _tb, lat, lon, _alt, rel = struct.unpack("<Iiiii", p.ljust(20, b"\0")[:20])
            if lat or lon:
                s["position"] = {"t": ts, "lat": lat / 1e7, "lon": lon / 1e7, "rel_alt_m": rel / 1000.0}
        elif msgid == 242:                                         # HOME_POSITION
            lat, lon = struct.unpack("<ii", p.ljust(8, b"\0")[:8])
            s["home"] = {"t": ts, "lat": lat / 1e7, "lon": lon / 1e7}
        elif msgid == 245:                                         # EXTENDED_SYS_STATE
            s["landed"] = {"t": ts, "landed_state": p.ljust(2, b"\0")[1]}
        elif msgid == 253:                                         # STATUSTEXT: the autopilot's own failsafe reports
            text = p[1:51].split(b"\0")[0].decode("ascii", errors="replace")
            if "failsafe" in text.lower():
                s["failsafe"] = {"t": ts, "severity": p[0], "text": text, "active": "clear" not in text.lower()}
    return s


# ----------------------------------------------------------------------------------------------- task context
def task_context(mission_dir: Path, vehicle_id: str, *, execution_id: str, binding: dict, plan_version: int = 1,
                 waypoint_tolerance_m: float | None = None, target_index: int | None = None) -> dict:
    """Identities and geometry of one task, read from the validated mission. ``target_index`` is the navigation item
    the executor declares active; without it the waypoint error is UNKNOWN (the link does not say which it is)."""
    man = json.loads((Path(mission_dir) / "manifest.json").read_bytes())
    entry = next(v for v in man["vehicles"] if v["vehicle_id"] == vehicle_id)
    plan_path = Path(mission_dir) / entry["plan"]["path"]
    if _sha(plan_path) != entry["plan"]["sha256"]:
        raise ValueError("PLAN_HASH_MISMATCH")
    mission = json.loads(plan_path.read_bytes())["mission"]
    nav = [i["params"][4:7] for i in mission["items"] if i.get("command") == 16]
    return {"mission_id": man["mission_id"], "execution_id": execution_id, "manifest_sha256": man["manifest_sha256"],
            "plan_version": plan_version, "vehicle_id": vehicle_id, "task_id": entry["task_id"],
            "plan_sha256": entry["plan"]["sha256"], "binding": dict(binding), "home": mission["plannedHomePosition"][:2],
            "targets": nav, "target_index": target_index, "waypoint_tolerance_m": waypoint_tolerance_m,
            "plan_path": str(plan_path)}


# -------------------------------------------------------------------------------------------- the assessment
def _field(cls, value=None, *, message=None, t=None, now=None, rule=None, reason=None) -> dict:
    out = {"class": cls, "value": value}
    if message:
        out.update(message=message, received_utc=_utc(t), age_s=round(now - t, 3))
    if rule:
        out["rule"] = rule
    if reason:
        out["reason"] = reason
    return out


def assess(ctx: dict, s: dict, *, now: float, completion_evidence: dict | None = None) -> dict:
    """Classified fields of one task at wall time ``now`` from a frame summary. Pure function."""
    f, b = {}, ctx["binding"]
    names = ROVER_MODES if b["vehicle_class"] == "ArduRover" else COPTER_MODES

    def fresh(key):
        m = s.get(key)
        return m if m and 0 <= now - m["t"] <= MAX_FIELD_AGE_S else None

    hb, last_hb = fresh("heartbeat"), s.get("heartbeat")
    identity_problems = []
    if s["foreign_autopilots"]:
        identity_problems.append(f"FOREIGN_AUTOPILOT_SYSIDS {sorted(s['foreign_autopilots'])} on the bound link")
    if last_hb and last_hb["mav_type"] != admission.MAV_TYPE.get(b["vehicle_class"]):
        identity_problems.append(f"VEHICLE_TYPE_MISMATCH mav_type {last_hb['mav_type']}")
    f["identity"] = _field("OBSERVED" if last_hb and not identity_problems else "UNKNOWN",
                           {"sysid": b["sysid"], "vehicle_class": b["vehicle_class"],
                            "mav_type": last_hb and last_hb["mav_type"], "autopilot": last_hb and last_hb["autopilot"]},
                           message="HEARTBEAT" if last_hb else None, t=last_hb and last_hb["t"], now=now,
                           reason="; ".join(identity_problems) or (None if last_hb else "NO_HEARTBEAT_FROM_BOUND_SYSID"))
    trusted = not identity_problems
    # link and availability: derived from heartbeat currency on the bound SYSID
    if not trusted:
        f["link"] = _field("UNKNOWN", reason="IDENTITY_CONFLICT")
        f["available"] = _field("DERIVED", False, rule="identity conflict on the bound link -> unavailable")
    elif hb:
        f["link"] = _field("DERIVED", "CONNECTED", rule=f"heartbeat from SYSID {b['sysid']} younger than {MAX_FIELD_AGE_S} s")
        f["available"] = _field("DERIVED", True, rule="current heartbeat, matching identity")
    elif s.get("recording_ended"):
        f["link"] = _field("UNKNOWN", "UNKNOWN", reason="RECORDING_ENDED: the executor closed the link; absence is not a loss")
        f["available"] = _field("UNKNOWN", reason="RECORDING_ENDED")
    elif last_hb:
        f["link"] = _field("DERIVED", "DISCONNECTED", rule=f"last heartbeat {round(now - last_hb['t'], 3)} s old > {MAX_FIELD_AGE_S} s")
        f["available"] = _field("DERIVED", False, rule="link lost")
    else:
        f["link"] = _field("UNKNOWN", "UNKNOWN", reason="NO_HEARTBEAT_FROM_BOUND_SYSID")
        f["available"] = _field("UNKNOWN", reason="NO_HEARTBEAT_FROM_BOUND_SYSID")
    fs = s.get("failsafe") if trusted else None
    f["autopilot_failsafe"] = (_field("OBSERVED", {"text": fs["text"], "active": fs["active"], "severity": fs["severity"]},
                                      message="STATUSTEXT", t=fs["t"], now=now) if fs
                               else _field("UNKNOWN", None, reason="NO_FAILSAFE_REPORT_SEEN (absence is not proof of none)"))
    if fs and fs["active"]:
        f["available"] = _field("DERIVED", False, rule=f"autopilot reported '{fs['text']}' and no later clearance on the link")
    ok = trusted and hb is not None
    stale = "IDENTITY_CONFLICT" if not trusted else "STALE_OR_MISSING"
    f["armed"] = _field("OBSERVED", hb["armed"], message="HEARTBEAT", t=hb["t"], now=now) if ok else _field("UNKNOWN", reason=stale)
    f["mode"] = (_field("OBSERVED", names.get(hb["custom_mode"], hb["custom_mode"]), message="HEARTBEAT", t=hb["t"], now=now)
                 if ok else _field("UNKNOWN", reason=stale))
    ld = fresh("landed") if trusted else None
    on_ground = LANDED.get(ld["landed_state"]) if ld else None
    if ld and on_ground is not None:
        f["on_ground"] = _field("OBSERVED", on_ground, message=f"EXTENDED_SYS_STATE {LANDED_NAME.get(ld['landed_state'])}",
                                t=ld["t"], now=now)
    elif ok and b["vehicle_class"] == "ArduRover" and hb["mav_type"] == admission.MAV_TYPE["ArduRover"]:
        on_ground = True                                       # ArduRover reports landed_state UNDEFINED
        f["on_ground"] = _field("DERIVED", True, rule="ground vehicle: current HEARTBEAT with MAV_TYPE 10 (GROUND_ROVER)")
    else:
        f["on_ground"] = _field("UNKNOWN", reason="LANDED_STATE_UNDEFINED" if ld else stale)
    ss = fresh("sys_status") if trusted else None
    f["battery_percent"] = (_field("OBSERVED", float(ss["battery_remaining"]), message="SYS_STATUS.battery_remaining",
                                   t=ss["t"], now=now) if ss and 0 <= ss["battery_remaining"] <= 100
                            else _field("UNKNOWN", reason="BATTERY_NOT_REPORTED" if ss else stale))
    pos = fresh("position") if trusted else None
    f["position"] = (_field("OBSERVED", {"lat": pos["lat"], "lon": pos["lon"], "rel_alt_m": pos["rel_alt_m"]},
                            message="GLOBAL_POSITION_INT", t=pos["t"], now=now) if pos else _field("UNKNOWN", reason=stale))
    if pos and on_ground is True:
        d = _dist_m(pos["lat"], pos["lon"], *ctx["home"])
        f["at_declared_start"] = _field("DERIVED", d < START_TOLERANCE_M,
                                        rule=f"on ground and {d:.2f} m from the plan home (< {START_TOLERANCE_M} m)")
    else:
        f["at_declared_start"] = _field("UNKNOWN", reason="NEEDS_FRESH_POSITION_AND_ON_GROUND")
    ti = ctx.get("target_index")
    if pos and ti is not None and 0 <= ti < len(ctx["targets"]) and ctx.get("waypoint_tolerance_m"):
        lat, lon, alt = ctx["targets"][ti]
        h = _dist_m(pos["lat"], pos["lon"], lat, lon)
        err = h if b["vehicle_class"] == "ArduRover" else math.hypot(h, pos["rel_alt_m"] - (alt or 0.0))
        f["waypoint_error_m"] = _field("DERIVED", round(err, 3), rule=f"distance to navigation item {ti} declared active by the executor")
        f["waypoint_tolerance_m"] = _field("DECLARED", ctx["waypoint_tolerance_m"], rule="executor tolerance of the task context")
    else:
        f["waypoint_error_m"] = _field("UNKNOWN", reason="ACTIVE_TARGET_NOT_DECLARED" if pos else stale)
        f["waypoint_tolerance_m"] = _field("UNKNOWN", reason="ONLY_WITH_A_WAYPOINT_ERROR")
    # completion: only the trusted completion contract confirms; never disarm or position
    comp = {"status": "NOT_CONFIRMED", "errors": ["NO_COMPLETION_REPORT_AT_THIS_INSTANT"], "execution_authorized": False}
    if completion_evidence and now >= completion_evidence["available_from"]:
        comp = completion.assess_copter_execution(Path(ctx["plan_path"]).read_bytes(), completion_evidence["result"],
                                                  mission_id=ctx["mission_id"], vehicle_id=ctx["vehicle_id"],
                                                  execution_id=ctx["execution_id"], data_kind="REAL_SITL",
                                                  evidence_root=completion_evidence["evidence_root"])
    confirmed = comp["status"] == "CONFIRMED_OBSERVATIONS"
    f["completion"] = _field("DERIVED" if confirmed else "UNKNOWN", confirmed, rule="completion.assess_copter_execution "
                             "on the trusted report" if confirmed else None, reason=None if confirmed else ",".join(comp["errors"]))
    # task state: derived, conservative
    if confirmed and trusted and ok and hb["armed"]:
        state, rule = "UNKNOWN", "CONTRADICTION: completion confirmed but the vehicle is armed now"
    elif confirmed and trusted:
        state, rule = "COMPLETED", "trusted completion report confirmed"
    elif not ok:
        state, rule = "UNKNOWN", "no current heartbeat from the bound vehicle"
    elif hb["armed"]:
        state, rule = "RUNNING", "armed on the bound link"
    elif s["arm_observed_at"] is None and on_ground is True and f["at_declared_start"]["value"] is True:
        state, rule = "NOT_STARTED", "never armed since the link opened, on ground at the plan home"
    elif s["arm_observed_at"] is not None:
        state, rule = "UNKNOWN", "disarmed after arming without a confirmed completion report (not inferred as completed)"
    else:
        state, rule = "UNKNOWN", "disarmed but not observed on ground at the plan home"
    f["task_state"] = _field("DERIVED" if state != "UNKNOWN" else "UNKNOWN", state, rule=rule,
                             reason=rule if state == "UNKNOWN" else None)
    return {"fields": f, "completion": comp}


ENGINE_FIELDS = ("task_state", "available", "link", "battery_percent", "on_ground", "armed", "at_declared_start",
                 "waypoint_error_m", "waypoint_tolerance_m")


def snapshot(ctx: dict, s: dict, *, now: float, provenance: str, source: dict, sequence: int,
             completion_evidence: dict | None = None, live_check: dict | None = None) -> dict:
    """The bridge-compatible record. Only non-UNKNOWN fields reach the engine; observed_at is the OLDEST receipt
    among the observed values used (conservative age), or the newest frame when nothing current was observed."""
    a = assess(ctx, s, now=now, completion_evidence=completion_evidence)
    f = a["fields"]
    fields = {k: f[k]["value"] for k in ENGINE_FIELDS if f[k]["class"] != "UNKNOWN"}
    fields["task_state"] = f["task_state"]["value"]
    if f["link"]["class"] == "UNKNOWN":
        fields["link"] = "UNKNOWN"
    if fields["task_state"] == "COMPLETED":
        fields["completion_result"] = {"assessment": a["completion"], "report": completion_evidence["result"].get("completion_report")}
    used = [datetime.fromisoformat(f[k]["received_utc"]).timestamp() for k in ENGINE_FIELDS + ("mode",)
            if f[k]["class"] == "OBSERVED" and "received_utc" in f[k]]
    observed_at = min(used) if used else s["last"]
    evidence = {"schema": SCHEMA, "fields": f, "completion": a["completion"], "observed_at_rule":
                "oldest receipt among the observed values used" if used else "newest frame (nothing current observed)",
                "window": {"first_utc": _utc(s["first"]), "last_utc": _utc(s["last"]), "frames": s["frames"]},
                "instant_utc": _utc(now), "max_field_age_s": MAX_FIELD_AGE_S, "live_check": live_check,
                "commands_sent": 0, "execution_authorized": False}
    return task_snapshot(provenance=provenance, utc=_utc(observed_at), clock_source="TLOG_RECEIPT",
                         mission_id=ctx["mission_id"], execution_id=ctx["execution_id"],
                         manifest_sha256=ctx["manifest_sha256"], vehicle_id=ctx["vehicle_id"], task_id=ctx["task_id"],
                         plan_sha256=ctx["plan_sha256"], sequence=sequence, plan_version=ctx["plan_version"],
                         fields=fields, source=source, evidence=evidence,
                         derived={k: f[k].get("rule") for k in fields if k in f and f[k]["class"] in ("DERIVED", "DECLARED")})


# ------------------------------------------------------------------------------------------------- front ends
def sealed_entry(path: Path) -> dict:
    """The file must be listed with its current hash in the SHA256SUMS of an ancestor evidence folder."""
    path = Path(path).resolve()
    digest = _sha(path)
    for folder in path.parents:
        sums = folder / "SHA256SUMS"
        if sums.exists():
            rel = str(path.relative_to(folder))
            for line in sums.read_text().splitlines():
                h, _, name = line.partition("  ")
                if name.lstrip("./") == rel:
                    if h != digest:
                        raise NotObservable(f"SEAL_MISMATCH {rel}")
                    return {"path": rel, "sha256": digest, "sealed_in": str(sums)}
    raise NotObservable(f"NOT_SEALED {path.name}: recorded SITL evidence must be listed in a SHA256SUMS")


def recorded_completion(run_dir: Path, telemetry_root: Path, vehicle_id: str) -> dict | None:
    """Completion evidence of a recorded run: the vehicle's result and its trusted report root, usable only from the
    coordinator's RESULT decision on (wall clock). The report's own times are adapter-monotonic and not used."""
    run = json.loads((Path(run_dir) / "run.json").read_bytes())
    rec = run["vehicles"].get(vehicle_id) or {}
    at = next((d["at"] for d in run["decisions"] if d["decision"] == "RESULT" and d.get("vehicle_id") == vehicle_id), None)
    if not rec.get("result") or at is None:
        return None
    return {"result": rec["result"], "evidence_root": Path(telemetry_root),
            "available_from": datetime.fromisoformat(at).timestamp()}


def recorded(ctx: dict, tlog: Path, *, at_utc: str, sequence: int, completion_evidence: dict | None = None) -> dict:
    """Historical SITL telemetry cut at ``at_utc``: REPLAY_RECORDED_SITL, never live."""
    src = sealed_entry(tlog)
    frames = list(tlog_frames(tlog))
    t = datetime.fromisoformat(at_utc).timestamp()
    if not frames or t < frames[0][0]:
        raise NotObservable("CUT_BEFORE_RECORDING: a replay cannot observe before its first frame")
    s = read_frames(frames, ctx["binding"]["sysid"], until=t)
    s["recording_ended"] = t > frames[-1][0] + MAX_FIELD_AGE_S
    return snapshot(ctx, s, now=t, provenance="REPLAY_RECORDED_SITL", source={"path": src["path"], "sha256": src["sha256"]},
                    sequence=sequence, completion_evidence=completion_evidence)


def recorded_execution(mission_dir: Path, run_dir: Path, telemetry_root: Path, *, at_utc: str, seq,
                       vehicles: list[str] | None = None) -> list[dict]:
    """One recorded snapshot per manifest vehicle of a sealed REAL_SITL run, at the same instant."""
    run = json.loads((Path(run_dir) / "run.json").read_bytes())
    man = json.loads((Path(mission_dir) / "manifest.json").read_bytes())
    out = []
    for v in man["vehicles"]:
        vid = v["vehicle_id"]
        if vehicles is not None and vid not in vehicles:
            continue
        ctx = task_context(mission_dir, vid, execution_id=run["execution_id"], binding=run["vehicles"][vid]["binding"])
        out.append(recorded(ctx, Path(telemetry_root) / run["execution_id"] / f"{vid}.tlog", at_utc=at_utc,
                            sequence=seq(), completion_evidence=recorded_completion(run_dir, telemetry_root, vid)))
    return out


def fixture(ctx: dict, tlog: Path, *, at_utc: str, sequence: int) -> dict:
    """Hand-built MAVLink frames (tests, examples): SYNTHETIC, whatever the frames say."""
    frames = list(tlog_frames(tlog))
    if not frames:
        raise NotObservable("NO_MAVLINK_FRAMES")
    t = datetime.fromisoformat(at_utc).timestamp()
    return snapshot(ctx, read_frames(frames, ctx["binding"]["sysid"], until=t), now=t, provenance="SYNTHETIC",
                    source={"path": Path(tlog).name, "sha256": _sha(tlog)}, sequence=sequence)


def live(ctx: dict, vehicle, tlog: Path, *, sequence: int, now_utc: datetime | None = None,
         now_monotonic: float | None = None, completion_evidence: dict | None = None) -> dict:
    """LIVE_MAVLINK snapshot of the adapter's bound vehicle (sitl_mavlink_adapter._Vehicle) and the tlog its link is
    writing. Refused unless both describe the SAME heartbeat of the bound SYSID with consistent ages on the wall and
    monotonic clocks: a historical tlog, another vehicle's log or a vehicle object without a link cannot pass."""
    import time
    now_m = time.monotonic() if now_monotonic is None else now_monotonic
    now = (now_utc or datetime.now(timezone.utc)).timestamp()
    tlog = Path(tlog)
    b = ctx["binding"]
    problems = []
    if getattr(vehicle, "vid", None) != ctx["vehicle_id"] or (getattr(vehicle, "binding", None) or {}).get("sysid") != b["sysid"]:
        problems.append("VEHICLE_OBJECT_NOT_BOUND_TO_THIS_TASK")
    if tlog.name != f"{ctx['vehicle_id']}.tlog" or tlog.parent.name != ctx["execution_id"]:
        problems.append("TLOG_NOT_THIS_EXECUTION_LINK_LOG")
    frames = list(tlog_frames(tlog)) if tlog.exists() else []
    s = read_frames(frames, b["sysid"], until=now) if frames else None
    hb = vehicle.hb if getattr(vehicle, "hb", None) is not None else None
    mono_age = now_m - vehicle.last_hb if hb is not None and getattr(vehicle, "last_hb", 0) else None
    wall_age = now - s["heartbeat"]["t"] if s and s.get("heartbeat") else None
    if hb is None or wall_age is None:
        problems.append("NO_HEARTBEAT_ON_LINK_OR_LOG")
    else:
        if hb.get_srcSystem() != b["sysid"] or (hb.custom_mode, hb.base_mode) != (s["heartbeat"]["custom_mode"], s["heartbeat"]["base_mode"]):
            problems.append("LINK_AND_LOG_DISAGREE")
        if mono_age is None or mono_age < 0 or wall_age < -LIVE_CLOCK_SLACK_S or \
                abs(wall_age - mono_age) > LIVE_CLOCK_SLACK_S + LIVE_CLOCK_RATE * max(mono_age, 0):
            problems.append(f"NOT_LIVE: last heartbeat {wall_age:.1f} s old in the log, "
                            f"{'?' if mono_age is None else round(mono_age, 1)} s on the link")
    if problems:
        raise NotObservable("; ".join(problems))
    check = {"monotonic_age_s": round(mono_age, 3), "wall_age_s": round(wall_age, 3),
             "rule": "link object and its tlog show the same heartbeat with consistent ages"}
    return snapshot(ctx, s, now=now, provenance="LIVE_MAVLINK", source={"path": tlog.name, "sha256": _sha(tlog)},
                    sequence=sequence, completion_evidence=completion_evidence, live_check=check)


# ---------------------------------------------------------------------------------- MAVLink fixture writer
def write_fixture_tlog(path: Path, messages: list[tuple[float, int, str, dict]]) -> Path:
    """[(receipt wall time, sysid, kind, fields)] -> pymavlink tlog bytes (MAVLink 1 framing, CRC not computed:
    the reader does not trust CRCs either way; this only feeds tests and examples)."""
    out = bytearray()
    for n, (ts, sysid, kind, v) in enumerate(messages):
        if kind == "HEARTBEAT":
            msgid, p = 0, struct.pack("<IBBBBB", v.get("custom_mode", 0), v.get("mav_type", 2), v.get("autopilot", 3),
                                      (128 if v.get("armed") else 0) | 1, 4, 3)
        elif kind == "SYS_STATUS":
            msgid, p = 1, struct.pack("<IIIHHhHHHHHHb", 0, 0, 0x10000000 if v.get("prearm_healthy", True) else 0, 0,
                                      12600, 0, 0, 0, 0, 0, 0, 0, v.get("battery_remaining", -1))
        elif kind == "GPS_RAW_INT":
            msgid, p = 24, struct.pack("<QiiiHHHHBB", 0, 0, 0, 0, 0, 0, 0, 0, v.get("fix_type", 3), 10)
        elif kind == "GLOBAL_POSITION_INT":
            msgid, p = 33, struct.pack("<IiiiihhhH", 0, round(v["lat"] * 1e7), round(v["lon"] * 1e7), 0,
                                       round(v.get("rel_alt_m", 0.0) * 1000), 0, 0, 0, 0)
        elif kind == "HOME_POSITION":
            msgid, p = 242, struct.pack("<iii", round(v["lat"] * 1e7), round(v["lon"] * 1e7), 0) + bytes(40)
        elif kind == "EXTENDED_SYS_STATE":
            msgid, p = 245, struct.pack("<BB", 0, v["landed_state"])
        elif kind == "STATUSTEXT":
            msgid, p = 253, bytes([v.get("severity", 4)]) + v["text"].encode("ascii")[:50].ljust(50, b"\0")
        else:
            raise ValueError(kind)
        out += struct.pack(">Q", round(ts * 1e6)) + bytes([0xFE, len(p), n & 255, sysid, 1, msgid]) + p + b"\0\0"
    Path(path).write_bytes(bytes(out))
    return Path(path)


def is_snapshot(record: dict) -> bool:
    return record.get("kind") == "VEHICLE_STATE" and record.get("payload", {}).get("profile") == PROFILE and \
        (record["payload"].get("observer") or {}).get("schema") == SCHEMA and not mo.validate(record)


# ------------------------------------------------------------------------------------- engine-facing gate
CRITICAL_FOR_ENGINE = ("task_state", "link", "available")


def input_problems(records: list[dict]) -> list[str]:
    """Why a set of observer snapshots must not be handed to the adaptation engine as a basis for a new plan."""
    problems = []
    for r in records:
        if not is_snapshot(r):
            problems.append(f"NOT_AN_OBSERVER_SNAPSHOT {r.get('event_id')}")
            continue
        f = r["payload"]["observer"]["fields"]
        for k in CRITICAL_FOR_ENGINE:
            if f[k]["class"] == "UNKNOWN" or f[k]["value"] == "UNKNOWN":
                problems.append(f"{r['vehicle_id']}.{k} UNKNOWN: {f[k].get('reason')}")
    return problems


def observe_and_adapt(out: Path, mission_dir: Path, scenario_path: Path, records: list[dict], *, event_id: str,
                      strategy: str = "HIERARCHICAL", now=None) -> dict:
    """Observer snapshots -> existing bridge -> MissionAdaptation. Incomplete or stale input never reaches the
    engine: the answer is INTERVENTION_REQUIRED, recorded, with nothing authorized."""
    from mission_control.supervisor.adaptation_bridge import run_cycle
    out = Path(out)
    problems = input_problems(records)
    if problems:
        out.mkdir(parents=True, exist_ok=False)
        result = {"action": "INTERVENTION_REQUIRED", "reason": "INCOMPLETE_OR_STALE_OBSERVATION", "problems": problems,
                  "engine_called": False, "input_event_ids": [r.get("event_id") for r in records],
                  "execution_authorized": False, "commands_sent": 0}
        (out / "engine-result.json").write_text(json.dumps(result, indent=2, sort_keys=True))
        return result
    return run_cycle(out, mission_dir, scenario_path, records, event_id=event_id, strategy=strategy, now=now) | {"engine_called": True}
