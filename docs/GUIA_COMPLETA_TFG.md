# Guía general del proyecto

**Repositorio:** `Agentic_Drone_Mission_Control`, rama `main` consolidada el 29/11/2026.

**Otros documentos de esta serie:**
- [inventario técnico](INVENTARIO_TECNICO.md);
- [manual de instalación y demostraciones](MANUAL_INSTALACION_Y_DEMOS.md);
- [evaluación científica](EVALUACION_CIENTIFICA.md);
- [estado final y pendientes](ESTADO_FINAL_Y_PENDIENTES.md);
- [integración con SafeFlight](INTEGRACION_SAFEFLIGHT.md);
- [consolidación del repositorio](CONSOLIDACION_REPOSITORIO.md).

**Cómo leer las afirmaciones:** cada afirmación indica su grado de evidencia, con cuatro niveles:

| Nivel | Significado |
|---|---|
| **Demostrado en SITL** | existe una ejecución registrada en ArduPilot SITL, sellada y reverificable |
| **Demostrado offline** | el código real se ha ejecutado sin vehículos (adaptador determinista, replay o datos sintéticos etiquetados) |
| **Implementado** | existe código con pruebas, sin ejecución integrada |
| **Pendiente** | no existe todavía |

## 1. Objetivo del TFG

Diseñar, implementar y evaluar un sistema de control de misiones para una flota heterogénea (dos multirrotores
ArduCopter y un vehículo terrestre ArduRover), en un escenario de agricultura de precisión. En él:
- la **planificación** la realiza una arquitectura jerárquica de agentes, con apoyo opcional de un modelo de lenguaje;
- la **validación** es determinista e independiente del modelo;
- la **autorización** corresponde exclusivamente a un operador humano identificado;
- la **ejecución** se realiza en simulación ArduPilot SITL, con trazabilidad completa de cada decisión.

## 2. Problema que resuelve

Los planificadores basados en LLM generan planes plausibles sin garantías de factibilidad ni de seguridad. Los
sistemas multivehículo, además, añaden dependencias entre tareas, identidades MAVLink que no deben confundirse y
estados que cambian durante la ejecución.

El proyecto separa cuatro responsabilidades que en muchos prototipos aparecen mezcladas:

| Responsabilidad | Quién la ejerce |
|---|---|
| **Proponer** | Supervisor y especialistas, con o sin LLM |
| **Validar** | validadores deterministas, por vehículo y globales |
| **Autorizar** | el operador, mediante un registro vinculado al plan exacto |
| **Ejecutar y observar** | el coordinador multivehículo sobre MAVLink, con admisión en vivo y verificación de finalización |

Ninguna capa puede asumir las atribuciones de otra. En particular, un LLM no puede aprobar ni ejecutar.

## 3. Casos de uso

1. **Inspección agrícola conjunta.**
   - **Petición:** «inspección con dos drones y un rover».
   - **Reparto:** la zona aérea se divide en sectores, un sector por dron; el rover visita puntos terrestres con
     límites de velocidad y de tramo.
   - **Planes:** se genera un `.plan` de QGroundControl por vehículo, más un manifiesto con sus hashes.
2. **Dependencia aire-suelo.** El rover solo se libera cuando el dron predecesor ha **completado** su tarea, y la
   finalización la confirma la evidencia de telemetría.
3. **Replanificación ante un rechazo.** Un tramo del rover supera su límite. El especialista propone otro orden de
   puntos, el validador independiente lo revisa y el Supervisor acepta una revisión nueva, que requiere autorización
   nueva.
4. **Adaptación ante una incidencia durante la misión.** Un dron deja de estar disponible:
   - se conservan las tareas completadas y se reasignan solo las pendientes;
   - la versión anterior queda sustituida de forma persistente;
   - la versión nueva queda pendiente de autorización.
5. **Bloqueo ante incertidumbre.**
   - **Telemetría incompleta o caducada:** produce una intervención, nunca una autorización.
   - **Retención de un plan invalidado:** bloquea nuevos inicios.

## 4. Arquitectura general

