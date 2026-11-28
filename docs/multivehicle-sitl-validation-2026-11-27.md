# Validación multivehículo en ArduPilot SITL (27/11/2026)

> **Corrección (28/11):** `EXE-0c16b23d00c1` **no** respetó los límites absolutos de velocidad de los drones
> (3,44 > 3,33 y 2,83 > 2,78 m/s); solo quedó dentro de la tolerancia de 1,2 × límite + 0,2 m/s. La ejecución que sí
> los respeta, con la consigna al 90 % y el contrato de finalización de staging, es `EXE-d068372b60b9`; ver
> `docs/staging-candidate-integration-2026-11-28.md`.

Rama `feature/multivehicle-sitl-validation` (desde `cc6cd73a0`, worktree `Agentic_Drone_Mission_Control_multivehicle`).
Nada fusionado ni publicado. Evidencias: `evaluation/multivehicle_sitl_runs/` (README, `ANNOTATIONS.json`, `SHA256SUMS`).

## 1. Qué se ha ejecutado de verdad

Dos ArduCopter y un ArduRover **reales** (binarios SITL de ArduPilot 4.8.0-dev, física nativa de ArduPilot, sin
Gazebo), cada uno con su identidad, supervisados por el coordinador del supervisor:

| Vehículo | Autopiloto | MAV_SYSID | Puerto (loopback) | Modelo SITL |
|---|---|---|---|---|
| drone_01 | ArduCopter | 1 | TCP 5760 | `--model +` |
| drone_02 | ArduCopter | 2 | TCP 5770 | `--model +` |
| rover_01 | ArduRover | 3 | TCP 5780 | `--model rover-skid` |

Misión `SUP-20261127T190007Z-6ce40de7ee` (escenario `sitl_joint_native_v1`): dos sectores aéreos a 5 m y tres puntos
terrestres a 0,5 m/s, con dependencia aire → tierra (el rover solo se libera si ambos drones terminan COMPLETED).
**Planificación determinista** del supervisor (LangGraph): EETAC no respondió en 120 s en dos intentos
(`intent_provenance: NO_MODEL_INTENT / TIMEOUT`, misiones `SUP-20261127T194140Z-827482a3f5` y
`SUP-20261127T194348Z-05cd9b30f2`). No se presenta como planificación por modelo.

### Incrementos

| | Ejecución | Resultado |
|---|---|---|
| A. Un dron | `EXE-f7122b7f12b0` (26/11) | COMPLETED, pero **sin** control de velocidad ni de punto de aterrizaje → sustituida |
| B. Dos drones | `EXE-8bb3ddea2c5f` (26/11) | ambos COMPLETED en paralelo, mismas carencias → sustituida |
| C + D. 2 drones + rover con dependencia | **`EXE-0c16b23d00c1`** | **COMPLETED los tres** con estados finales auténticos |
| E. Recuperación | `EXE-c1b508836e62`, `EXE-f94c6caa37fc`, `EXE-0bf9c9952ed7` | ver §4 |

`EXE-0c16b23d00c1`, por vehículo (todo procede de los mensajes MAVLink de cada autopiloto):

| | drone_01 | drone_02 | rover_01 |
|---|---|---|---|
| Errores de llegada | 0,760 / 0,945 m (tol. 1 m) | 0,826 / 0,733 m | 0,546 / 0,562 / 0,596 m (tol. 0,6 m) |
| Velocidad máx / límite del plan | 3,44 / 3,33 m/s (aprox. al aterrizaje) — **supera el límite** | 2,83 / 2,78 m/s — **supera el límite** | 0,49 / 0,50 m/s |
| Aterrizaje respecto al punto del plan | 0,03 m | 0,06 m | — (HOLD + DISARM) |
| Altitud máx | 5,06 m | 5,05 m | — |
| Final | desarmado, LAND | desarmado, LAND | parado, HOLD, desarmado |
| Latencia de comandos (envío → ACK) | 0–9 ms | 3–8 ms | 14–35 ms |

Orden de decisiones: `EXECUTE drone_01` y `EXECUTE drone_02` a la vez (19:52:46.829), `RESULT` de ambos
(19:53:33 y 19:53:35), y solo entonces `EXECUTE rover_01` (19:54:17). Enlaces liberados en los tres.

### Seguridad antes de cualquier comando

