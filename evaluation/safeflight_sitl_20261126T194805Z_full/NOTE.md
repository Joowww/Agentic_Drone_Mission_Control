Automatic SafeFlight -> ArduCopter SITL run, all 36 steps PASS (results.json).

Open finding on the link-loss phase (L): the application side is proven (session SUSPENDED, 0 commands while the
link was down, LAND accepted afterwards), but the simulated autopilot's GCS failsafe did NOT fire in this run (no
"GCS Failsafe" in mavproxy.log; L4 GUIDED armed), whereas in safeflight_sitl_20261126T190416Z_full it did (RTL).
The fault injection (SIGSTOP of MAVProxy, SITL's only TCP client) may also stall the simulator, so this phase does not
prove the vehicle-side failsafe. Next: cut only the UDP path to Windows with MAVProxy's own heartbeat disabled
(`set heartbeat 0`), which is also the configuration to evaluate for the Raspberry Pi -> Cube link.
