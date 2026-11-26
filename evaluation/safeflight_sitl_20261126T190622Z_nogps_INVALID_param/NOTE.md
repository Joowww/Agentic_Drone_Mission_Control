Invalid as a no-GPS test: the SITL was started with `SIM_GPS_DISABLE=1`, a parameter that does not exist in this
ArduPilot build (4.8.0-dev; the parameter is `SIM_GPS1_ENABLE`). The GPS came up (`GPS 1: detected u-blox`, EKF using
GPS) and SafeFlight armed only after the autopilot was ready (`PreArm: Need Position Estimate` cleared): correct
behaviour, wrong test setup. The valid run is `safeflight_sitl_20261126T190749Z_nogps`.