```
 operador (texto) ──► [Hermes + MCP de solo planificación]      (opcional)
          │                     │
          ▼                     ▼
 ┌─────────────── Supervisor (LangGraph) ────────────────┐   proveedor LLM opcional:
 │ intención · sectores · delegación · dependencias        │◄─ none | ollama (Qwen) |
 │ DroneAgent_drone_01 · DroneAgent_drone_02 · RoverAgent  │   eetac | aida (OpenAI-compatible)
 └──────────────┬──────────────────────────────────────────┘
                ▼
   validadores deterministas (vehículo y global) ─► .plan QGC + manifiesto (SHA-256)
                ▼
   autorización del operador (tfg.operator-authorization/1, Ed25519)   ◄── deshabilitada en este equipo
                ▼
   coordinador multivehículo (multi_vehicle.run_mission)
     · retención de plan (tfg.plan-hold/1) · admisión en vivo · dependencias · una vez por aprobación
                ▼
   adaptador MAVLink (SYSID 1/2/3, solo loopback) ─► ArduPilot SITL nativo (2× ArduCopter, 1× ArduRover)
                ▼
   telemetría (tlog, eventos) ─► verificación de finalización ─► observador de tareas ─► motor de adaptación
                ▼
   visor web de solo lectura (story.html) · benchmarks · proyección SafeFlight
```

Los componentes y sus rutas están en el [inventario técnico](INVENTARIO_TECNICO.md).

## 5. Tecnologías y versiones

| Ámbito | Tecnología | Versión verificada |
|---|---|---|
| Lenguaje | Python | 3.14.7 (desde v2.1.0; ROS 2 y Gazebo siguen con el Python 3.12 del sistema) |
| Orquestación de agentes | LangGraph (con `langgraph-checkpoint`) | 1.2.12 |
| Modelos de datos y validación | pydantic | 2.13.5 |
| Herramientas para el LLM | MCP (servidor del proyecto), Hermes Agent | `mcp` 2.3.0; Hermes v0.22.2 |
| Inferencia local opcional | Ollama, modelo `qwen3-4b-instruct-64k:latest` (Qwen3-4B, digest `6ac32928…`) | cliente `ollama` 0.6.3, `langchain-ollama` 1.1.0 |
| Proveedores remotos opcionales | EETAC (Qwen3-Coder-30B) y AIDA (Qwen), protocolo compatible con OpenAI | integrados; ver §8 |
| Autopiloto | ArduPilot SITL: ArduCopter y ArduRover | V4.8.0-dev (`755258db`) |
| Enlace | MAVLink 2 (pymavlink, dentro del contenedor de simulación) | — |
| Planes | QGroundControl `.plan` | QGC 5.1.5 (importación comprobada) |
| Contenedores | Docker | 29.9.3 |
| Criptografía | `cryptography` (pyca), Ed25519 | 50.0.2 |
| Observabilidad | contrato `tfg.obs.event/1` con salidas OTLP/JSON, proyección Opik en dry-run y series PlotJuggler | ver §13 |
| Visor | servidor HTTP de la biblioteca estándar y JavaScript sin dependencias | — |
| Simulación 3D | Gazebo Harmonic con ROS 2 Humble | experimento NO-GO (§14) |

Las versiones exactas de Python están en `constraints-verified.txt`.

## 6. Qué hace cada agente

**Supervisor** (`multiagent/supervisor/graph.py`, grafo LangGraph):
- interpreta la petición;
- contrasta la intención determinista con la del modelo, si se usa;
- consulta el registro de capacidades;
- divide la zona en sectores;
- delega cada sector o ruta en su especialista;
- resuelve dependencias aire-suelo y deconflicción;
- genera los `.plan` y el manifiesto;
- revisa y reconstruye de forma independiente cualquier propuesta de un especialista.

**`DroneAgent_<id>`** (`multiagent/supervisor/agents.py`), una instancia por ArduCopter:
- evalúa su sector: reglas del emplazamiento, altitud, distancia, velocidad, batería con reserva y viento declarado;
- puede proponer una permutación de sus puntos;
- produce un `.plan` ArduCopter (TAKEOFF, waypoints, retorno y LAND).

**`RoverAgent_<id>`:**
- planifica una ruta terrestre multipunto dentro de la zona transitable, con límites de velocidad, de tramo, de
  ruta y de energía;
- tras un rechazo, propone un orden alternativo;
- comprueba sus dependencias (`check_dependencies`);
- produce un `.plan` ArduRover (sin TAKEOFF ni LAND).

