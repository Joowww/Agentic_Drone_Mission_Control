# Visor web de misiones

Visor de **solo lectura** (127.0.0.1, solo peticiones GET). No aprueba, no arranca y no envía nada a ningún
vehículo: lee los registros que dejan el supervisor, el coordinador multivehículo y las sesiones del rover.

```bash
cd /home/joelm/TFG/Agentic_Drone_Mission_Control
TFG_MULTI_VEHICLE_RUNS=$HOME/tfg-multivehicle-demo-runs/runs:$PWD/evaluation/multivehicle_sitl_runs/runs \
  .venv/bin/python -m mission_control viewer --port 8765
# abrir http://127.0.0.1:8765  (después de cambiar app.js/style.css: recargar con Ctrl+F5)
```

Variables opcionales: `TFG_SUPERVISOR_OUT`, `TFG_MULTI_VEHICLE_RUNS` (varias carpetas separadas por `:`),
`TFG_ROVER_CONTROLLER_ROOT`, `TFG_ROVER_EVIDENCE`, `TFG_PIPELINE_ROOT` (página de experimentos).

## Páginas

| Página | Qué muestra |
|---|---|
| `/` Misiones | Lecturas globales, filtros (ejecuciones, planificadas, rover) y un registro en tabla, ordenado por fecha, con el estado, el origen de los datos y la revisión de cada registro. El título de cada registro es su fecha; el identificador interno queda como referencia en el detalle. |
| `/?mission=<id>` Detalle | Pasos Planificada → Validada → Aprobada → Ejecutada → Registrada; indicadores; mapa con rutas planificadas (discontinuas) y recorridos registrados (continuos) con reproducción; una ficha de vuelo por vehículo (despegue, puntos de paso, aproximación y aterrizaje con la distancia medida en cada paso, de qué vehículo depende, recorrido, tiempo y velocidad máxima frente al límite del plan); cronología de decisiones traducida; ficheros `.plan`, informes y detalles técnicos (hashes, SYSID, aislamiento). |
| `/story.html` | De la petición al vuelo: agentes, mensajes, trazabilidad por vehículo y trayectorias. |
| `/experiments.html` | Ejecuciones del pipeline experimental de agentes (si existe `TFG_PIPELINE_ROOT`). |

Tipos de evidencia (nunca se presentan igual): **SITL · ArduPilot real** (autopilotos ArduPilot reales en
simulación, no es un vuelo físico), **Adaptadores simulados**, **Reproducción grabada**, **Solo validación**.

La reproducción usa solo posiciones registradas (`GLOBAL_POSITION_INT` de cada autopiloto, u odometría grabada del
rover); no interpola más allá de los datos. Enlace directo a un instante:
`/?mission=<id>&t=<s>&rate=<1|4|10|30>&play=1`.

API: `/api/missions`, `/api/missions/<id>`, `/api/missions/<id>/report.{md,json}`,
`/api/missions/<id>/plan/<file>.plan`, `/api/replay/<session>`, `/api/stories`, `/api/experiments`.
Pruebas: `tests/test_webapp_viewer.py`.

Limitaciones: mapa 2D sin teselas (sin conexión externa). Una misión planificada muestra el informe generado al
planificar; sus ejecuciones posteriores se enlazan aparte («Ejecuciones de este plan»), porque cada ejecución
vuelve a validar los planes con los límites vigentes.

## Idioma y tema

Las tres páginas cargan `static/ui.js`, que añade a la barra superior un selector de idioma (castellano, catalán, inglés) y un botón de tema claro u oscuro; la elección se guarda en el navegador (`localStorage`) y también se puede fijar por URL con `?lang=ca|en|es` y `?theme=dark|light`. Los textos de la interfaz están en `static/i18n.js` (clave en castellano, valores en catalán e inglés). Se traducen solo las etiquetas del visor: el contenido registrado (resúmenes de los informes, notas, mensajes de los agentes, códigos como `COMPLETED`) se muestra tal como se grabó.