- El contenedor SITL corre con `--network none`; el coordinador comparte su espacio de red (solo `lo`). `sitl_run`
  se niega a empezar si ve otra interfaz.
- Admisión por vehículo (`MavlinkSitlAdapter.open`, solo peticiones de lectura): heartbeat del SYSID ligado con el tipo
  correcto (2 / 10), `AUTOPILOT_VERSION` con placa/vendedor/producto/uid = 0, parámetro `SIM_SPEEDUP` presente,
  `MAV_SYSID` (en 4.8 sustituye a `SYSID_THISMAV`) igual al ligado, pre-arm sano, GPS 3D, `HOME_POSITION` y estimación
  de posición del EKF (`EKF_STATUS_REPORT`). Un rechazo no envía ningún comando y bloquea al rover.
- Antes de armar: el límite de velocidad configurado en el autopiloto (`WP_SPD` copter, `WP_SPEED` rover) no puede
  superar el del plan validado; si no se puede leer, se rechaza.
- Durante la ejecución: velocidad medida por tramo ≤ 1,2 × límite + 0,2 m/s; el modo debe seguir siendo GUIDED; el
  aterrizaje debe quedar a ≤ 2 m del punto del plan.
- Aprobación por misión + vehículo + hash del plan + ejecución (de un solo uso), frase explícita
  `APPROVE SITL <misión>`, y cada paquete pasa por el `Router` (SYSID destino).

### Defectos encontrados y corregidos durante las pruebas

| Ejecución | Defecto | Corrección |
|---|---|---|
| varias del 26/11 | los tres SITL respondían como SYSID 1 (`SYSID_THISMAV` ya no existe en 4.8) | `MAV_SYSID` por instancia; la admisión lo verifica |
| `EXE-2dd90b10cf7b` | ARM rechazado «Need Position Estimate» | la admisión espera la posición del EKF; ARM reintentado como máximo 3 veces en 30 s, sin forzar |
| `EXE-69a2bf0a2809` | COMPLETED con el rover a 1,96 m/s (límite 0,5) y un dron a 6,9 m/s (límite 3,3) | velocidades del plan en el arranque SITL + comprobación previa al armado + control por tramo |
| `EXE-44b6c384d3bd` | el script usaba `WPNAV_SPEED` (no existe en 4.8: `WP_SPD`, m/s) y `cruiseSpeed` en vez del `DO_CHANGE_SPEED` del plan | corregido; la comprobación previa rechazó correctamente |
| `EXE-32f05e8510b0` | `CRUISE_SPEED` = 0,5 con `CRUISE_THROTTLE` 75 % (pareja de calibración) → pico de 0,92 m/s | solo `WP_SPEED` |
| `EXE-b93fd4b6654d` | una excepción inesperada dejaba el dron en vuelo sin recuperación | toda excepción pasa por `fail()` (LAND / HOLD + DISARM) |
| `EXE-60156fc414cf` | los drones aterrizaban en el último punto, a ~25 m del `NAV_LAND` del plan | `LAND_APPROACH` hasta las coordenadas del plan y control del error de aterrizaje |

## 2. Cuello de botella de Gazebo (P1)

| | Simulador | RTF | Fuente |
|---|---|---|---|
| Antes | Gazebo, 2 drones con cámaras de gimbal | 0,045 | AUT-3, 11/11 |
| Antes | Gazebo, 2 drones sin cámara / puente reducido | 0,237–0,258 | 11–12/11 (A/B: el puente no es el cuello) |
| Antes | Gazebo, un dron sin cámara | 0,413 | 12/11 |
| Ahora | **ArduPilot SITL nativo, 2 copter + 1 rover** | **1,000** (los tres) | `SYSTEM_TIME.time_boot_ms` frente al reloj del tlog, 74–80 s por vehículo, `EXE-60156fc414cf` |

Coste medido: ≈ 33 % de un núcleo para los tres autopilotos (12,8 + 12,7 + 7,8 %), ≈ 9 MB de RSS cada uno, en un
equipo de 16 núcleos y 19 GB.

**Esto no resuelve Gazebo**: sustituye la física de Gazebo por la física interna de ArduPilot. El cuello medido el
12/11 sigue siendo el hilo principal de cálculo de Gazebo. Los tres vehículos **no** han volado juntos en Gazebo: el
ciclo protegido exige autorizaciones nuevas tras el reinicio y no se han eludido. La medición por proceso de Gazebo
(física, sensores, render, headless) queda pendiente de esa autorización.

