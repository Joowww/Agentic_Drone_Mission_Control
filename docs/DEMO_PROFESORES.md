# Demo para los profesores — guion reproducible (26/11/2026)

Duración ≈ 25 min. Todo en simulación; ningún paso toca hardware. Hito del rover (sesión `f47a70d4`) cerrado:
se **muestra**, no se repite.

Variables (Bash en WSL):
```bash
TFG=/home/joelm/TFG/Agentic_Drone_Mission_Control; SUP=/home/joelm/TFG/Agentic_Drone_Mission_Control_supervisor; PY=$TFG/.venv/bin/python; OUT=$HOME/tfg-supervisor-runs/out
```

## 0. Arranque (5 min antes)
1. Docker Desktop abierto. VPN UPC activa si se usa EETAC.
2. Visor web: `cd $SUP && PYTHONPATH=$PWD $PY -m mission_control viewer --port 8765` → abrir http://127.0.0.1:8765
3. (Opcional, para Hermes en directo) `cd $SUP && bash deploy/hermes_local_demo/ollama_demo_instance.sh start`

## 1. Qué hace Hermes y cómo entra una petición natural (4 min)
Hermes (modelo local) recibe el texto, llama por MCP a `supervisor_plan_mission`; el supervisor pide a EETAC la
intención estructurada y la contrasta con su lectura determinista del texto. **El modelo nunca escribe
coordenadas ni autoriza nada.**
- Evidencia ya acreditada: `evaluation/rover_ai_plan_hermes_eetac_20261125/README.md` (Hermes → MCP → EETAC HTTP
  200 → `rover.plan` `691e907b…`).
- En directo (si EETAC responde; el modelo 4B a veces no llama a la herramienta: se reintenta una vez):
  ```bash
  cd $SUP && EETAC_API_KEY_FILE=$HOME/.config/tfg/eetac_api_key EETAC_ALLOW_HTTP_OVER_VPN=raonador.upc.edu PYTHONPATH=$PWD $PY -m multiagent.supervisor.hermes_profile prepare --out $OUT --provider ollama-local --supervisor-provider eetac --scenario $SUP/multiagent/fixtures/supervisor/gazebo_joint_demo.scenario.json
  ```
  ```bash
  cd $SUP && PYTHONPATH=$PWD $PY -m multiagent.supervisor.hermes_profile session --out $OUT --run-dir $HOME/tfg-supervisor-runs/eetac/session-PROF1 --max-attempts 2 --text "Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el rover visita tres puntos terrestres a 0,1 m/s como máximo, con tramos de 1 m como máximo, sin volver al origen."
  ```
  Salida esperada: `HERMES_USED_SUPERVISOR_PLANNED`, un `mission_id` `SUP-…`.
- Sin modelo (respaldo, mismo supervisor): `cd $SUP && PYTHONPATH=$PWD $PY -m multiagent.supervisor plan --scenario multiagent/fixtures/supervisor/gazebo_joint_demo.scenario.json --out $OUT --text "<mismo texto>"`

## 2. Cómo LangGraph genera y valida el plan (4 min)
```bash
M=$(ls -dt $OUT/SUP-* | head -1); python3 -c "import json;[print(r['agent'],r['name']) for r in map(json.loads,open('$M/trace/trace.jsonl'))]"
```
```bash
cd $SUP && PYTHONPATH=$PWD $PY -c "from multiagent.supervisor import plan_dispatch as pd;[print(v['vehicle_id'],v['vehicle_class'],v['stages']['VALIDATED']) for v in pd.dispatch_mission(__import__('pathlib').Path('$M'))['vehicles']]"
```
Esperado: drone_01 y drone_02 ArduCopter VALIDATED, rover_01 ArduRover VALIDATED; límites del operador
(0,1 m/s, tramos ≤ 1 m) aplicados; pedir 1 m/s → `NEEDS_CLARIFICATION`.

## 3. Asignación a vehículos y ejecución coordinada (3 min)
Cada vehículo tiene identidad propia (SYSID 1, 2, 3), aprobación ligada a misión + vehículo + plan + ejecución,
drones primero y rover solo si ambos completan.
```bash
cd $SUP && PYTHONPATH=$PWD $PY -m multiagent.supervisor run-sim --mission $M --operator joelm
```
Esperado: `COMPLETED_SIMULATED_ADAPTERS` (adaptadores deterministas: **no** se presenta como SITL).
Fallo: `... run-sim --mission $M --operator joelm --fail drone_02:2:LINK_LOST` → drone_02 FAILED, rover_01
`BLOCKED_DEPENDENCY` (un fallo nunca autoriza a otro vehículo).

## 4. Ejecución real en SITL (8 min)
- **SafeFlight Desktop → ArduCopter SITL** (código de control de SafeFlight, sin interfaz, ≈ 6 min):
  ```bash
  cd $TFG && bash tools/safeflight_sitl/run_demo.sh full
  ```
  Esperado: `RESULT ALL_PASSED` (aislamiento probado, rechazos, GUIDED/ARM/TAKEOFF, 3 waypoints, LAND, RTL,
  pérdida de enlace, emisor ajeno revoca la sesión). Parada en cualquier momento: Ctrl+C o
  `docker stop tfg-safeflight-sitl`.
- **Rover (hito cerrado)**: en el visor, misión `SUP-20261125T174640Z-37dfa27b50` → sesión `f47a70d4`,
  `PLAN_MISSION_COMPLETED`, reproducción de la odometría grabada.

## 5. Observación e informe (3 min)
Visor: lista de misiones; la ejecución multivehículo (`RUN SUP-… · EXE-…`) con las tres rutas y el estado por
vehículo; el informe (Markdown/JSON) desde la propia página. Rover: Play/Pausa, velocidad, barra temporal.

## 6. Rechazos y fallos (2 min)
Sin sesión → nada sale del transporte; SYSID o confirmación incorrectos → sesión denegada; despegue > 10 m →
denegado; emisor no local → sesión SITL revocada; dron caído → rover bloqueado; plan modificado → rechazado.

## Parada
```bash
docker stop tfg-safeflight-sitl 2>/dev/null; pkill -f "mission_control viewer --port 8765"; cd $SUP && bash deploy/hermes_local_demo/ollama_demo_instance.sh stop
```

## Evidencias
| Qué | Dónde |
|---|---|
| Plan generado por IA ejecutado por el rover | `evaluation/rover_plan_route_start_20261126T065054Z/route-record.json` |
| SafeFlight → SITL automático | `evaluation/safeflight_sitl_20261126T194805Z_full/` |
| Incidente del vuelo manual P1–P4 | `evaluation/safeflight_gui_flight_20261126_P1P4/INCIDENT.md` |
| Ejecución multivehículo (adaptadores) | `$OUT/multi_vehicle_runs/<misión>__<ejecución>/run.json` |

## Lo que NO se afirma
Los tres vehículos no han volado juntos en Gazebo: la ejecución conjunta usa adaptadores deterministas. Nada está
validado en el Cube Orange. El failsafe GCS no es fiable con MAVProxy en medio (envía su propio heartbeat).
