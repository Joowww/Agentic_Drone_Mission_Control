# Recorded native SITL mission dossier

Mission `SUP-20261127T190007Z-6ce40de7ee`, execution `EXE-0c16b23d00c1`. POSTHOC analysis. Native ArduPilot SITL, not Gazebo. Deterministic planning, no new model inference.

| Vehicle | SYSID | Recorded status | Samples | Peak horizontal m/s | Plan m/s | Final armed | Released |
|---|---:|---|---:|---:|---:|---|---|
| drone_01 | 1 | COMPLETED | 386 | 3.4386189088062666 | 3.333 | False | True |
| drone_02 | 2 | COMPLETED | 401 | 2.8321370023358683 | 2.778 | False | True |
| rover_01 | 3 | COMPLETED | 361 | 0.4936598018878993 | 0.5 | False | True |

Rover dispatched after both drone results: True.
Replay status: REPLAY_FINISHED.

- Peak speeds must be compared separately with nominal plan speed and the recorded adapter tolerance
- Decision span uses recorded supervisor UTC; per-vehicle duration/path use their recorded definitions and are not summed across parallel vehicles
- Original COMPLETED is a recorded outcome, not a new operational authorization
- No new simulator or vehicle was contacted; raw tlogs and event logs are unchanged copies
