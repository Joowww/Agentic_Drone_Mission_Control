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

Enlace directo a un instante: `/?mission=<id>&t=<s>&rate=<1|4|10|30>&play=1`.

Verificación visual (25/11): capturas con Chrome sin interfaz en `docs/reviews/webapp_visual_2026-11-25/`
(lista, ruta fe03b239 en t=60 s y al final, primer metro 5e62b0de, misión del supervisor, Play→Pausa). La
animación continua de Play no se puede demostrar con una captura: comprobarla a mano (abrir la ruta fe03b239,
pulsar Play con 10×, el cuadrado naranja recorre WP1→WP2→WP3 en ~15 s y los eventos se ponen en verde).

Limitaciones: mapa 2D sin teselas (sin conexión externa); los drones aún no tienen telemetría de ejecución
conjunta grabada, así que sus misiones se ven como planificadas. `v` es el módulo de la velocidad de la
odometría grabada (incluye el asentamiento vertical del modelo al aparecer, ~0,9 m/s en t≈0,2 s; durante el
control el máximo fue 0,098 m/s). Las etiquetas de puntos coincidentes del mapa del supervisor se solapan.
