# Manual de instalación, ejecución y demostraciones

Todos los comandos se ejecutan desde la raíz del repositorio, en la rama `main`. Cada procedimiento se clasifica así:

| Clase | Significado |
|---|---|
| **Solo lectura** | no arranca procesos de simulación ni modifica la evidencia; escribe, como mucho, en un directorio de salida nuevo |
| **Inferencia** | llama a un proveedor de modelos ya disponible; no arranca ni instala servidores |
| **Simulación** | podría arrancar vehículos simulados; exige autorizaciones explícitas y, hoy, está bloqueado (§10) |

Este repositorio no contiene ningún procedimiento para hardware físico.

## 1. Preparación del entorno

**Requisitos:** Linux x86_64 (verificado en Ubuntu sobre WSL2), Python 3.14 (verificado con 3.14.7; Ubuntu 24.04 no lo incluye, se puede instalar con `uv python install 3.14`), `git`. Docker solo hace falta para la
simulación.

```bash
python3.14 -m venv .venv     # Python 3.14 (p. ej. uv python install 3.14)
.venv/bin/python -m pip install -r requirements-dev.txt -c constraints-verified.txt
```

**Dependencias:**
- `requirements.txt` declara las dependencias directas: LangGraph, pydantic, MCP, PyYAML, `langchain-ollama` y
  `cryptography`.
- `requirements-dev.txt` añade las herramientas de pruebas.
- `requirements-observability.txt` es opcional (Opik, OpenTelemetry).
- `constraints-verified.txt` fija las versiones verificadas.

**Variables de entorno:** ninguna es obligatoria. Las opcionales:

| Variable | Uso |
|---|---|
| `TFG_PLANNING_INFERENCE=1` y `TFG_PLANNING_PROVIDER=ollama\|eetac\|aida-qwen` | activar la inferencia jerárquica |
| `TFG_LLM_PROVIDER=ollama-local\|eetac\|aida` | elegir el proveedor de `--llm-intent` y de Hermes |
| `EETAC_API_KEY_FILE`, `AIDA_TOKEN_FILE` | credenciales, en ficheros fuera del repositorio con permisos `600` |
| `TFG_OPERATOR_TRUST_STORE` | almacén de confianza de operadores; hoy no se acepta en este equipo (§10) |

## 2. Pruebas

**Clase:** solo lectura.

```bash
.venv/bin/python -m pytest -q
```

**Resultado esperado** (consolidación del 29/11/2026, ver [CONSOLIDACION_REPOSITORIO.md](CONSOLIDACION_REPOSITORIO.md)):
- todo pasa;
- los tests que se saltan son, sobre todo, los que necesitan artefactos locales ignorados por Git (resultados de
  simulación del subsistema rover), credenciales remotas (`TFG_REMOTE_PROVIDER_TESTS=1`) o una sesión real de Hermes
  (`TFG_RUN_HERMES_SESSION=1`).

**Subconjuntos útiles:**

```bash
.venv/bin/python -m pytest -q tests/test_operator_auth.py tests/test_plan_hold.py tests/test_task_observer.py \
  tests/test_observation_adaptation.py tests/test_mission_adaptation.py tests/test_mission_observation.py
.venv/bin/python -m pytest -q -k "supervisor or multi_vehicle or agents_sitl or executor"
```

## 3. Modo offline: planificación determinista

**Clase:** solo lectura. Escribe en `--out`.

```bash
TEXT="Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el rover visita tres puntos terrestres a 0,5 m/s como máximo, con tramos de 6 m como máximo, sin volver al origen."
.venv/bin/python -m multiagent.supervisor plan \
  --scenario multiagent/fixtures/supervisor/sitl_joint_native.scenario.json --out /tmp/tfg-plan --text "$TEXT"
```

**Resultado esperado:** `"status": "PLANNED"` y un `mission_id` `SUP-…`.

**Contenido de `/tmp/tfg-plan/SUP-…/`:**

| Fichero | Contenido |
|---|---|
| `manifest.json` | vehículos, tareas, dependencias y SHA-256 |
| `plans/drone_1.plan`, `drone_2.plan`, `rover.plan` | los planes de QGroundControl |
| `decisions.json` | las decisiones del Supervisor |
| `agents/messages.jsonl` | los mensajes entre agentes |
| `proposal.json` | `movement_authorized: false` |

