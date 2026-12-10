"""Passive observer of one SITL autopilot (isolated container only). It sends NO heartbeat and NO command: only the
read-only telemetry stream request. Used to record what the autopilot does by itself, e.g. its GCS failsafe after the
supervisor's link is gone.

    python -m mission_control.execution.sitl_observe --port 5770 --sysid 2 --seconds 90 --out /out/observe/<name>
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import sys
import time


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--sysid", type=int, required=True)
    ap.add_argument("--seconds", type=float, default=90)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    if sorted(os.listdir("/sys/class/net")) != ["lo"]:
        print("REFUSED: observer runs only inside the isolated (loopback-only) SITL namespace")
        return 3
    os.environ.setdefault("MAVLINK20", "1")
    from pymavlink import mavutil
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    m = mavutil.mavlink_connection(f"tcp:127.0.0.1:{args.port}", source_system=254, source_component=191)
    m.setup_logfile(str(out / "observer.tlog"))
    events = (out / "observer.jsonl").open("w")
    t0, last_req, last, last_pos = time.monotonic(), 0.0, None, 0.0

    def log(kind, **kw):
        rec = {"t": round(time.monotonic() - t0, 3), "event": kind, **kw}
        events.write(json.dumps(rec) + "\n")
        events.flush()
        print(json.dumps(rec))

    log("START", port=args.port, sysid=args.sysid, sends_heartbeat=False)
    while time.monotonic() - t0 < args.seconds:
        if time.monotonic() - last_req > 5:
            m.mav.request_data_stream_send(args.sysid, 1, 0, 2, 1)       # read-only stream request
            last_req = time.monotonic()
        msg = m.recv_match(blocking=True, timeout=1)
        if msg is None or msg.get_srcSystem() != args.sysid:
            continue
        ty = msg.get_type()
        if ty == "HEARTBEAT" and msg.get_srcComponent() == 1:
            state = (msg.custom_mode, bool(msg.base_mode & 128))
            if state != last:
                log("MODE", custom_mode=msg.custom_mode, armed=state[1])
                last = state
        elif ty == "STATUSTEXT":
            log("STATUSTEXT", text=msg.text)
        elif ty == "GLOBAL_POSITION_INT" and time.monotonic() - last_pos >= 1.0:
            last_pos = time.monotonic()
            log("POS", lat=msg.lat / 1e7, lon=msg.lon / 1e7, alt=msg.relative_alt / 1000.0,
                speed=round(math.hypot(msg.vx, msg.vy) / 100.0, 2))
    log("END", final_mode=last)
    events.close()
    m.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
