"""Build the observation-view fixtures for the SafeFlight side (tests/contract_fixtures/safeflight_observation_v1).

    .venv/bin/python -m experiments.safeflight_observation_fixtures.build

Deterministic: rebuilding reproduces every file byte for byte.
  replay_real_sitl/observation.json      the sealed REAL_SITL flight EXE-240672bc97e8 re-read through the link layer
                                         at 14:44:10Z (drones flying, rover not started): REPLAY_OBSERVATION
  synthetic_two_drones/observation.json  hand-built frames of two drones: SYNTHETIC_OBSERVATION
  replay_paced_three_vehicles/observation.json
                                         the same flight through the paced multi-vehicle replay
                                         (observation_replay) at event 14:44:45.585Z (drones COMPLETED, rover RUNNING),
                                         on the replay publication clock with a fixed origin (2027-01-15T09:00:00Z)
  rejected/*.json                        what the reader must refuse
  paired/<instant>/{current.json, observation.json, relation.json}
                                         the two documents SafeFlight reads side by side (the verified mission record
                                         and the paced replay at that instant) and the reference relation of both
                                         (observation_replay.relate): in_flight (drones RUNNING, record COMPLETED),
                                         end_of_replay (drones AGREE, rover RECORD_ONLY)
There is no LIVE fixture: a live observation exists only while frames arrive (tests/test_live_observation.py receives
them on a loopback socket). Nothing is executed or sent.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "tests/contract_fixtures/safeflight_observation_v1"
T0 = 1_800_000_000.0
PACED_ORIGIN = 1_800_003_600.0                           # 2027-01-15T09:00:00Z


def build() -> dict[str, bytes]:
    from multiagent.supervisor import live_observation as lo
    from multiagent.supervisor import safeflight_exchange as sx
    from multiagent.supervisor import task_observer as to
    from multiagent.supervisor.observation_adapter import Sequencer
    from tests import test_safeflight_mission_snapshot as base

    tel = base.FLIGHT / "telemetry"
    files, index = {}, {}
    r = lo.replay_execution(base.MISSION, base.RUN, tel, at_utc="2026-11-28T14:44:10+00:00", seq=Sequencer())
    replay = lo.seal_view(lo.safeflight_view(r["records"], session_id="REPLAY-EXE-240672bc97e8"))
    files["replay_real_sitl/observation.json"] = sx.document_bytes(replay)
    index["replay_real_sitl/observation.json"] = {"reader": "ACCEPT", "source_class": "REPLAY"}

    from multiagent.supervisor import observation_replay as orp
    player = orp.Player(base.MISSION, base.RUN, tel, speed=1.0, interval=1.0, clock_mode="replay")
    paced = lo.seal_view(player.view_at(player.event_origin + 96.0, replay_origin=PACED_ORIGIN))
    files["replay_paced_three_vehicles/observation.json"] = sx.document_bytes(paced)
    index["replay_paced_three_vehicles/observation.json"] = {"reader": "ACCEPT", "source_class": "REPLAY",
                                                             "replay_clock": True}

    current = (ROOT / "tests/contract_fixtures/safeflight_mission_v1/exchange/completed/current.json").read_bytes()
    pairs = {}
    for name, t in (("in_flight", player.event_origin + 60.0), ("end_of_replay", player.ticks()[-1])):
        fresh = orp.Player(base.MISSION, base.RUN, tel, speed=1.0, interval=1.0, clock_mode="replay")
        obs_doc = lo.seal_view(fresh.view_at(t, replay_origin=PACED_ORIGIN))
        files[f"paired/{name}/current.json"] = current
        files[f"paired/{name}/observation.json"] = sx.document_bytes(obs_doc)
        relation = orp.relate(sx.parse(current)[0], obs_doc)
        files[f"paired/{name}/relation.json"] = (json.dumps(relation, indent=2, sort_keys=True) + "\n").encode()
        pairs[f"paired/{name}"] = {"status": relation["status"],
                                   "relations": {k: v["relation"] for k, v in relation["vehicles"].items()}}

    seq = {}

    def rx(t, kind, sysid, **v):
        n = seq.get(sysid, 0)
        seq[sysid] = n + 1
        msgid, p = lo.payload_for(kind, **v)
        return t, lo.encode(msgid, p, sysid=sysid, seq=n)
    frames = []
    for sysid, lon, armed in ((1, 149.16507217, False), (2, 149.16540263, True)):
        frames += [rx(T0, "HEARTBEAT", sysid, armed=armed, custom_mode=4),
                   rx(T0, "GLOBAL_POSITION_INT", sysid, boot_s=50, lat=-35.36339685, lon=lon, alt_msl_m=584 + 6 * armed,
                      rel_alt_m=6.0 * armed, vn=1.5 * armed, hdg_cdeg=0),
                   rx(T0, "ATTITUDE", sysid, boot_s=50, yaw=0.0),
                   rx(T0, "EXTENDED_SYS_STATE", sysid, landed_state=2 if armed else 1),
                   rx(T0, "SYS_STATUS", sysid, battery_remaining=90)]
    feed = lo.SyntheticFeed(frames, name="synthetic-two-drones")
    bindings = {"drone_01": {"sysid": 1, "vehicle_class": "ArduCopter"},
                "drone_02": {"sysid": 2, "vehicle_class": "ArduCopter"}}
    obs = lo.LinkObserver(bindings, source_class=feed.source_class, source_ref=feed.ref(), reason=feed.reason)
    for w, m, f in feed:
        obs.ingest(w, m, f)
    ctx = {vid: to.task_context(base.MISSION, vid, execution_id="EXE-0123456789ab", binding=b) for vid, b in bindings.items()}
    syn = lo.observe(obs, now=T0 + 0.5, sequence=Sequencer(), contexts=ctx)
    files["synthetic_two_drones/observation.json"] = sx.document_bytes(
        lo.seal_view(lo.safeflight_view(syn["records"], session_id="SYNTHETIC-two-drones")))
    index["synthetic_two_drones/observation.json"] = {"reader": "ACCEPT", "source_class": "SYNTHETIC"}

    def resealed(doc):
        doc["exchange"]["content_sha256"] = hashlib.sha256(sx.canonical(doc)).hexdigest()
        return sx.document_bytes(doc)
    mission = copy.deepcopy(replay)
    mission["mission"] = {"schema": "tfg.safeflight-mission/1"}
    edited = copy.deepcopy(replay)
    edited["vehicles"][0]["position"]["lat"] = -35.0
    approved = copy.deepcopy(replay)
    approved["vehicles"][0]["state"] = "APPROVED"
    shifted = copy.deepcopy(paced)
    shifted["vehicles"][2]["timestamp"] = shifted["timestamp"]          # rover claims a later event than recorded
    for name, data, reason in (
            ("rejected/claims_mission_record.json", resealed(mission), "CARRIES_A_MISSION_RECORD"),
            ("rejected/edited_without_new_hash.json", sx.document_bytes(edited), "CONTENT_HASH_MISMATCH"),
            ("rejected/state_approved.json", resealed(approved), "STATE"),
            ("rejected/historical_current_json.json",
             (ROOT / "tests/contract_fixtures/safeflight_mission_v1/exchange/completed/current.json").read_bytes(),
             "OBSERVATION_EXCHANGE_SCHEMA"),
            ("rejected/replay_clock_inconsistent.json", resealed(shifted), "REPLAY_CLOCK")):
        files[name] = data
        index[name] = {"reader": "REJECT", "reason": reason}
    files["index.json"] = (json.dumps({
        "schema": "tfg.safeflight-observation-fixtures/1", "contract": "docs/contracts/live-observation-v1.md",
        "builder": "experiments/safeflight_observation_fixtures/build.py", "fixtures": index, "pairs": pairs},
        indent=2, sort_keys=True) + "\n").encode()
    files["SHA256SUMS"] = ("\n".join(f"{hashlib.sha256(d).hexdigest()}  {n}" for n, d in sorted(files.items())) + "\n").encode()
    return files


def main() -> None:
    for name, data in build().items():
        (OUT / name).parent.mkdir(parents=True, exist_ok=True)
        (OUT / name).write_bytes(data)
    print(f"{OUT}")


if __name__ == "__main__":
    main()