**Otras peticiones:**
- pedir 1,5 m/s para el rover produce `NEEDS_CLARIFICATION`: el límite del escenario nunca se amplía;
- en `missions/` hay ejemplos de `.plan` y de misiones JSON del menú interactivo (`python main.py`).

**Entrada desde ficheros `.plan` de QGroundControl** (en lugar del texto, uno por vehículo):

```bash
.venv/bin/python -m multiagent.supervisor plan \
  --scenario multiagent/fixtures/supervisor/sitl_joint_native.scenario.json --out /tmp/tfg-qgc \
  --qgc-plan multiagent/fixtures/supervisor/qgc_input/drone_01.plan \
  --qgc-plan multiagent/fixtures/supervisor/qgc_input/drone_02.plan \
  --qgc-plan multiagent/fixtures/supervisor/qgc_input/rover_01.plan
```

**Resultado esperado:**
- `"status": "PLANNED"` y `"deviations": []`;
- `inputs/qgc-import.json` enlaza el hash de cada fichero con la intención y el manifiesto.

**Detalles:**
- el vehículo se puede fijar con `--qgc-plan drone_01=FICHERO`;
- un fichero no admitido (otro comando, PX4, un punto no declarado, una altitud por encima del límite…) devuelve el
  código 3 con `"status": "REJECTED"` y no crea misión.

Contrato: [`docs/contracts/supervisor-qgc-input-v1.md`](contracts/supervisor-qgc-input-v1.md).

**Flujo integrado sin ejecución:**

```bash
.venv/bin/python -m multiagent.supervisor.agents_sitl --out /tmp/tfg-agents --mode OFFLINE_VALIDATION
```

**Resultado esperado** (en `integrated-result.json`):
- `status` `VALIDATED_NOT_AUTHORIZED`;
- `commands_sent` 0.

El modo `SIMULATED_ADAPTERS` ejecuta el coordinador real sobre el adaptador determinista: cinemática, no física.

## 4. Inferencia local opcional

**Clase:** inferencia.

**Requisito:** Ollama ya en marcha (`127.0.0.1:11434`), sirviendo `qwen3-4b-instruct-64k:latest`. No se instala ni se
arranca nada desde el repositorio.

```bash
TFG_PLANNING_INFERENCE=1 TFG_PLANNING_PROVIDER=ollama TFG_PLANNING_MODEL=qwen3-4b-instruct-64k:latest \
  .venv/bin/python -m multiagent.supervisor plan \
  --scenario multiagent/fixtures/supervisor/sitl_joint_native.scenario.json --out /tmp/tfg-llm --text "$TEXT"
```

**Variables opcionales** (`multiagent/supervisor/planning_runtime.py`):

| Variable | Valor por defecto |
|---|---|
| `TFG_PLANNING_ENDPOINT` | — |
| `TFG_PLANNING_TIMEOUT_S` | 8 |
| `TFG_PLANNING_RETRIES` | 0 |
| `TFG_PLANNING_MAX_CALLS` | 12 |
| `TFG_PLANNING_REPLAN` | 1 |

`TFG_PLANNING_PROVIDER` admite `ollama`, `eetac` o `aida-qwen`. La opción `--llm-intent` pide solo la interpretación
de la intención al proveedor de `TFG_LLM_PROVIDER`.

**Resultado esperado:**
- se registran las llamadas en `inference/` (modelo, duración, tokens, hashes y estado);
- los validadores deciden igual que sin modelo;
- si el proveedor no responde, el flujo se **bloquea** con `PROVIDER_ERROR`: no hay sustitución silenciosa.

**Opciones y proveedores remotos:**
- **Hermes y MCP:** ver `docs/hermes-supervisor-providers.md`. El servidor MCP (`python -m
  multiagent.supervisor.mcp_server`) solo ofrece planificación y consulta.
- **EETAC y AIDA:** necesitan su credencial y, en el caso de EETAC, la VPN de la universidad. Su estado está en
  `docs/providers-aida-status.md`.

**Snapshot de misión para SafeFlight** (solo lectura; misión del primer vuelo y su ejecución REAL_SITL registrada):

```bash
.venv/bin/python -m multiagent.supervisor.safeflight_mission export \
  --mission evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission \
  --run evaluation/first_agent_sitl_flight_20261128/runs/SUP-20261128T143626Z-cfd65e71bf__EXE-240672bc97e8 \
  --approvals evaluation/first_agent_sitl_flight_20261128/approvals --out /tmp/sf/completed.json
```