**Mensajes:**
- **Formato:** cada intercambio es un mensaje `tfg.agent-message/1` (`docs/contracts/agent-messages-v1.md`), vinculado
  a misión, ejecución, rol, vehículo, tarea y revisión.
- **Registro:** se guarda en `agents/messages.jsonl`, encadenado por hashes.
- **Decisiones:** las del Supervisor quedan en `decisions.json`.

## 7. Cómo funciona la coordinación

1. **Delegación:** el Supervisor asigna a cada especialista un subconjunto de objetivos. Un especialista no puede
   añadir ni quitar objetivos; solo reordenar los suyos.
2. **Validación cruzada:**
   - cada propuesta pasa por el validador del vehículo y por el validador global (separación, dependencias y
     cobertura completa de la petición);
   - el Supervisor no acepta la propuesta tal cual: reconstruye el plan a partir de ella.
3. **Dependencias:** el manifiesto declara relaciones `task_id after task_id`. Por ejemplo, `GROUND_rover_01`
   después de `AIR_drone_02`, por proximidad aire-suelo. El coordinador solo libera la tarea dependiente cuando la
   predecesora está `COMPLETED` con evidencia.
4. **Recuperación:**
   - el coordinador escribe `run.partial.json` tras cada decisión;
   - el motor de adaptación usa un diario SQLite con puntos de control, de modo que una recuperación no repite
     inferencias ni efectos.

## 8. Cómo interviene el LLM

**Activación:** la inferencia es **opcional** y se activa explícitamente (`TFG_PLANNING_INFERENCE=1` y
`TFG_PLANNING_PROVIDER`).
Con el proveedor `none`, todo el sistema funciona de forma determinista. Ollama **no** es una dependencia obligatoria.

**Qué puede proponer el modelo:**
- cantidades, sectores y retorno;
- la propiedad de cada sector;
- el orden de los puntos;
- reparaciones de ruta tras un rechazo.

**Qué no puede hacer:** decidir la validez, aprobar ni ejecutar.

**Fallos:** si un proveedor habilitado falla, por tiempo agotado o por una respuesta inválida, el flujo **se
bloquea**. No hay sustitución silenciosa por heurística, salvo en la estrategia híbrida declarada.

**Registro de cada llamada:**
- proveedor y modelo;
- parámetros: temperatura 0 y semilla 1729;
- duración y tokens;
- hash del prompt y de la respuesta;
- estado (`OK`, `INVALID_RESPONSE` o `PROVIDER_ERROR`).

**Estado de los proveedores:**

| Proveedor | Estado |
|---|---|
| Ollama local (Qwen3-4B) | **demostrado**: inferencias auténticas registradas en `evaluation/generative_planning_20261128` y `evaluation/agent_strategy_20261128` |
| EETAC | **integración implementada**; inferencias registradas el 25/11. El 28/11, la petición autenticada agotó el tiempo |
| AIDA | **integración implementada** con pruebas simuladas; **sin credencial en este equipo y sin inferencia real** |

**Hermes:**
- es la interfaz conversacional opcional;
- llama al servidor MCP de solo planificación (`multiagent.supervisor.mcp_server`), que no expone ninguna
  herramienta de aprobación ni de ejecución.

## 9. Cómo se valida un plan

**Entradas de misión.** El Supervisor acepta dos entradas:
- una petición en texto;
- ficheros `.plan` de QGroundControl, uno por vehículo (`--qgc-plan`).

**Los `.plan` de entrada:**
- se leen con el importador existente y se llevan al marco del sitio;
- cada punto de paso debe ser un punto declarado;
- se convierten en la misma intención que produce el texto (`source = QGC_PLAN_FILE`), así que los agentes y los
  validadores son los mismos;
- se rechaza explícitamente lo que el Supervisor no puede representar: otros comandos, PX4, ala fija, varias
  altitudes, puntos no declarados…;
- los cambios que propongan los agentes respecto al fichero quedan registrados como desviaciones;
- `inputs/qgc-import.json` enlaza el hash del fichero con la intención y el manifiesto.

Contrato: [`supervisor-qgc-input-v1.md`](contracts/supervisor-qgc-input-v1.md).

Una aprobación no es una validación, ni al revés. Se valida en cuatro capas:

| Capa | Qué comprueba |
|---|---|
| **Especialista** | las restricciones de su vehículo |
| **Global** | separación entre vehículos, dependencias, cobertura exacta de la petición y coherencia de los hashes |
| **Despacho** (`plan_dispatch.py`) | las etapas `IMPORTED`, `VALIDATED`, `TRANSFORMED`, `LOADED_AUTO`, `EXECUTED` y `CONFIRMED`, registradas por separado y nunca deducidas unas de otras |
| **Ejecutor** | antes de abrir un enlace vuelve a comprobar los bytes del `.plan`, el manifiesto y la identidad de la flota |

**Los `.plan`:**
- se generan con exportadores estrictos y con su verificador independiente:
  - `inputs/qgc_plan_export.py`, perfil `QGC_PLAN_ARDUCOPTER_V2`;
  - `inputs/qgc_rover_plan_export.py`, perfil `QGC_PLAN_ARDUROVER_V1`;
- se rechaza la exportación cuando falta un dato, como la altitud AMSL del punto de partida, en lugar de
  inventarlo.

**Ejecución:** se ejecuta en modo **GUIDED**: el coordinador envía cada objetivo y observa su alcance. La carga de la
misión en modo **AUTO**, con su lectura de vuelta, está modelada como etapa `LOADED_AUTO`, pero **no está
implementada** como camino de ejecución (§14).

## 10. Cómo se autoriza

**Contrato:** la autorización operativa (`tfg.operator-authorization/1`) es un sobre firmado con Ed25519. Vincula:
- la acción;
- el operador y su clave;
- la misión, la ejecución y el hash del manifiesto;
- la versión del plan y el vehículo exacto;
- un identificador único contra reutilización;
- la emisión y la caducidad.

**Verificación:**
- La verifica el consumidor (`check_approval`) contra un almacén de claves públicas.
- Cada autorización permite **un** inicio, mediante el registro existente `.approval-claims`.
- Las aprobaciones históricas sin firma se conservan como evidencia, pero el sistema actual las rechaza
  (`OPERATOR_SIGNATURE_REQUIRED`).

**Retenciones:**
- Las retenciones de plan (`tfg.plan-hold/1`) bloquean los nuevos inicios de un manifiesto en una ejecución.
- Solo un operador autenticado puede crearlas o retirarlas.
- Un registro dudoso falla cerrado.

**Estado real:** la autorización operativa está **deshabilitada en este equipo**. La interoperabilidad WSL, la
pertenencia a los grupos `docker` y `sudo` y la ausencia de un almacén de confianza propiedad de otra cuenta impiden
separar las credenciales del operador de las de los agentes. El sistema lo detecta (`operator_auth status`) y
rechaza toda ejecución REAL_SITL nueva.

## 11. Cómo se ejecuta en SITL

**Entorno:** un contenedor Docker sin red, solo con loopback, con tres instancias ArduPilot SITL:
- `drone_01`: SYSID 1, puerto TCP 5760;
- `drone_02`: SYSID 2, puerto TCP 5770;
- `rover_01`: SYSID 3, puerto TCP 5780.

**Ejecución de una misión** (`multiagent.supervisor.sitl_run`, dentro del contenedor):
- **admisión en vivo de cada vehículo:** identidad, procedencia SITL, desarmado, pre-arm, GPS, home y EKF, todo
  observado en ese momento;
- el **ejecutor** sigue los waypoints en GUIDED con límites de velocidad;
- la **finalización** solo se confirma con un informe de evidencia de confianza
  (`completion.assess_copter_execution`);
- el **rover** solo empieza cuando ambos drones han completado su tarea.

**Ejecución de referencia:** `EXE-240672bc97e8` (28/11/2026), **demostrada en SITL**:
- misión planificada por el Supervisor y sus agentes y ejecutada con resultado `COMPLETED`;
- 206 comandos entregados y 0 rechazados;
- los tres vehículos dentro de sus límites de velocidad;
- `sitl_verify` 22/22;
- protegida por la etiqueta `baseline/agents-sitl-first-flight-2026-11-28`.

## 12. Cómo se observa y se replanifica

