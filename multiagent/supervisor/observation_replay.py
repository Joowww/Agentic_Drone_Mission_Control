"""Paced replay of a sealed multi-vehicle REAL_SITL execution into SafeFlight's ``observation.json``.

It is a driver of what already exists, not another observer:

* integrity: ``task_observer.sealed_entry`` on every file it reads, cross-checked with the hashes the run itself
  recorded (``run.json``);
* link layer and fields: one ``live_observation.LinkObserver`` per vehicle, fed with ``TlogReplay`` frames;
* task state: ``task_observer`` through ``live_observation.observe`` (a landing or a disarm never completes a task:
  only the coordinator's RESULT with the trusted completion report does);
* view and file: ``live_observation.safeflight_view`` / ``publish_view`` (``tfg.safeflight-observation/1`` inside
  ``safeflight.supervisor-view/2``, same atomic replacement and permissions as ``current.json``);
* optional mission document: ``safeflight_mission.export`` + ``safeflight_exchange.publish`` (``current.json``,
  ``tfg.safeflight-exchange/1``), published once and never touched by the observation ticks.

Two clocks (contract ``docs/contracts/live-observation-v1.md`` §10):

* event time: when the recorded frame was received during the original run (tlog receipt time, UTC);
* publication time: when this process publishes the observation of that instant. With ``--clock replay`` (default)
  the view timestamps are publication instants, ``replay_origin + (event - event_origin) / speed``, and every
  original instant is kept in ``observation.replay_clock``; with ``--clock event`` the view keeps the original
  instants (SafeFlight then shows them as stale: they are two days old).

Receive-only by construction: it reads files and writes the exchange directory. It opens no socket, imports no
MAVLink connection and has no path to approvals, holds or the executor.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import signal
import struct
import sys
import threading
import time

from multiagent.supervisor import live_observation as lo
from multiagent.supervisor import safeflight_exchange as sx
from multiagent.supervisor import safeflight_mission as sm
from multiagent.supervisor import task_observer as to
from multiagent.supervisor.observation_adapter import Sequencer

NotObservable = to.NotObservable
COPTER_TYPES = {2, 3, 4, 13, 14, 15}                     # quad, coaxial, heli, hexa, octo, tri
ROVER_TYPES = {10, 11}                                    # ground rover, surface boat
RUN_WINDOW_SLACK_S = 5.0                                  # recording vs RUN_START/RUN_END decisions
MIN_INTERVAL_S, MAX_INTERVAL_S = 0.2, 4.0                 # publication period; SafeFlight marks stale after 5 s
DEFAULT_INTERVAL_S = 1.0
TAIL_S = lo.MAX_FIELD_AGE_S + 1.0                         # observe past the last frame until it is reported stale


class RecordingRefused(NotObservable):
    """The recording cannot be replayed: altered, unsealed, inconsistent or naming an unknown vehicle."""


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


# ------------------------------------------------------------------------------------------- verification
def find_run(flight_dir: Path, execution_id: str) -> Path:
    runs = sorted((Path(flight_dir) / "runs").glob(f"*__{execution_id}"))
    if len(runs) != 1:
        raise RecordingRefused(f"RUN_NOT_FOUND {execution_id}: {len(runs)} run directories")
    return runs[0]


def verify_recording(mission_dir: Path, run_dir: Path, telemetry_root: Path) -> dict:
    """Every check before a single frame is replayed. Any failure refuses the whole replay (nothing is published).

    Returns the vehicles with their bindings, sealed tlogs and recorded time ranges, and the list of checks done."""
    checks = []
    run_dir, mission_dir, telemetry_root = Path(run_dir), Path(mission_dir), Path(telemetry_root)

    def need(ok, code, detail=""):
        if not ok:
            raise RecordingRefused(f"{code}{': ' + detail if detail else ''}")
        checks.append(code)

    try:
        run_seal = to.sealed_entry(run_dir / "run.json")
    except NotObservable as exc:
        raise RecordingRefused(f"RUN_NOT_SEALED: {exc}") from None
    checks.append("RUN_SEALED")
    run = json.loads((run_dir / "run.json").read_bytes())
    man = json.loads((mission_dir / "manifest.json").read_bytes())
    exe = run.get("execution_id")
    need(run.get("data_kind") == "REAL_SITL", "RUN_IS_REAL_SITL", str(run.get("data_kind")))
    need(run.get("mission_id") == man.get("mission_id"), "MISSION_MATCHES_RUN")
    vehicles_run, vehicles_man = set(run.get("vehicles", {})), [v["vehicle_id"] for v in man.get("vehicles", [])]
    need(vehicles_run == set(vehicles_man) and len(vehicles_man) == len(set(vehicles_man)),
         "VEHICLES_MATCH_MANIFEST", f"run {sorted(vehicles_run)} manifest {vehicles_man}")
    sysids = [run["vehicles"][v]["binding"]["sysid"] for v in vehicles_man]
    need(len(set(sysids)) == len(sysids), "SYSIDS_UNIQUE", str(sysids))
    decisions = {d["decision"]: datetime.fromisoformat(d["at"]).timestamp() for d in run.get("decisions", [])
                 if d.get("decision") in ("RUN_START", "RUN_END")}
    need({"RUN_START", "RUN_END"} <= set(decisions), "RUN_WINDOW_RECORDED")
    tel = telemetry_root / exe
    known = {f"{v}.{k}" for v in vehicles_man for k in ("tlog", "events.jsonl", "completion.json")}
    extra = sorted(p.name for p in tel.iterdir() if p.is_file() and p.name not in known)
    need(not extra, "NO_UNBOUND_RECORDING", str(extra))
    out = {}
    for vid in vehicles_man:
        entry, binding = run["vehicles"][vid], run["vehicles"][vid]["binding"]
        cls = binding["vehicle_class"]
        need(cls in ("ArduCopter", "ArduRover"), f"{vid}:VEHICLE_CLASS", cls)
        plan = next(v for v in man["vehicles"] if v["vehicle_id"] == vid)["plan"]["sha256"]
        need(entry.get("plan_sha256") == plan, f"{vid}:PLAN_MATCHES_MANIFEST")
        tlog = tel / f"{vid}.tlog"
        src = lo.TlogReplay(tlog)
        need(src.source_class == "REPLAY", f"{vid}:TLOG_SEALED", src.reason)
        need(src.entry["sha256"] == entry.get("evidence_sha256", {}).get(f"{vid}.tlog"), f"{vid}:TLOG_MATCHES_RUN")
        report = (entry.get("result") or {}).get("completion_report")
        if report:
            path = telemetry_root / report["path"]
            try:
                sealed = to.sealed_entry(path)
            except NotObservable as exc:
                raise RecordingRefused(f"{vid}:COMPLETION_NOT_SEALED: {exc}") from None
            need(sealed["sha256"] == report["sha256"], f"{vid}:COMPLETION_MATCHES_RUN")
        records = list(src)
        need(records, f"{vid}:TLOG_NOT_EMPTY")
        crc_bad, foreign, types = 0, set(), set()
        for _w, _m, data in records:
            frames, _junk = lo.split_frames(data)
            for f in frames:
                crc_bad += f["crc_ok"] is False
                if f["msgid"] == 0 and f["payload"].ljust(9, b"\0")[5] == 3:        # an autopilot heartbeat
                    if f["sysid"] != binding["sysid"]:
                        foreign.add(f["sysid"])
                    else:
                        types.add(f["payload"].ljust(9, b"\0")[4])
        need(crc_bad == 0, f"{vid}:CRC_VALID", f"{crc_bad} frames")
        need(not foreign, f"{vid}:NO_UNKNOWN_AUTOPILOT", f"SYSID {sorted(foreign)}")
        expected = COPTER_TYPES if cls == "ArduCopter" else ROVER_TYPES
        need(types and types <= expected, f"{vid}:MAV_TYPE_MATCHES_CLASS", f"{sorted(types)} for {cls}")
        walls = [w for w, _m, _d in records]
        first, last = min(walls), max(walls)
        need(decisions["RUN_START"] - RUN_WINDOW_SLACK_S <= first and last <= decisions["RUN_END"] + RUN_WINDOW_SLACK_S,
             f"{vid}:RECORDING_INSIDE_RUN", f"{_iso(first)}..{_iso(last)}")
        out[vid] = {"binding": dict(binding), "tlog": tlog, "sha256": src.entry["sha256"], "first": first,
                    "last": last, "frames": len(records),
                    "backsteps": sum(1 for a, b in zip(walls, walls[1:]) if b < a)}
    return {"execution_id": exe, "mission_id": run["mission_id"], "run_sha256": run_seal["sha256"],
            "vehicles": out, "checks": checks}


# ------------------------------------------------------------------------------------------------- player
@dataclass
class _Vehicle:
    vid: str
    records: list
    observer: lo.LinkObserver
    context: dict
    completion: dict | None
    last: float
    cursor: int = 0


@dataclass
class Player:
    """Deterministic in event time: the views depend only on the recording, the window, the step and (with the
    replay clock) on ``speed`` and the replay origin; never on how long a tick actually took."""
    mission_dir: Path
    run_dir: Path
    telemetry_root: Path
    speed: float = 1.0
    interval: float = DEFAULT_INTERVAL_S
    clock_mode: str = "replay"
    start_offset: float = 0.0
    end_offset: float | None = None
    aliases: dict | None = None
    recording: dict = field(init=False)

    def __post_init__(self):
        if self.clock_mode not in ("replay", "event"):
            raise ValueError("clock_mode: replay | event")
        if not (MIN_INTERVAL_S <= self.interval <= MAX_INTERVAL_S):
            raise ValueError(f"interval must be within [{MIN_INTERVAL_S}, {MAX_INTERVAL_S}] s")
        if self.speed == 0 and self.clock_mode == "replay":
            raise ValueError("speed 0 (no pacing) only with the event clock: replay instants need a speed")
        if not (0 <= self.speed <= lo.MAX_REPLAY_SPEED) or math.isnan(self.speed):
            raise ValueError(f"speed must be within (0, {lo.MAX_REPLAY_SPEED}]")
        self.recording = verify_recording(self.mission_dir, self.run_dir, self.telemetry_root)
        exe = self.recording["execution_id"]
        self.vehicles = []
        for vid, v in self.recording["vehicles"].items():
            src = lo.TlogReplay(v["tlog"])
            obs = lo.LinkObserver({vid: v["binding"]}, source_class=src.source_class, source_ref=src.ref(),
                                  reason=src.reason)
            self.vehicles.append(_Vehicle(
                vid, list(src), obs,
                to.task_context(self.mission_dir, vid, execution_id=exe, binding=v["binding"]),
                to.recorded_completion(self.run_dir, self.telemetry_root, vid), v["last"]))
        begin = max(v["first"] for v in self.recording["vehicles"].values())     # every vehicle has a frame
        end = max(v["last"] for v in self.recording["vehicles"].values()) + TAIL_S
        self.event_origin = begin + self.start_offset
        self.event_end = end if self.end_offset is None else min(end, begin + self.end_offset)
        if not self.event_origin < self.event_end:
            raise ValueError("empty window: start offset after the end")
        self.step = self.interval * (self.speed or 1.0)          # event seconds between publications
        self.seq = Sequencer()
        self._last_t = None

    def ticks(self) -> list[float]:
        n = int(math.floor((self.event_end - self.event_origin) / self.step + 1e-9))
        out = [round((self.event_origin + k * self.step) * 1e6) / 1e6 for k in range(n + 1)]
        if out[-1] < self.event_end - 1e-6:
            out.append(round(self.event_end * 1e6) / 1e6)
        return out

    def observe_at(self, t: float) -> dict:
        """Records of every vehicle at event instant ``t`` (instants must not go backwards)."""
        if self._last_t is not None and t < self._last_t:
            raise ValueError("event time cannot go backwards in one replay")
        self._last_t = t
        out = {"records": [], "status": {}}
        for v in self.vehicles:
            while v.cursor < len(v.records) and v.records[v.cursor][0] <= t:
                wall, mono, frame = v.records[v.cursor]
                v.observer.ingest(wall, mono, frame)
                v.cursor += 1
            r = lo.observe(v.observer, now=t, sequence=self.seq, contexts={v.vid: v.context},
                           completion={v.vid: v.completion} if v.completion else None,
                           recording_ended=t > v.last + lo.MAX_FIELD_AGE_S)
            out["records"] += r["records"]
            out["status"].update(r["status"])
        return out

    def session_id(self, replay_origin: float | None) -> str:
        base = f"REPLAY-{self.recording['execution_id']}"
        if replay_origin is None:
            return base
        return f"{base}-{datetime.fromtimestamp(replay_origin, timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"

    def view_at(self, t: float, *, replay_origin: float | None) -> dict:
        r = self.observe_at(t)
        view = lo.safeflight_view(r["records"], session_id=self.session_id(replay_origin), aliases=self.aliases,
                                  as_of=t)
        if self.clock_mode == "replay":
            view = lo.rebase_view(view, event_origin=self.event_origin, replay_origin=replay_origin, speed=self.speed)
        return view


def _atomic_json(path: Path, doc: dict) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "x") as fh:
        fh.write(json.dumps(doc, indent=2, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def play(player: Player, exchange_dir, *, access: str | None = None, stop: threading.Event | None = None,
         clock=time.time, on_publish=None, mission_snapshot: dict | None = None) -> dict:
    """Publish one view per tick. Between ticks the process sleeps on ``stop`` (no busy loop); setting it ends the
    replay after the current publication, which is an atomic replacement: no partial file is ever left."""
    stop = stop or threading.Event()
    directory = sx.exchange_dir(exchange_dir)
    report = {"status": "RUNNING", "execution_id": player.recording["execution_id"], "clock": player.clock_mode,
              "speed": player.speed, "interval_s": player.interval, "event_step_s": player.step,
              "event_origin_utc": _iso(player.event_origin), "event_end_utc": _iso(player.event_end),
              "published": 0, "unchanged": 0, "not_published": [], "commands_sent": 0,
              "recording_checks": player.recording["checks"],
              "vehicles": {vid: {"sysid": v["binding"]["sysid"], "vehicle_class": v["binding"]["vehicle_class"],
                                 "tlog_sha256": v["sha256"], "frames": v["frames"], "first_utc": _iso(v["first"]),
                                 "last_utc": _iso(v["last"])} for vid, v in player.recording["vehicles"].items()}}
    if mission_snapshot is not None:
        report["mission_document"] = sx.publish(directory, mission_snapshot, access=access)
    replay_origin = round(clock() * 1e6) / 1e6 if player.clock_mode == "replay" else None
    report["replay_origin_utc"] = replay_origin and _iso(replay_origin)
    report["session_run_id"] = f"OBS-{player.session_id(replay_origin)}"
    states = {}
    for t in player.ticks():
        if player.speed:
            due = (lo.replay_time(t, event_origin=player.event_origin, replay_origin=replay_origin, speed=player.speed)
                   if replay_origin is not None else None)
            delay = due - clock() if due is not None else 0.0
            if delay > 0 and stop.wait(delay):
                break
            if due is None and t > player.event_origin and stop.wait(player.interval):
                break
        if stop.is_set():
            break
        try:
            view = player.view_at(t, replay_origin=replay_origin)
            res = lo.publish_view(directory, view, access=access)
        except NotObservable as exc:
            report["not_published"].append({"event_utc": _iso(t), "reason": str(exc)[:200]})
            if str(exc).startswith("OLDER_THAN_PUBLISHED"):
                report["status"] = "REFUSED_OLDER_THAN_PUBLISHED"
                return report
            continue
        if res["status"] == "UNCHANGED":
            report["unchanged"] += 1
        else:
            report["published"] += 1
            report["last_published"] = {k: res[k] for k in ("timestamp", "content_sha256")}
        states = {e["vehicle_id"]: e["task_state"]["value"] for e in view["observation"]["vehicles"]}
        if on_publish:
            on_publish(t, view, res)
    report["status"] = "STOPPED" if stop.is_set() else "FINISHED"
    report["final_states"] = states
    return report


# ---------------------------------------------------------------------- relation of the two documents
RELATION = "tfg.safeflight-document-relation/1"


def relate(current: dict, observation: dict) -> dict:
    """How the mission document (current.json) and the observation (observation.json) relate, vehicle by vehicle.

    Both documents must already have passed their readers. They answer different questions: the mission record says
    what the verified run recorded; the observation says what the link showed, and accredits COMPLETED only from the
    coordinator's RESULT with a trusted completion report. So "record COMPLETED, observation not" is an expected
    difference with an explanation (RECORD_ONLY), never a contradiction; "observation COMPLETED, record not" is one."""
    m, ext = current["mission"], observation["observation"]
    out = {"schema": RELATION, "mission_id": m["mission_id"], "execution_id": m["execution_id"],
           "observation_source_class": ext["source_class"], "observation_live": ext["live"],
           "observation_event_utc": (ext.get("replay_clock") or {}).get("event_utc", observation["timestamp"]),
           "mission_record_content": current["exchange"]["content"], "vehicles": {}}
    if (m["mission_id"], m["execution_id"]) != (ext["mission_id"], ext["execution_id"]):
        out["status"] = "UNRELATED"
        out["reason"] = "different mission or execution: show them apart, never joined"
        return out
    observed = {e["vehicle_id"]: (e, item) for e, item in zip(ext["vehicles"], observation["vehicles"])}
    problems = []
    for rv in m["vehicles"]:
        vid = rv["source_vehicle_id"]
        rec = {"vehicle_id": vid, "view_id": rv["vehicle_id"], "sysid": rv["sysid"],
               "mission_record": {"state": rv["state"], "basis": rv.get("state_basis", [])}}
        if vid not in observed:
            rec.update(relation="NOT_OBSERVED", explanation="no observation of this vehicle at this instant")
            out["vehicles"][vid] = rec
            continue
        e, item = observed[vid]
        if e["sysid"] != rv["sysid"] or (item.get("plan") or {}).get("sha256") != rv["plan"]["sha256"] \
                or e["view_id"] != rv["vehicle_id"]:
            problems.append(vid)
            rec.update(relation="IDENTITY_MISMATCH", explanation="SYSID, view id or plan differ between the documents")
            out["vehicles"][vid] = rec
            continue
        ts_ = e["task_state"]
        rec["observation"] = {"state": ts_["value"], "class": ts_["class"], "rule": ts_["rule"]}
        record_done, observed_done = rv["state"] == "COMPLETED", ts_["value"] == "COMPLETED"
        if observed_done and not record_done:
            problems.append(vid)
            rec.update(relation="CONTRADICTION",
                       explanation="the observation accredits a completion the verified record does not have")
        elif observed_done:
            rec.update(relation="AGREE", explanation="both accredit the completion")
        elif record_done:
            rec.update(relation="RECORD_ONLY",
                       explanation="the verified run record says COMPLETED; the observation does not accredit it "
                                   f"({ts_['rule']}): it needs the coordinator RESULT with a trusted completion "
                                   "report, or the observed instant is earlier")
        else:
            rec.update(relation="NO_COMPLETION_CLAIM", explanation="neither document claims a completion")
        out["vehicles"][vid] = rec
    out["status"] = "INCONSISTENT" if problems else "RELATED"
    if problems:
        out["reason"] = f"identity or completion disagreement for {sorted(problems)}"
    return out


# -------------------------------------------------------------------------------------------- diagnosis
SAFEFLIGHT_STALE_S = 5.0


def inspect(directory, *, now: float | None = None) -> dict:
    """Read both exchange files as SafeFlight must (size, hash, schema, labels, age) and report what it would show.
    Read-only: it changes nothing in the directory."""
    directory = sx.exchange_dir(directory)
    now = time.time() if now is None else now
    st = directory.stat()
    out = {"directory": str(directory), "directory_mode": oct(st.st_mode & 0o777),
           "directory_writable_by_others": bool(st.st_mode & 0o002),
           "leftover_temporary_files": sorted(p.name for p in directory.glob(".*.tmp")), "files": {}}
    readers = {sx.CURRENT: lambda b: sx.parse(b)[0], lo.OBSERVATION_FILE: lo.parse_view}
    for name, reader in readers.items():
        path = directory / name
        if not path.exists():
            out["files"][name] = {"status": "ABSENT"}
            continue
        data, fst = path.read_bytes(), path.stat()
        info = {"bytes": len(data), "max_bytes": sx.MAX_BYTES, "file_sha256": lo._sha_bytes(data),
                "mode": oct(fst.st_mode & 0o777), "seconds_since_written": round(now - fst.st_mtime, 3)}
        try:
            doc = reader(data)
        except (NotObservable, sx.ExchangeRejected) as exc:
            info.update(status="REJECTED", reason=str(exc)[:300])
        else:
            age = now - sm._when(doc["timestamp"]).timestamp()
            info.update(status="VALID", content=doc["exchange"]["content"], run_id=doc["run_id"],
                        timestamp=doc["timestamp"], content_sha256=doc["exchange"]["content_sha256"],
                        age_s=round(age, 3), states={v["vehicle_id"]: v["state"] for v in doc["vehicles"]})
            if name == lo.OBSERVATION_FILE:
                ext = doc["observation"]
                info.update(source_class=ext["source_class"], live=ext["live"],
                            shown_as_stale_by_safeflight=age > SAFEFLIGHT_STALE_S,
                            event_utc=(ext.get("replay_clock") or {}).get("event_utc", doc["timestamp"]),
                            replay_speed=(ext.get("replay_clock") or {}).get("speed"))
        out["files"][name] = info
    out["status"] = "REJECTED" if any(f.get("status") == "REJECTED" for f in out["files"].values()) else "OK"
    if all(out["files"][n].get("status") == "VALID" for n in readers):
        out["relation"] = relate(sx.parse((directory / sx.CURRENT).read_bytes())[0],
                                 lo.parse_view((directory / lo.OBSERVATION_FILE).read_bytes()))
    return out


# ---------------------------------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m multiagent.supervisor.observation_replay")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, text in (("verify", "check a sealed execution before replaying it (publishes nothing)"),
                       ("play", "replay a sealed execution into <exchange dir>/observation.json, paced")):
        c = sub.add_parser(name, help=text)
        c.add_argument("--flight", required=True, help="sealed evidence folder (SHA256SUMS, runs/, telemetry/)")
        c.add_argument("--execution", required=True, help="execution id, e.g. EXE-240672bc97e8")
        c.add_argument("--mission", required=True, help="mission directory (manifest.json, plans/)")
        if name == "play":
            c.add_argument("--exchange-dir", help=f"existing directory SafeFlight reads (or {sx.ENV})")
            c.add_argument("--speed", type=float, default=1.0, help="event seconds per wall second (0.5 = half speed)")
            c.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_S,
                           help=f"wall seconds between publications [{MIN_INTERVAL_S}, {MAX_INTERVAL_S}]")
            c.add_argument("--clock", choices=("replay", "event"), default="replay")
            c.add_argument("--from", dest="start", type=float, default=0.0, help="start offset in event seconds")
            c.add_argument("--to", dest="end", type=float, help="end offset in event seconds")
            c.add_argument("--with-mission", action="store_true",
                           help="also publish the historical mission document once as current.json")
            c.add_argument("--file-access", choices=sorted(sx.FILE_ACCESS))
            c.add_argument("--report", help="new file for the final report (written atomically)")
    ins = sub.add_parser("inspect", help="diagnose an exchange directory as SafeFlight reads it (read-only)")
    ins.add_argument("--exchange-dir", help=f"the directory (or {sx.ENV})")
    a = p.parse_args(argv)
    if a.cmd == "inspect":
        r = inspect(a.exchange_dir)
        print(json.dumps(r, indent=2))
        return 0 if r["status"] == "OK" else 1
    flight = Path(a.flight)
    run_dir = find_run(flight, a.execution)
    try:
        if a.cmd == "verify":
            rec = verify_recording(Path(a.mission), run_dir, flight / "telemetry")
            print(json.dumps({"status": "VERIFIED", "execution_id": rec["execution_id"], "checks": len(rec["checks"]),
                              "vehicles": {k: {"sysid": v["binding"]["sysid"], "frames": v["frames"],
                                               "first_utc": _iso(v["first"]), "last_utc": _iso(v["last"])}
                                           for k, v in rec["vehicles"].items()}}, indent=2))
            return 0
        report_path = Path(a.report) if a.report else None
        if report_path and report_path.exists():
            raise SystemExit(f"--report {report_path} exists: a report is never overwritten")
        player = Player(Path(a.mission), run_dir, flight / "telemetry", speed=a.speed, interval=a.interval,
                        clock_mode=a.clock, start_offset=a.start, end_offset=a.end)
        mission = None
        if a.with_mission:
            mission = sm.export(Path(a.mission), execution_id=a.execution, approvals=flight / "approvals",
                                run_dir=run_dir, telemetry=flight / "telemetry" / a.execution)
            if sx.sealed_content(sx.seal(mission)) != "HISTORICAL_RECORD":
                raise sm.ExportRefused("MISSION_RECORD_NOT_VERIFIED: current.json would not be a verified record")
    except (NotObservable, ValueError, sm.ExportRefused) as exc:
        print(json.dumps({"status": "REFUSED", "reason": str(exc)[:400]}, indent=2))
        return 2
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    def progress(t, view, res):
        states = " ".join(f"{e['vehicle_id']}={e['task_state']['value']}" for e in view["observation"]["vehicles"])
        print(f"{res['status']:<9} event {_iso(t)[11:23]}  {states}", flush=True)

    report = play(player, a.exchange_dir, access=a.file_access, stop=stop, on_publish=progress,
                  mission_snapshot=mission)
    if report_path:
        _atomic_json(report_path, report)
    print(json.dumps({k: report[k] for k in ("status", "published", "unchanged", "session_run_id",
                                             "final_states") if k in report}, indent=2))
    return 0 if report["status"] in ("FINISHED", "STOPPED") else 3


if __name__ == "__main__":
    sys.exit(main())