**Resultado esperado:**
- `"mission_state": "COMPLETED"`, con los tres vehículos `COMPLETED`;
- sin `--run`, la misma misión sale `PLANNED`.

**Publicación para SafeFlight en un directorio de intercambio** (lo crea el operador; nunca se supone una ruta):

```bash
mkdir -p /tmp/sf-exchange
.venv/bin/python -m multiagent.supervisor.safeflight_exchange publish --exchange-dir /tmp/sf-exchange \
  --mission evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission
.venv/bin/python -m multiagent.supervisor.safeflight_exchange read --exchange-dir /tmp/sf-exchange
```

**Resultado:** `current.json` se reemplaza de forma atómica y SafeFlight lee solo ese fichero (contrato, §8).
Por defecto solo lo puede leer la cuenta que publica (`0600`). Si SafeFlight lee con otra cuenta, añadir
`--file-access group` o `--file-access everyone`; en carpetas de Windows (`/mnt/c`) mandan las ACL de la carpeta
(contrato, §8.1).

Contrato: [`docs/contracts/safeflight-mission-v1.md`](contracts/safeflight-mission-v1.md).

## 5. Visor

**Clase:** solo lectura.

```bash
.venv/bin/python -m mission_control viewer --port 8765
```

Abrir `http://127.0.0.1:8765/story.html`.

**Selector de la página:**

| Grupo | Contenido |
|---|---|
| **Demo para Toni** | **A:** replay del vuelo REAL_SITL `EXE-240672bc97e8`. **B:** misión generada con LLM. **C:** replanificación generativa. **D1** y **D2:** benchmarks |
| **Observación y adaptación** | líneas temporales `tfg.mission-observation/1`, ciclos del motor de adaptación (nominal, A y B) y comparación nominal frente a adaptada |
| **Retención del plan** | intervención recomendada, retención solicitada, retención activa y nuevo inicio bloqueado |
| **Todas las evidencias registradas** | el resto de las ejecuciones |

**Ejecuciones SITL multivehículo:** la vista clásica (`index.html`) las muestra si se indica su carpeta:

```bash
TFG_MULTI_VEHICLE_RUNS=evaluation/first_agent_sitl_flight_20261128/runs:evaluation/multivehicle_sitl_runs/runs \
  .venv/bin/python -m mission_control viewer --port 8765
```

## 6. Replay y verificación de ejecuciones registradas

**Clase:** solo lectura.

```bash
.venv/bin/python -m multiagent.supervisor.sitl_verify \
  evaluation/first_agent_sitl_flight_20261128/runs/SUP-20261128T143626Z-cfd65e71bf__EXE-240672bc97e8 \
  --mission evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission \
  --telemetry evaluation/first_agent_sitl_flight_20261128/telemetry/EXE-240672bc97e8
```

**Resultado esperado:** `"global": "COMPLETED"`, `"verified": true` y 22/22 comprobaciones.

**Sellos de la evidencia:**

```bash
(cd evaluation/first_agent_sitl_flight_20261128 && sha256sum -c --quiet SHA256SUMS && echo OK)
for d in evaluation/*/; do [ -f "$d/SHA256SUMS" ] && (cd "$d" && sha256sum -c --quiet SHA256SUMS >/dev/null 2>&1 || echo "FALLO $d"); done
```

Dos sellos del subsistema rover no se verifican en un clon limpio. Uno enumera artefactos ignorados por Git; el otro,
artefactos que nunca se versionaron (detalle en [CONSOLIDACION_REPOSITORIO.md](CONSOLIDACION_REPOSITORIO.md) §5).

**Observación y adaptación**, regeneradas en carpetas nuevas:

```bash
.venv/bin/python -m multiagent.supervisor.observation_scenarios --out /tmp/tfg-obs
.venv/bin/python -m multiagent.supervisor.adaptation_scenarios --out /tmp/tfg-adapt
.venv/bin/python -m multiagent.supervisor.task_observer_examples --out /tmp/tfg-observer
```

