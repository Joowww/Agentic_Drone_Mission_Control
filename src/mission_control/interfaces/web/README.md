# Visor web de misiones

Visor de **solo lectura** por defecto (127.0.0.1, solo peticiones GET). Sin `--console` no aprueba, no arranca y no envía nada a ningún
vehículo: lee los registros que dejan el supervisor, el coordinador multivehículo y las sesiones del rover.

```bash
cd /home/joelm/TFG/Agentic_Drone_Mission_Control
TFG_MULTI_VEHICLE_RUNS=$HOME/tfg-multivehicle-demo-runs/runs:$PWD/evaluation/multivehicle_sitl_runs/runs \
  .venv/bin/python -m mission_control viewer --port 8765
# abrir http://127.0.0.1:8765  (después de cambiar app.js/style.css: recargar con Ctrl+F5)
```

### SafeFlight Monitor: operar la demo desde el navegador

Con `--console`, la raíz (`/`) es SafeFlight Monitor, instalable como aplicación (PWA):

1. **Inicio**: crear misión, revisar misiones o importar ficheros `.plan`.
2. **Modelo y zona**: Qwen local (Ollama), AIDA o EETAC (pide la red de la escuela o la VPN), cada uno con su perfil
   de Hermes (`tfg-monitor-local`, `tfg-monitor-aida`, `tfg-monitor-eetac`); la zona fija la flota y el simulador.
3. **Conversación y plan**: el supervisor propone un plan por vehículo; el mapa lo dibuja en gris (pendiente). Lo que el
   modelo deduce sin que la petición lo diga se avisa antes de autorizar.
4. **Autorización**: una ficha por vehículo con tres comprobaciones (ruta, altura, velocidad); al marcarlas se ejecuta
   `supervisor approve --mode OPERATIONAL` (válida 30 min) y el vehículo pasa a verde claro. Una autorización caducada
   deja de contar y el vuelo no se puede lanzar.
5. **Vuelo**: ArduPilot SITL o Gazebo (con o sin ventana) según la zona; mapa y alturas en directo desde los `.tlog`,
   verde fuerte en vuelo, y el resultado de la verificación al acabar. Opik solo si se marca la casilla.

```bash
TFG_MULTI_VEHICLE_RUNS=$HOME/tfg-multivehicle-demo-runs/runs:$PWD/evaluation/multivehicle_sitl_runs/runs \
  .venv/bin/python -m mission_control viewer --port 8765 --console
```

Sin `--console`, el visor sigue siendo de solo lectura. Las órdenes solo se aceptan desde 127.0.0.1, desde la propia
página (cabecera `X-TFG-Console` y mismo origen) y de una en una.
Código: `console.py`, `live.py`, `static/monitor.*`, `static/mission.*`, `static/review.*`.
Pruebas: `tests/test_web_console.py`, `tests/test_web_live.py`.

Variables opcionales: `TFG_SUPERVISOR_OUT`, `TFG_MULTI_VEHICLE_RUNS` (varias carpetas separadas por `:`),
`TFG_ROVER_CONTROLLER_ROOT`, `TFG_ROVER_EVIDENCE`.

## Páginas

| Página | Qué muestra |
|---|---|
| `/` SafeFlight Monitor | Inicio, misión, autorización y vuelo (ver arriba). `/review.html`: lista de misiones. |
| `/index.html` Visor de misión | Lecturas globales, filtros (ejecuciones, planificadas, rover) y un registro en tabla, ordenado por fecha, con el estado, el origen de los datos y la revisión de cada registro. El título de cada registro es su fecha; el identificador interno queda como referencia en el detalle. |
| `/index.html?mission=<id>` Detalle | Pasos Planificada → Validada → Aprobada → Ejecutada → Registrada; indicadores; mapa con rutas planificadas (discontinuas) y recorridos registrados (continuos) con reproducción; una ficha de vuelo por vehículo (despegue, puntos de paso, aproximación y aterrizaje con la distancia medida en cada paso, de qué vehículo depende, recorrido, tiempo y velocidad máxima frente al límite del plan); cronología de decisiones traducida; ficheros `.plan`, informes y detalles técnicos (hashes, SYSID, aislamiento). |
| `/story.html` | De la petición al vuelo: agentes, mensajes, trazabilidad por vehículo y trayectorias. |

Tipos de evidencia (nunca se presentan igual): **SITL · ArduPilot real** (autopilotos ArduPilot reales en
simulación, no es un vuelo físico), **Adaptadores simulados**, **Reproducción grabada**, **Solo validación**.

La reproducción usa solo posiciones registradas (`GLOBAL_POSITION_INT` de cada autopiloto, u odometría grabada del
rover); no interpola más allá de los datos. Enlace directo a un instante:
`/?mission=<id>&t=<s>&rate=<1|4|10|30>&play=1`.

API: `/api/missions`, `/api/missions/<id>`, `/api/missions/<id>/report.{md,json}`,
`/api/missions/<id>/plan/<file>.plan`, `/api/replay/<session>`, `/api/stories`.
Pruebas: `tests/test_webapp_viewer.py`.

Limitaciones: mapa 2D sin teselas (sin conexión externa). Una misión planificada muestra el informe generado al
planificar; sus ejecuciones posteriores se enlazan aparte («Ejecuciones de este plan»), porque cada ejecución
vuelve a validar los planes con los límites vigentes.

## Idioma y tema

Las tres páginas cargan `static/ui.js`, que añade a la barra superior un selector de idioma (castellano, catalán, inglés) y un botón de tema claro u oscuro; la elección se guarda en el navegador (`localStorage`) y también se puede fijar por URL con `?lang=ca|en|es` y `?theme=dark|light`. Los textos de la interfaz están en `static/i18n.js` (clave en castellano, valores en catalán e inglés). Se traducen solo las etiquetas del visor: el contenido registrado (resúmenes de los informes, notas, mensajes de los agentes, códigos como `COMPLETED`) se muestra tal como se grabó.
