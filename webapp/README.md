# Visor web de misiones y reproducción

Visor de **solo lectura** (127.0.0.1, solo GET): lista las misiones del supervisor y las sesiones del rover,
muestra el mapa (metros Gazebo, norte arriba) con rutas previstas y recorridas, reproduce la **telemetría grabada**
(odometría del observador, `trace.jsonl`) con Play/Pausa, velocidad y barra temporal, marca los waypoints
alcanzados según el informe del controlador y presenta el informe automático (`mission_report`). No ejecuta,
aprueba ni envía nada a ningún vehículo. Los estados se muestran con el `MissionStatus` de SafeFlight Android.

```bash
cd /home/joelm/TFG/Agentic_Drone_Mission_Control_supervisor
PYTHONPATH=$PWD /home/joelm/TFG/Agentic_Drone_Mission_Control/.venv/bin/python -m webapp.server --port 8765
# abrir http://127.0.0.1:8765
```
Variables opcionales: `TFG_SUPERVISOR_OUT`, `TFG_ROVER_CONTROLLER_ROOT`, `TFG_ROVER_EVIDENCE`.

API: `/api/missions`, `/api/missions/<id>`, `/api/missions/<id>/plan/<file>.plan`, `/api/replay/<session>`.
Pruebas: `tests/test_webapp_viewer.py` (API real, orden temporal, solo lectura, rutas inválidas).

Limitaciones: mapa 2D sin teselas (sin conexión externa); los drones aún no tienen telemetría de ejecución
conjunta grabada, así que sus misiones se ven como planificadas. La interfaz no se ha verificado todavía en un
navegador (el navegador no estaba disponible); la API sí.
