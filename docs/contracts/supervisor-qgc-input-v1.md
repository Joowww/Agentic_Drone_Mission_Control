# Entrada QGroundControl `.plan` del Supervisor (`tfg.supervisor-qgc-input/1`)

Estado: implementado (`multiagent/supervisor/qgc_input.py`), probado offline (`tests/test_supervisor_qgc_input.py`).

## 1. Qué es

Una alternativa a la petición en texto: el operador entrega uno o varios ficheros `.plan` de QGroundControl (uno por
vehículo) y el Supervisor planifica a partir de ellos. **No es un segundo planificador.** El fichero se traduce a la
misma intención (`tfg.multiagent.supervisor-intent/1`) que produce el texto, con `source = QGC_PLAN_FILE`. A partir de
ahí todo es igual:
- el grafo del Supervisor;
- los agentes DroneAgent y RoverAgent;
- los exportadores estrictos;
- los validadores por vehículo y global;
- el manifiesto y la autorización por vehículo.

## 2. Cadena

| Paso | Código reutilizado | Qué hace |
|---|---|---|
| 1. Lectura | `inputs/qgroundcontrol_adapter.load_qgroundcontrol_plan` | estructura, versiones (fichero 1, misión 2), marcos, altitudes, `ComplexItem`, geocerca y puntos de reunión |
| 2. Marco local | `multiagent/mission_inputs.from_mission_definition` | WGS84 → marco del sitio, punto final de retorno, referencia de altitud, sitio ajeno |
| 3. Puntos | `multiagent/site_points.resolve_point` | la única regla de correspondencia entre coordenadas y puntos declarados, con la tolerancia del contexto |
| 4. Intención | `qgc_input.import_plans` | una intención por flota, o `REJECTED` con todos los hallazgos |
| 5. Plan | `Supervisor.plan(..., structured_intent=...)` | el grafo sin cambios; la ingesta estructurada solo sustituye la lectura del texto |

## 3. Qué se admite

| Elemento | Dron (multirrotor) | Rover (MAV_TYPE 10) |
|---|---|---|
| Firmware | ArduPilot (3) | ArduPilot (3) |
| Comandos | `TAKEOFF` (22), `DO_CHANGE_SPEED` (178), `WAYPOINT` (16), `LAND` (21), `RTL` (20) | `DO_CHANGE_SPEED`, `WAYPOINT`, `RTL` |
| Punto de partida | un `planned_takeoff` declarado, que identifica al dron | el `rover_start` declarado |
| Puntos de paso | cada uno, un punto `poi` declarado (tolerancia `coordinate_match_tolerance_m`) | igual |
| Altitud | una sola altitud, ≤ `vertical_limits.max_altitude_m` del sitio | 0 en todos los puntos |
| Velocidad | registrada; no se transporta (se vuela la velocidad declarada del perfil) | una sola; se trata como límite declarado por el operador (solo puede reducir el del escenario) |

El vehículo se puede indicar (`--qgc-plan drone_01=FICHERO`); si no, lo identifica el punto de partida. Si se indica y
no coincide con su punto de partida, se rechaza.

## 4. Qué se rechaza, siempre de forma explícita

`REJECTED` no crea directorio de misión: no hay nada que aprobar.

| Hallazgo | Causa |
|---|---|
| `UNSUPPORTED_VEHICLE_TYPE`, `UNSUPPORTED_FIRMWARE` | ala fija, VTOL, PX4… |
| `UNSUPPORTED_COMMAND` | cualquier otro comando, incluidos `LOITER_TIME`, cámara y `ComplexItem` (el lector solo los saltaría con un aviso) |
| `QGC_PLAN_INVALID`, `QGC_PLAN_UNREADABLE` | JSON, extensión, versión, geocerca o puntos de reunión con contenido, altitud ambigua… |
| `HOME_NOT_DECLARED`, `HOME_DOES_NOT_MATCH_VEHICLE`, `VEHICLE_NOT_IDENTIFIED` | punto de partida no declarado o de otro vehículo |
| `WAYPOINT_NOT_A_DECLARED_POINT`, `WAYPOINT_REPEATED` | un punto de paso que no es un punto declarado; nunca se aproxima |
| `OUTSIDE_SITE_GEOREFERENCE` | misión de otro sitio |
| `ALTITUDE_ABOVE_SITE_LIMIT`, `ALTITUDE_PROFILE_NOT_REPRESENTABLE`, `ALTITUDE_REFERENCE_NOT_COMPARABLE`, `ALTITUDE_DIFFERS_BETWEEN_PLANS`, `ROVER_ALTITUDE_NOT_GROUND` | altitudes que el Supervisor no puede volar tal cual |
| `ROVER_SPEED_PROFILE_NOT_REPRESENTABLE` | varias velocidades en la ruta del rover |
| `VEHICLE_REPEATED`, `MORE_THAN_ONE_ROVER_PLAN`, `AERIAL_POINT_IN_TWO_FILES`, `NO_OBJECTIVE`, `NO_QGC_PLAN` | conflictos de flota |