**Resultados esperados:**
- `adaptation_scenarios`: nominal `CONTINUE_MONITORING`, A `NEW_VERSION_PENDING_REVIEW`, B `REJECT_INFEASIBLE`;
- `task_observer_examples`: reproduce sobre el vuelo sellado y sobre el fallo controlado `EXE-f94c6caa37fc` las
  respuestas del motor y la continuidad de V1 (A, A, A, C y C, B, B).

**Observación MAVLink de solo lectura** sobre el vuelo sellado (la carpeta `--out` debe ser nueva; el directorio de
intercambio lo crea el operador):

```bash
mkdir -p /tmp/sf-exchange
.venv/bin/python -m multiagent.supervisor.live_observation replay \
  --mission evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission \
  --run evaluation/first_agent_sitl_flight_20261128/runs/SUP-20261128T143626Z-cfd65e71bf__EXE-240672bc97e8 \
  --telemetry evaluation/first_agent_sitl_flight_20261128/telemetry \
  --at 2026-11-28T14:44:10+00:00 --out /tmp/obs-replay --exchange-dir /tmp/sf-exchange
```

**Resultado esperado:** 6 registros `REPLAY_RECORDED_SITL`, los dos drones `RUNNING` y el rover `NOT_STARTED`, y
`/tmp/sf-exchange/observation.json` con `REPLAY_OBSERVATION`. La escucha en vivo (`listen --udp …`) está preparada
pero no se ha ejecutado contra SITL ([contrato](contracts/live-observation-v1.md) §8–9).

**Replay a ritmo de los tres vehículos para SafeFlight.** Clase: solo lectura; no arranca nada ni envía nada.

```bash
mkdir -p /tmp/sf-exchange && chmod 700 /tmp/sf-exchange
.venv/bin/python -m multiagent.supervisor.observation_replay play \
  --flight evaluation/first_agent_sitl_flight_20261128 --execution EXE-240672bc97e8 \
  --mission evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission \
  --exchange-dir /tmp/sf-exchange --speed 0.5 --interval 1 --from 35 --with-mission
.venv/bin/python -m multiagent.supervisor.observation_replay inspect --exchange-dir /tmp/sf-exchange
```

**Resultado esperado:**
- antes de empezar, 36 comprobaciones de integridad y coherencia de la grabación; si falla una, no se publica nada;
- `current.json`: el registro histórico reverificado (`HISTORICAL_RECORD`, los tres `COMPLETED`), una sola vez;
- `observation.json`: una vista por segundo durante unos 3 min (100 s de vuelo a media velocidad), siempre
  `REPLAY_OBSERVATION`, con las horas de publicación en `timestamp` y las originales en `observation.replay_clock`;
- los drones pasan a `RUNNING`, aterrizan y solo son `COMPLETED` tras la decisión `RESULT` del coordinador; el
  rover llega a `RUNNING` y nunca a `COMPLETED` en la observación (no hay informe de finalización de confianza);
- Ctrl+C para en cualquier momento sin dejar ficheros a medias.

Detalles en el [contrato](contracts/live-observation-v1.md) §10, y cómo compartirlo con SafeFlight en Windows en
[PROCEDIMIENTO_SAFEFLIGHT_WINDOWS.md](PROCEDIMIENTO_SAFEFLIGHT_WINDOWS.md).

## 7. Evaluación científica

**Clase:** solo lectura. Regenera tablas y gráficos a partir de las trazas, sin llamadas de red.

```bash
.venv/bin/python -m pip install matplotlib==3.10.7 numpy==2.5.5
R=$(mktemp -d); mkdir -p $R/historical
tar -xzf evaluation/agent_strategy_20261128/sources/historical-trials.tar.gz -C $R/historical
tar -xzf evaluation/agent_strategy_20261128/sources/new-run.tar.gz -C $R
.venv/bin/python -m experiments.agent_strategy.analyze --run $R/run --existing $R/historical --out $R/analysis
```

El protocolo completo, los bloques nuevos con inferencia y los controles de fallo están en
`docs/AGENT_STRATEGY_EVALUATION.md`.

## 8. Autorización de operador

**Comprobar el estado:** solo lectura.

```bash
.venv/bin/python -m multiagent.supervisor.operator_auth status
```

**Resultado esperado en este equipo:**
- `"operational_authorization": "DISABLED"`;
- bloqueos: `WSL_INTEROP_ENABLED`, `PROCESS_USER_IN_DOCKER_GROUP`, `PROCESS_USER_CAN_SUDO` y
  `TRUST_STORE_NOT_CONFIGURED`.