## 3. Hermes / LangGraph (P3)

- LangGraph: la misión se interpretó, asignó (2 sectores aéreos + 3 puntos terrestres), se generaron tres `.plan`, se
  validaron (perfil `SITL_NATIVE` para el rover) y se derivó la dependencia aire → tierra. Ejecutado en SITL real.
- Intención por modelo: EETAC agotó 120 s dos veces; **intención determinista**, etiquetada como tal.
- Hermes: no se ha ejecutado en este sprint (necesita la instancia local de Ollama). Evidencia previa:
  `evaluation/rover_ai_plan_hermes_eetac_20261125/`.

## 4. Failsafe (P4)

| Caso | Cómo se provocó | Qué hizo el autopiloto | Qué hizo el supervisor |
|---|---|---|---|
| Supervisor deja de enviar heartbeat, sigue leyendo | `--fault-gcs-silence drone_01:2` (`EXE-f94c6caa37fc`) | «GCS Failsafe» → RTL 5,2 s después (`FS_GCS_ENABLE 1`, timeout 5 s); sube a 15,02 m (`RTL_ALT` por defecto 15 m) y aterriza en casa | `AUTOPILOT_LEFT_GUIDED` en 7 ms; **no anula** el failsafe; observa hasta el desarmado |
| Autopiloto congelado (proceso SITL detenido) | `freeze_vehicle.sh 1 … 8 15` (`EXE-c1b508836e62`) | congelado también su reloj; al reanudar, failsafe GCS a los 5,08 s → RTL → aterriza a 0,03 m de casa | `LINK_LOST` ≈ 3 s después; sin recuperación posible (enlace muerto); rover BLOCKED, drone_01 COMPLETED |
| Caída del supervisor | `docker kill` del coordinador (`EXE-0bf9c9952ed7`) | ambos drones: failsafe GCS ≈ 5 s → RTL → aterrizan y desarman en casa; rover nunca armado | no hay `run.json` (proceso muerto); sobreviven `events.jsonl` y `tlog` |
| Pérdida de un solo vehículo | = autopiloto congelado | solo ese vehículo | los demás continúan; el rover no se libera |
| MAVProxy en medio | no hay MAVProxy en este montaje | — | evidencia previa (SafeFlight, 26/11): MAVProxy envía su propio heartbeat y el failsafe GCS no salta mientras viva |
| Gazebo parado o lento | no aplica (física nativa) | el análogo es el autopiloto congelado: el reloj SITL se detiene y el temporizador del failsafe también | — |

Conclusiones: el failsafe GCS de ArduPilot funciona por vehículo y es independiente del supervisor; congelar el
proceso SITL congela su tiempo (el failsafe cuenta desde la reanudación, no desde el corte). `RTL_ALT` = 15 m está por
encima de los 5 m del plan: cualquier límite de altitud o geocerca debe contar con esa subida. No se ha desactivado ni
cambiado ningún failsafe.

## 5. Las 23 fallas y 42 errores (P5)

Reproducidas **las mismas 65** (23 FAILED + 42 ERROR) en `cc6cd73a0` con Python 3.12 del `.venv` principal, tanto en
un clon local nuevo como en el worktree unificado. Nuestras «3624 pasan / 0 fallan» venían de **otra selección**: la
batería documentada (`docs/test-environment.md`) solo ejecuta cinco patrones (`test_supervisor_*`, `test_webapp_viewer`,
`test_multiagent_*`, `test_qgroundcontrol_*`, `test_rover_*`), ≈ 4420 pruebas; la de staging ejecuta todo `tests/`
(6832). Ninguno de los siete archivos que fallan está en esos patrones. Llamarla «batería completa» era incorrecto.