Lo que el fichero admite pero el escenario no permite lo decide el Supervisor como con el texto. Por ejemplo, una
velocidad del rover superior a la declarada da `NEEDS_CLARIFICATION` (`STATED_GROUND_LIMIT_ABOVE_DECLARED`).

## 5. Los agentes pueden proponer cambios

El fichero es una petición. Los agentes pueden repartir de nuevo los sectores o reordenar puntos, y cada diferencia
queda registrada en `deviations`:
- `ORDER_CHANGED`;
- `POINTS_REASSIGNED`;
- `VEHICLE_NOT_ASSIGNED`;
- `GROUND_ORDER_CHANGED`;
- `GROUND_SPEED_CHANGED`.

Lo que se valida y se aprueba es el plan propuesto, no el fichero.

## 6. Trazabilidad

**Ficheros en el directorio de misión:**

| Fichero | Contenido |
|---|---|
| `inputs/qgc/NN-<vehículo>.plan` | copia de solo lectura de cada fichero original; su SHA-256 se comprueba frente al leído |
| `inputs/qgc-import.json` | ver la lista siguiente |
| `request.json` | `structured_intent` e `intent_provenance` (`source`, ficheros con hash, `intent_sha256`) |
| `decisions.json` | primera decisión `INTENT_FROM_STRUCTURED_INPUT` |

**Contenido de `inputs/qgc-import.json`:**
- el esquema `tfg.supervisor-qgc-input/1`;
- el hash de cada fichero y su correspondencia con los puntos declarados;
- la intención y `intent_sha256`;
- lo que no se transporta (`not_carried`);
- las desviaciones;
- `manifest_sha256`.

**Cadena comprobable:** hash del fichero → `qgc-import.json` → `intent_sha256` = `manifest.intent_sha256` →
`manifest_sha256`.

## 7. Límites de seguridad

- Solo preparación:
  - `movement_authorized: false` y `commands_sent: 0`;
  - no se crean aprobaciones;
  - el manifiesto es el ordinario y sigue el camino normal de autorización firmada (hoy deshabilitada en este
    equipo).
- No se habilita AUTO ni REAL_SITL. El `.plan` de entrada nunca se carga en un vehículo: los `.plan` del manifiesto
  son los que generan los exportadores del proyecto.
- La ingesta estructurada solo admite fuentes deterministas conocidas (`QGC_PLAN_FILE`). Se bloquea si se combina con
  una intención de modelo o con la inferencia jerárquica. Una intención con otra fuente da
  `STRUCTURED_INTAKE_REJECTED`.

## 8. Ejemplo reproducible

Ficheros de ejemplo: `multiagent/fixtures/supervisor/qgc_input/`. Son los `.plan` que el propio Supervisor genera para
la petición de referencia en texto.

```bash
.venv/bin/python -m multiagent.supervisor plan \
  --scenario multiagent/fixtures/supervisor/sitl_joint_native.scenario.json --out /tmp/tfg-qgc \
  --qgc-plan multiagent/fixtures/supervisor/qgc_input/drone_01.plan \
  --qgc-plan multiagent/fixtures/supervisor/qgc_input/drone_02.plan \
  --qgc-plan multiagent/fixtures/supervisor/qgc_input/rover_01.plan
```

**Resultado esperado:**
- `"status": "PLANNED"` y `"deviations": []`;
- los `.plan` regenerados son idénticos byte a byte a los de entrada (ida y vuelta).

Con un fichero no admitido, la orden devuelve el código 3 y `"status": "REJECTED"` con los hallazgos.