**Revisión que haría el operador:** solo lectura.

```bash
.venv/bin/python -m operator_console review \
  --mission evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission \
  --action APPROVE_START --vehicle drone_01 --execution EXE-000000000001 --out /tmp/tfg-review
```

**Firmar** (`python -m operator_console sign`):
- exige una terminal interactiva, la frase exacta y una clave cifrada fuera del proyecto;
- mientras la autorización esté deshabilitada, ningún consumidor acepta la firma.

**Ejemplo completo con una clave efímera de prueba:**

```bash
.venv/bin/python -m experiments.operator_auth_demo.build --out /tmp/tfg-auth-example
```

## 9. Inventario del código

**Clase:** solo lectura.

```bash
.venv/bin/python -m tools.repo_inventory              # resumen por estado
.venv/bin/python -m tools.repo_inventory --markdown   # tabla completa (apéndice de INVENTARIO_TECNICO.md)
```

## 10. Preparación de SITL

**Clase:** simulación. **Hoy está bloqueada.**

**Procedimiento previsto** (`tools/multivehicle_sitl/demo.sh`):
1. crear una copia de trabajo de la misión fuera del repositorio;
2. exigir las tres autorizaciones **firmadas** `APPROVE_START` de esa ejecución;
3. arrancar el contenedor `tfg-multivehicle-sitl`: sin red, con 2 ArduCopter y 1 ArduRover;
4. ejecutar la misión conjunta;
5. parar el contenedor;
6. verificar la ejecución nueva.

**Estado actual:** el script comprueba primero `operator_auth status` y termina sin arrancar nada:

```
NOT STARTED: operational authorization is DISABLED on this host
```

**Para habilitarlo** (`docs/contracts/operator-authorization-v1.md` §8):
- una cuenta de operador separada y un almacén de confianza que sea propiedad de esa cuenta;
- ejecutor sin `docker` ni `sudo` y sin interoperabilidad WSL, o en una máquina aparte;
- la imagen del contenedor con `cryptography` y el almacén montado;
- una revisión de seguridad.

No se debe rebajar ningún bloqueo para lanzar una demo: las ejecuciones ya registradas se muestran con el visor (§5)
y se reverifican con `sitl_verify` (§6).

**Otros caminos del simulador:**
- El simulador ROS 2 y Gazebo del subsistema rover (`tools/simulation_lifecycle.py`) tiene su propio ciclo de vida
  protegido, con autorizaciones por paso. Está documentado en `docs/simulation-*.md` y `docs/rover-*.md`.
- Gazebo Harmonic está en NO-GO en la configuración probada.
- `documentation/COMMANDS_CHEATSHEET.md` y `documentation/DEMO_GUIDE.md` son históricos y **no deben ejecutarse**.

## 11. Diagnóstico de errores

| Síntoma | Causa habitual | Acción |
|---|---|---|
| `ModuleNotFoundError` | entorno sin instalar o comando fuera de la raíz | §1; ejecutar desde la raíz o con `PYTHONPATH=$PWD` |
| Tests saltados con «needs gitignored local artifacts» | faltan resultados locales del simulador del rover | esperado en un clon limpio o en un worktree |
| `PROVIDER_ERROR` / `NO_MODEL_INTENT` | proveedor no disponible, sin VPN o sin credencial | el flujo se bloquea por diseño; usar el proveedor `none` |
| `OPERATOR_TRUST_NOT_ENABLED` | autorización operativa deshabilitada en este equipo | §8; no hay que rebajar el bloqueo |
| `OPERATOR_SIGNATURE_REQUIRED` | aprobación sin firma (formato anterior) | la evidencia histórica se conserva, pero no sirve como autorización |
| `PLAN_ON_HOLD` / `PLAN_HOLD_STATE_INVALID` | retención activa o registro de retención dudoso | lo decide un operador autenticado; un registro dañado falla cerrado |
| `MANIFEST_SUPERSEDED` | la versión del plan fue sustituida | aprobar la versión nueva |
| Visor vacío en una vista SITL | falta `TFG_MULTI_VEHICLE_RUNS` | §5 |
| `sha256sum` falla en una de las dos carpetas del rover señaladas | artefactos no versionados | situación conocida; consultar la consolidación §5 |
