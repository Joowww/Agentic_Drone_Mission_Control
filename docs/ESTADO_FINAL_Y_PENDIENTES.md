# Estado final del TFG y hoja de ruta

Estado a 29/11/2026, rama `main` consolidada.

**Criterios de las columnas:**

| Columna | Qué indica |
|---|---|
| **Implementada** | existe código integrado en `main` |
| **Probada** | tiene tests automáticos que pasan |
| **Demostrada** | hay una ejecución registrada y verificable. Se indica si es en SITL, offline o por replay |
| **Pendiente** | lo que falta |
| **Prioridad** | P1, imprescindible para cerrar el TFG; P2, aporta valor académico; P3, opcional o visual |

## 1. Matriz de funcionalidades

| Funcionalidad | Implementada | Probada | Demostrada | Pendiente | Prioridad | Evidencia |
|---|---|---|---|---|---|---|
| Supervisor jerárquico (LangGraph) con DroneAgent ×2 y RoverAgent | sí | sí | SITL (`EXE-240672bc97e8`) | — | — | `evaluation/first_agent_sitl_flight_20261128/` |
| Mensajes entre agentes e historial de decisiones | sí | sí | offline y SITL | — | — | `docs/contracts/agent-messages-v1.md` |
| Validación determinista (vehículo y global) | sí | sí | SITL | — | — | `plan_dispatch.py`, `validation.py` |
| Replanificación heurística tras un rechazo | sí | sí | offline | — | — | `evaluation/hierarchical_agents_20261128/` |
| Inferencia con Qwen local (Ollama) | sí | sí | offline (309 respuestas reales) | ejecución SITL de un plan generado con LLM | P2 | `evaluation/generative_planning_20261128/`, `agent_strategy_20261128/` |
| Reparación generativa | sí | sí | offline | — | — | D1 y D2 |
| Estrategia híbrida | sí (experimento) | sí | offline | evaluación externa | P2 | `experiments/agent_strategy/` |
| Proveedor EETAC | sí | sí (dobles) | 3 inferencias (25/11); timeout el 28/11 | disponibilidad estable | P3 | `docs/providers-aida-status.md` |
| Proveedor AIDA | sí | sí (dobles) | no | credencial y prueba real | P3 | idem |
| Hermes y MCP de solo planificación | sí | sí | piloto real (Hermes y Ollama, 08/11; MCP STDIO, 28/11) | — | — | `evaluation/observability/hermes_ollama_local_pilot_2026_11_08_r02`, `generative_planning_20261128/mcp-real` |
| Exportación `.plan` (Copter V2, Rover V1) con verificador | sí | sí | importación en QGC 5.1.5 | — | — | `qgc_first_import_2026_10_27`, `qgc_import_hermes_two_drones_2026_10_30` |
| Importación `.plan` como entrada del Supervisor (`tfg.supervisor-qgc-input/1`) | sí (`multiagent/supervisor/qgc_input.py`, sobre `inputs/qgroundcontrol_adapter.py`) | sí (24 tests) | offline (ida y vuelta idéntica byte a byte) | — | — | `tests/test_supervisor_qgc_input.py`, `docs/contracts/supervisor-qgc-input-v1.md` |
| Ejecución GUIDED multivehículo en SITL | sí | sí | SITL | — | — | `run.json` del vuelo |
| Ejecución AUTO (carga y lectura de vuelta de la misión) | no (etapa `LOADED_AUTO` = `NOT_AVAILABLE`) | — | no | implementar la carga con revisión de seguridad | P2 | `docs/sitl-plan-transfer-handoff.md` |
| Admisión en vivo (identidad, procedencia, pre-arm) | sí | sí | SITL | — | — | `admission.py` |
| Dependencias aire-suelo | sí | sí | SITL (el rover tras los drones) y fallo controlado (rover no liberado) | — | — | `multivehicle_sitl_runs` |
| Verificación de finalización (`sitl_verify`, `completion`) | sí | sí | SITL 22/22 | contrato de finalización del rover | P2 | `completion.py` |
| Observación `tfg.mission-observation/1` y correlación de relojes | sí | sí | replay SITL y offline | observación viva | P1 | `evaluation/mission_observation_20261128/` |
| Observador de tareas acreditado | sí | sí | replay SITL (incluido el fallo controlado) | enganche en vivo en el adaptador | P1 | `evaluation/task_observer_examples_20261128/` |
| Motor de adaptación (`MissionAdaptation`) y puente | sí | sí | offline y replay | ruta REAL con el observador acreditado; adaptación supervisada | P1 | `evaluation/observation_adaptation_20261128/` |
| Versiones de plan y sustitución persistente | sí | sí | offline | — | — | idem |
| Retención de planes (`tfg.plan-hold/1`) | sí | sí | offline (autenticador de prueba) | habilitar con la autenticación real | P2 | `evaluation/plan_hold_20261129/` |
| Autorización Ed25519 (`tfg.operator-authorization/1`) | sí | sí | offline (clave de prueba) | separar cuentas y el ancla de confianza: **hoy DESHABILITADA** | P1 | `evaluation/operator_auth_examples_20261129/` |
| Visor web | sí | sí | capturas reales | — | — | `evaluation/*_visual_*` |
| Benchmarks D1 y D2 | sí | sí | 72 ensayos más el bloque nuevo | muestra externa | P2 | §2 de la evaluación |
| Observabilidad (OTLP, Opik dry-run, PlotJuggler) | sí | sí | exportaciones offline; un envío Opik verificado (E07) | envío continuo; carga en PlotJuggler | P3 | `docs/observability-obs.md` |
| Proyección SafeFlight y flujo de flota v2 | sí | sí (copia fijada del consumidor) | offline | prueba entre aplicaciones; procedencia y HOLD en el consumidor | P1 | `docs/INTEGRACION_SAFEFLIGHT.md` |
| Snapshot de misión para SafeFlight (`tfg.safeflight-mission/1`) e intercambio por fichero (`tfg.safeflight-exchange/1`) | sí | sí (62 tests; copia fijada del consumidor; publicación y lectura en procesos distintos; `current.json` solo legible por el propietario salvo `--file-access`) | offline: misión del primer vuelo `PLANNED` y su ejecución REAL_SITL `COMPLETED` reverificada, publicadas en un directorio de intercambio | extremo SafeFlight: leer `current.json`, conservar, validar y mostrar la extensión | P1 | `docs/contracts/safeflight-mission-v1.md`, `tests/contract_fixtures/safeflight_mission_v1/` |
| Observación MAVLink de solo lectura (`tfg.link-observation/1`) y vista `observation.json` | sí | sí (39 tests; reutiliza `task_observer`; LIVE por socket UDP local) | replay sellado de `EXE-240672bc97e8`; **no probado con SITL vivo** | salida MAVLink pasiva por instancia SITL y tasas `SR1_*`; extremo SafeFlight | P1 | `docs/contracts/live-observation-v1.md`, `tests/contract_fixtures/safeflight_observation_v1/` |
| Replay a ritmo de la ejecución de tres vehículos hacia `observation.json` | sí | sí (49 tests; verificación previa de la grabación, reloj de reproducción, parada limpia, diagnóstico `inspect`, relación con `current.json`) | vuelo sellado `EXE-240672bc97e8`, sin arrancar nada | lectura y presentación en SafeFlight (`PROCEDIMIENTO_SAFEFLIGHT_WINDOWS.md`) | P1 | `multiagent/supervisor/observation_replay.py`, `docs/contracts/live-observation-v1.md` §10 |
| Resultados y recibos SafeFlight | sí | sí | SITL | — | — | `results.py` |
| Cámaras virtuales | parcial (detector puro sobre imágenes sintéticas) | sí | offline | simulador con cámara y RTF suficiente | P2 | `multiagent/camera_observation.py` |
| Fotografías georreferenciadas | no | — | no | contrato `tfg.camera-capture/1` (propuesto) e implementación | P2 | `INTEGRACION_SAFEFLIGHT.md` §6 |
| Cobertura agrícola (patrón de barrido) | parcial (puntos de interés y sectores) | sí | SITL (puntos) | barrido de cobertura con solape | P2 | `tools/agri_scenario_*.py` |
| Rover por la vía ROS 2/XRCE (subsistema rover) | sí | sí (con artefactos locales) | primer metro, ruta y plan de IA vía Hermes/EETAC (25–26/11) | — | — | `evaluation/rover_first_metre_*`, `rover_ai_plan_hermes_eetac_20261125` |
| Gazebo Harmonic | sí (experimento) | sí | RTF 0,246: **NO-GO** | — | descartado | rama `experiment/gazebo-isolated-rtf` |
| Dataset de telemetría | parcial (repositorio de datos aparte, piloto de 5 ejecuciones) | — | piloto | ampliar con las ejecuciones SITL selladas | P2 | repositorio de datasets (fuera de este) |
| Hardware físico | no | — | no | fuera del alcance; requiere autorizaciones propias | P3 (futuro) | — |