| Causa raíz | Pruebas | Comprobación |
|---|---|---|
| Artefactos históricos ignorados por Git (`missions/generated/…`) que estas pruebas leen sin omitirse si faltan | 54: `test_agri_observation_task` (42 E + 1 F), `test_agri_scenario` (4), `test_demo_toni_offline` (7) | en el checkout principal, con los artefactos: **206 pasan, 0 fallan** |
| Política pasiva habilitada (`PASSIVE_SCOPE_POLICY_ENABLED = True`, perfil `rover_only`, commit `99a9ece10` del 25/11) frente a pruebas que exigen que siga cerrada | 2: `test_passive_stop_concurrency`, `test_recovery_environment` | fallan en todas partes; conflicto real de política, no de entorno |
| `sim_processes.py` cambió en `99a9ece10` (`passive_context`) y el arnés de la prueba que evalúa su definición sin conexión no se actualizó | 8: `test_simulation_profiles` | `NameError: passive_context` en todas partes |
| Lista generada del `.dockerignore` de la imagen desalineada con el cierre de importaciones (`sim_processes.py`) | 1: `test_agri_scenario_flow` | falla en todas partes; staging ya lo corrige (`2fdabf444`) |

No se ha cambiado ninguna prueba, política ni hash. Las 11 del segundo a cuarto grupo son regresiones reales de
`99a9ece10` que nuestra selección no veía; necesitan decisión del responsable (política) y revisión del arnés.

## 6. Visor (P6)

`TFG_MULTI_VEHICLE_RUNS=<repo>/evaluation/multivehicle_sitl_runs/runs` añade estas ejecuciones al visor. Por vehículo:
identidad (SYSID, puerto), plan y hash, ruta planificada y **recorrido ejecutado** (posiciones del autopiloto desde el
armado), estado, modo final, distancia, duración, altitud y velocidad máximas, errores de llegada, fallo y recuperación,
hashes de traza, `tlog` y eventos. Cada fila lleva su clase de evidencia: **SITL real**, **adaptadores simulados**,
**reproducción grabada** (sesiones del rover en Gazebo) o **validación offline** (misiones sin ejecutar), y la nota de
`ANNOTATIONS.json` cuando existe. Capturas en `evaluation/multivehicle_sitl_runs/viewer/`.

## 7. Limitaciones

- Sin Gazebo: física de ArduPilot. Nada de cámaras, sensores de Gazebo ni del puente ROS 2.
- Tolerancias de llegada 1 m (copter) y 0,6 m (rover, `WP_RADIUS` 0,5): el perfil acreditado de Gazebo (tramos ≤ 1 m,
  0,1 m/s) no es ejecutable con el GUIDED nativo de ArduRover; el perfil `SITL_NATIVE` (tramos 2–10 m, ≤ 1 m/s) es otro
  perfil, no una relajación del acreditado, que sigue siendo el predeterminado.
- El SITL arranca al primer cliente TCP: el rover tarda ≈ 42 s en estar listo cuando el coordinador se conecta
  después de los drones.
- Una caída del supervisor no deja `run.json` (solo eventos y `tlog` por vehículo).
- Nada validado en el Cube Orange ni en hardware.

## Reproducir

```bash
cd /home/joelm/TFG/Agentic_Drone_Mission_Control_multivehicle
M=/home/joelm/tfg-supervisor-runs/out/SUP-20261127T190007Z-6ce40de7ee
bash tools/multivehicle_sitl/start_sitl.sh $M            # contenedor tfg-multivehicle-sitl, --network none
sleep 30
bash tools/multivehicle_sitl/run_mission.sh $M joelm drone_01,drone_02,rover_01 --parallel-drones
docker stop tfg-multivehicle-sitl
```
Requiere la imagen `tfg/safeflight-sitl-base:2026-11-26` (SITL), `tfg/app:2026.10.30` (coordinador) y pymavlink en
`/home/joelm/TFG/multivehicle_deps` (copiado de la imagen SITL, sin descarga). Reiniciar el contenedor entre
ejecuciones deja cada vehículo en su casa. Experimentos: `--fault-gcs-silence drone_01:2`;
`tools/multivehicle_sitl/freeze_vehicle.sh <instancia> <events.jsonl> <s> <s>`; observador pasivo
`tools/multivehicle_sitl/observe.sh <puerto> <sysid> <s> <nombre>`.

Planificar de nuevo la misma misión (determinista):
```bash
cd /home/joelm/TFG/Agentic_Drone_Mission_Control_multivehicle && PYTHONPATH=$PWD /home/joelm/TFG/Agentic_Drone_Mission_Control/.venv/bin/python -m multiagent.supervisor plan --scenario multiagent/fixtures/supervisor/sitl_joint_native.scenario.json --out /home/joelm/tfg-supervisor-runs/out --text "Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el rover visita tres puntos terrestres a 0,5 m/s como máximo, con tramos de 6 m como máximo, sin volver al origen."
```
