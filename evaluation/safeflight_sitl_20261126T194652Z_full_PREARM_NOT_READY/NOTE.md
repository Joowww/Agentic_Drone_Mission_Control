Run kept as evidence. The SITL session was correctly refused because the simulated autopilot's own pre-arm
(SYS_STATUS) was not yet healthy when the harness asked (right after the first GPS fix), so no flight phase ran.
The live foreign-sender test did run and passed (M2/M3). The harness now waits for the autopilot pre-arm (C4).