## 2. Clasificación

### Completado

Arquitectura jerárquica; validación determinista; exportación `.plan` y su verificación; entrada `.plan` del
Supervisor (ida y vuelta); primera misión de los
agentes en SITL; dependencias aire-suelo; verificación de finalización; benchmarks D1 y D2; motor de adaptación
offline; observación con procedencia y relojes; visor; resultados compatibles con SafeFlight.

### Implementado sin validación suficiente

**Autorización Ed25519 y retención de planes:**
- probadas offline con claves de prueba;
- la habilitación real depende de separar las cuentas;
- hoy fallan cerradas, y es lo correcto.

**Proyección SafeFlight:** probada contra una copia fijada del consumidor; sin prueba entre aplicaciones.

**Proveedores remotos:** EETAC y AIDA.

### Parcial

**Observación viva:** el lector en vivo existe y está probado con un vehículo de prueba; falta el enganche en el
adaptador.

**Otras:**
- cámaras;
- cobertura agrícola;
- dataset.

### Experimental

- estrategia híbrida;
- análisis confinado en sandbox (`--experimental-analysis`);
- `experiments/`.

### Pendiente

- ejecución AUTO;
- fotografías georreferenciadas;
- adaptación supervisada con datos vivos;
- evaluación externa;
- validación física.

