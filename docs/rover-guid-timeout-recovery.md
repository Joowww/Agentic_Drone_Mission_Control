# Recuperación protegida de GUID_TIMEOUT y repetición de la ruta de tres waypoints

Estado de partida (25/11/2026): la sesión `fe03b239-7b22-48a0-b531-c0bf22e308fb` recorrió los tres waypoints, pero
`restore3` fue rechazado por el worker nativo (autoridad caducada a los 90 s). La reserva queda `UNCONFIRMED` y la
EEPROM compartida (`/evidence/runtime/2/eeprom.bin`) probablemente contiene `GUID_TIMEOUT=2`.

Corrección aplicada: la autoridad nativa (`guid-timeout-authority.json`, tmpfs privado del contenedor) caduca al
final del lease (`started_monotonic + 260 s`, el mismo límite que `fence()`), no 90 s después del cambio. Sigue
ligada a sesión, contenedor, imagen y boot, y desaparece al parar el contenedor.

## Paso 1 — cierre del incidente (no arranca nada)

```bash
cd /home/joelm/TFG/Agentic_Drone_Mission_Control
.venv/bin/python -B -m tools.rover_demo_session inspect-incident --owner fe03b239-7b22-48a0-b531-c0bf22e308fb
.venv/bin/python -B -m tools.rover_demo_session close-incident --owner fe03b239-7b22-48a0-b531-c0bf22e308fb --authorization "AUTHORIZE_ROVER_DEMO_CLOSE_INCIDENT joelm <hash de la inspección>"
```
Efecto: libera la reserva y escribe `restoration-owed.json`. Desde ese momento solo se pueden preparar una sesión
de solo restauración o una sesión de movimiento combinada (que también salda la deuda).

## Paso 2 — restauración verificada (solo restauración, sin movimiento)

```bash
.venv/bin/python -B -m tools.rover_demo_session prepare-restore --out evaluation/rover_guid_restore_<UTC>
.venv/bin/python -B -m tools.rover_demo_session run-restore --request evaluation/rover_guid_restore_<UTC>/request.json --start "<START>" --restore "<RESTORE>"
```
Secuencia: START → Ready → desarmado e inmóvil → lectura. Si lee 3: no escribe. Si lee 2: escribe 3 y lee 3.
Cualquier otro valor: no escribe. La marca de deuda solo se elimina tras leer 3 en un cierre protegido.

## Paso 3 — repetición de la ruta de tres waypoints

```bash
.venv/bin/python -B -m tools.rover_demo_session prepare-motion --out evaluation/rover_plan_route_start_<UTC> --route-plan evaluation/rover_plan_route_first_20261125/route-3wp.plan
.venv/bin/python -B -m tools.rover_demo_session run-motion --request evaluation/rover_plan_route_start_<UTC>/request.json --start ... --policy ... --motion ... --stop ... --restore ... --guid-change ... --guid-restore ...
```
`PLAN_MISSION_COMPLETED` exige: tres llegadas en orden (≤0,15 m), corredor y velocidad por tramo, parada final,
DISARM observado, GUID_TIMEOUT restaurado y verificado, políticas True/False/False, admisión por sockets y cierre
protegido (`multiagent.supervisor.rover_plan_execution.read_route_execution`).