**Contrato:** `tfg.mission-observation/1` describe hechos y decisiones, con:
- su procedencia: `LIVE_MAVLINK`, `REPLAY_RECORDED_SITL`, `REPLAY_RECORDED_SIMULATED`, `OFFLINE_REAL_CODE` o
  `SYNTHETIC`;
- su dominio de reloj: UTC de pared o monotónico.

**Relojes:** en WSL2 el reloj monotónico del adaptador diverge un 4–5 % bajo carga. Solo se sitúan en UTC los relojes
de pared.

**Observador de tareas** (`task_observer.py`):
- clasifica cada campo como observado, derivado, declarado o desconocido;
- nunca deduce que una tarea está completada a partir de un desarme o de una posición;
- un replay no puede pasar por dato vivo.

**Receptor MAVLink de solo lectura** (`live_observation.py`, [contrato](contracts/live-observation-v1.md)):
- recibe tramas en un puerto UDP propio, sin enviar nada, o relee un `tlog` sellado;
- el código fija la clase de la fuente: LIVE, REPLAY, SYNTHETIC o UNKNOWN. UNKNOWN no produce registros;
- separa vehículos por SYSID y componente, y trata duplicados, huecos, retrasos, reinicios y pérdidas de latido;
- registra posición, actitud y cada altitud por separado; la AGL solo sale de datos de terreno o de un telémetro;
- el estado de la tarea lo sigue calculando `task_observer`;
- puede publicar `observation.json` para SafeFlight, separado del histórico `current.json`;
- probado con replay sellado y un socket local; **no con SITL vivo**;
- `observation_replay.py` reproduce a ritmo el vuelo sellado de dos drones y un rover hacia `observation.json`, con
  verificación previa de la grabación y un reloj de reproducción que conserva las horas originales
  ([contrato](contracts/live-observation-v1.md) §10).

**El puente y el motor de adaptación:**
- el puente `tfg.observation-bridge/1` entrega las observaciones al motor `MissionAdaptation`;
- el motor reasigna solo las tareas pendientes;
- respeta las dependencias del rover;
- sustituye la versión anterior;
- deja la nueva pendiente de autorización.

**Grado de demostración:**
- la adaptación está **demostrada offline** con replay y declaraciones etiquetadas;
- con observaciones vivas, el motor responde `INTERVENTION_REQUIRED` por diseño;
- no se cambia la misión de vehículos en movimiento.

## 13. Cómo se visualizan los resultados

**Visor:** `python -m mission_control viewer --port 8765`, página `story.html`. Es de solo lectura y muestra la evidencia
sellada:
- el vuelo SITL histórico, con trayectorias y verificación;
- la planificación y la replanificación con LLM;
- los benchmarks D1 y D2;
- las líneas temporales de observación y adaptación;
- las versiones del plan;
- los estados de retención.

**Observabilidad:**
- el contrato `tfg.obs.event/1` alimenta las exportaciones OpenTelemetry (fichero OTLP/JSON), Opik (dry-run por
  defecto) y PlotJuggler (series);
- son exportaciones offline, no servicios en ejecución.

## 14. Limitaciones actuales

- **Autorización operativa deshabilitada** en el entorno WSL actual (§10). No se pueden lanzar ejecuciones REAL_SITL
  nuevas hasta separar las cuentas.
- **Solo SITL.** No se ha probado hardware físico, y este repositorio no contiene ningún procedimiento para hacerlo.
- **AUTO no implementado:** la ejecución es GUIDED, y la carga y lectura de vuelta de misiones AUTO no tiene camino
  de ejecución.
- **Gazebo Harmonic NO-GO** en la configuración probada:
  - RTF 0,246 con dos drones y un rover;
  - 0,045 con cámaras de gimbal;
  - 0,413 con un solo dron sin cámara.

  Las cámaras virtuales y las fotografías georreferenciadas no tienen soporte de simulación.
- **Observación viva no conectada:** falta el enganche de solo lectura en el adaptador y la ruta REAL del motor de
  adaptación.
- **LLM:**
  - las mejoras medidas son pequeñas y dependen de casos concretos (ver la
    [evaluación científica](EVALUACION_CIENTIFICA.md));
  - el modelo local tarda unas 65 veces más que la heurística.
- **Registros locales:** los registros de retención y de reclamación detectan alteraciones parciales, pero no
  resisten a un atacante local que los borre por completo.