### Descartado justificadamente

| Qué | Motivo |
|---|---|
| **Gazebo Harmonic** | RTF 0,246; el cuello de botella es el hilo principal de cálculo de Gazebo, no el puente |
| **Puente al ejecutor externo de la rama `feature/multiagent-opik-evaluation`** | sustituido por el ejecutor multivehículo integrado |
| **Paso de simulación de 2,5 ms** | inestabilidad del PID de rotores |

## 3. Qué falta para terminar el TFG (prioridad P1)

1. ~~**Consolidar la entrada `.plan`.**~~ **Hecho:** `--qgc-plan` (ver
   [`supervisor-qgc-input-v1.md`](contracts/supervisor-qgc-input-v1.md)).
2. **Integración con SafeFlight.**
   - Hecho en este repositorio: el snapshot de misión `tfg.safeflight-mission/1` y su intercambio por fichero
     `tfg.safeflight-exchange/1`, con fixtures para el otro extremo.
   - Falta en SafeFlight: conservar, validar y mostrar la extensión (`safeflight-mission-v1.md` §7).
   - Prueba entre aplicaciones del snapshot `supervisor-view/2`.
   - Acordar procedencia, HOLD/MANUAL, velocidad y progreso.
   - Sin transporte de mando.
3. **Observaciones vivas en SITL.**
   - Hecho: un receptor MAVLink de solo lectura, independiente del ejecutor (`live_observation.py`), con clases de
     fuente, capa de enlace, telemetría y el estado de tarea del observador acreditado. Probado con replay sellado y
     un socket local ([`live-observation-v1.md`](contracts/live-observation-v1.md)).
   - Hecho: el replay a ritmo de la ejecución histórica de dos drones y un rover hacia `observation.json`
     (`observation_replay.py`, §10), con su procedimiento para Windows/WSL
     ([`PROCEDIMIENTO_SAFEFLIGHT_WINDOWS.md`](PROCEDIMIENTO_SAFEFLIGHT_WINDOWS.md)). Falta que SafeFlight lo lea y
     lo muestre. La referencia para el consumidor, con la relación entre los dos documentos y fixtures
     emparejadas, está en [`REFERENCIA_SAFEFLIGHT_OBSERVACION.md`](REFERENCIA_SAFEFLIGHT_OBSERVACION.md).
   - Falta: una salida MAVLink pasiva por instancia SITL hacia el observador y sus tasas (cambio del lanzador, con
     revisión), la prueba con dos SITL y un informe de finalización de confianza en vivo. Propuesta revisable, sin
     aplicar: [`PROPUESTA_OBSERVACION_DOS_SITL.md`](PROPUESTA_OBSERVACION_DOS_SITL.md). En el ArduPilot instalado
     las tasas del canal 1 son `MAV2_*`, no `SR1_*`.
   - Publicación del objetivo activo por el ejecutor (para `waypoint_error_m`).
4. **Habilitar la autorización operativa:**
   - una cuenta de operador separada (idealmente con clave en hardware) y el almacén de confianza;
   - un ejecutor sin `docker`, `sudo` ni interoperabilidad WSL, o en una máquina aparte;
   - una imagen SITL con `cryptography`.

   Sin esto **no** puede haber ejecuciones SITL nuevas.
5. **Adaptación supervisada.** Un ensayo SITL con un fallo controlado (`--fault-gcs-silence`), observación viva, el
   motor en `INTERVENTION_REQUIRED` y una retención emitida por el operador. Nunca un cambio automático de misión en
   vuelo.

## 4. Ampliaciones recomendadas por su valor académico (P2)

| Ampliación | Valor académico |
|---|---|
| Evaluación externa de la planificación: muestra reservada de paráfrasis revisada por terceros; B frente a B con gramática ampliada, D y E; tamaño de muestra fijado de antemano | alto: convierte una observación anecdótica en un resultado defendible |
| Contrato de finalización del rover | cierra la asimetría actual: el rover nunca queda `COMPLETED` por evidencia propia |
| Ejecución AUTO con carga y lectura de vuelta en SITL | compara las vías GUIDED y AUTO (OA3-G frente a OA3-M) |
| Cobertura agrícola (barrido con solape) y fotografías georreferenciadas | aproxima el caso de uso real; requiere un simulador con cámara viable |
| Ampliar el dataset de telemetría con las ejecuciones selladas | habilita análisis posteriores (OA6) |
| Ancla externa para los registros (marca de tiempo firmada o almacenamiento de solo anexado) | cierra la limitación de borrado local |

## 5. Incidencias conocidas de la batería de pruebas

### 5.1 `tests/test_rover_post_reboot_close.py`: los 23 fallos preexistentes (incidencia cerrada el 30/11/2026)

**Cierre de la incidencia de tests, no de la limitación del rover.** Batería normal sobre `44b3ed2b6`: **7501
correctos, 0 fallos y 36 omitidos**. De esas omisiones, **23** son las pruebas antiguas del cierre posterior al
reinicio, que solo se ejecutan en el entorno aislado de investigación (`TFG_RESEARCH_PASSIVE_POLICY=1`); las otras
13 son las omisiones previas por datos locales o servicios opcionales. Al mismo tiempo:
- la política pasiva sigue deshabilitada (`PASSIVE_SCOPE_POLICY_ENABLED = False`), igual que
  `SITL_TRIAL_POLICY_ENABLED` y `OPERATIONAL_ROVER_ENABLED`;
- la herramienta operativa de cierre **no** se ha reactivado: sigue negándose siempre;
- las pruebas de rechazo seguro (grupo A) se ejecutan en la batería normal;
- el rover sigue **sin un contrato independiente de finalización** suficientemente acreditado para el observador.
  En la observación nunca es `COMPLETED`; solo el registro histórico lo da por completado a partir del run.

Corregir los tests no habilita ninguna función del rover.


**Situación anterior, que se conserva como registro.** Hasta `5821eba4f`, la batería completa en la carpeta principal
(con los datos locales no versionados) daba **23 fallos**, todos de este fichero: 7348 pasaban en `8a8dbbb82` y
7489 en `5821eba4f`, con 13 omitidos.

| Comprobación | Resultado |
|---|---|
| El mismo fichero sobre `8a8dbbb82`, `209ee3028` y `5821eba4f` | los mismos 23 identificadores fallan y 6 pasan |
| Causa (`tools/rover_post_reboot_close.py:150`) | la herramienta exige `PASSIVE_SCOPE_POLICY_ENABLED = True`. Los tests se escribieron con la política activa (`99a9ece10`) y la política se cerró a propósito (`835702e64`). La herramienta se niega (`VehicleBusy: Policies changed`), que es el comportamiento correcto |
| Por qué no aparecían en la consolidación | fuera de la carpeta principal esos tests se omiten por falta de los datos locales (`runtime/`) |

**Tratamiento, sin cambiar la política:** el fichero separa dos grupos.

| Grupo | Qué comprueba | Cuándo se ejecuta |
|---|---|---|
| **A. Rechazo seguro con la política actual** | que la constante sigue en `False` en el código; que `prepare` se niega sin escribir nada; que `apply` se niega antes de escribir la intención, aunque reciba una autorización bien formada, vigente y de este arranque; que la reserva, la sesión (`UNCONFIRMED`) y los guardas no cambian | siempre |
| **B. Los 23 tests originales del cierre** | el comportamiento completo del cierre cuando la política estaba activa | solo con `TFG_RESEARCH_PASSIVE_POLICY=1`, y solo dentro del sandbox del test |

**Garantías del entorno de investigación (B):**
- directorios de cerrojos y sesiones temporales;
- Docker sustituido por un stub que solo responde a `docker inspect`;
- backend prohibido;
- la política se pone a `True` solo en la memoria del proceso de test, con `monkeypatch`, y el fixture comprueba que
  los cerrojos están dentro del sandbox. La constante del código no se toca.

Sin la variable, los 23 se omiten con un motivo explícito (no es un skip indiscriminado: solo esos tests, con un
único marcador). Con la variable pasan los 32.

**Resultado actual del fichero:**

```bash
.venv/bin/python -m pytest -q tests/test_rover_post_reboot_close.py
```
→ 9 pasan, 23 se omiten (B).

```bash
TFG_RESEARCH_PASSIVE_POLICY=1 .venv/bin/python -m pytest -q tests/test_rover_post_reboot_close.py
```
→ 32 pasan.

**El cierre posterior al reinicio del rover sigue fuera de uso** mientras la política sea `False`. Retirar la
herramienta sigue siendo una opción, pendiente de decidir.

## 6. Mejoras opcionales o visuales (P3)

- **rediseño estético del visor (pendiente, 7/12/2026)**: el rediseño de `f69537b29` funciona, pero Joel lo ve
  «muy IA». Falta que decida el estilo (referencia visual) antes de rehacerlo; las historias HU-01..HU-15 no cambian;
- más vistas en el visor;
- gráficos adicionales;
- tableros de Opik en línea;
- carga en PlotJuggler;
- empaquetado para estudiantes.

No cambian los resultados ni las garantías.
