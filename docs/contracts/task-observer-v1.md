# Observador de tareas acreditado (`tfg.task-observation/1`) y continuidad de V1

**Estado:** implementado en `feature/accredited-task-observer`, desde `integration/observation-adaptation` (`6c446ca99`).

**Código:**
- `multiagent/supervisor/task_observer.py`: el observador, sus tres entradas y el filtro hacia el motor;
- `plan_continuity.py`: la evaluación de V1 y la propuesta `tfg.plan-hold/0`;
- `task_observer_examples.py`: los ejemplos.

**Tests:** `tests/test_task_observer.py`.

**Ejemplos sellados:** `evaluation/task_observer_examples_20261128/`.

**Qué no hace:** solo lee tramas del `tlog` y atributos del objeto vehículo del adaptador.
- No envía MAVLink.
- No autoriza ni decide.
- No cambia aprobaciones, failsafes ni la política pasiva, que sigue en `False`.

## 1. Registro

Cada instantánea es un registro `VEHICLE_STATE` de `tfg.mission-observation/1` con el perfil `task-snapshot/1`, el
mismo que ya consume `adaptation_bridge.to_execution_event`.

**En el payload van:**
- los campos que el motor entiende y que **no** son desconocidos;
- `derived`, con la regla de cada valor derivado;
- `observer`, con la evidencia completa:

| `payload.observer` | Contenido |
|---|---|
| `schema` | `tfg.task-observation/1` |
| `fields.<campo>` | `class`, `value` y, según la clase, `message`, `received_utc` y `age_s`, o `rule`, o `reason` |
| `completion` | la respuesta literal de `completion.assess_copter_execution` |
| `window` | primera y última trama leídas, y su número |
| `instant_utc` | el instante de la observación (el corte del replay, o la hora del host en vivo) |
| `observed_at_rule` | cómo se fijó `clock.utc` |
| `live_check` | solo en vivo: la antigüedad del latido en el enlace (reloj monotónico) y en su `tlog` (reloj de pared) |
| `commands_sent`, `execution_authorized` | 0 y `false` |

### Clases de campo

| Clase | Significado | ¿Llega al motor? |
|---|---|---|
| `OBSERVED` | valor leído de un mensaje del SYSID vinculado, con su hora UTC de recepción y su antigüedad | sí |
| `DERIVED` | calculado a partir de valores observados, con una regla escrita en `rule` | sí |
| `DECLARED` | constante del contexto de la tarea, no del vehículo (la tolerancia del ejecutor) | sí, solo junto al error |
| `UNKNOWN` | no hay un mensaje vigente, hay un conflicto de identidad o no hay regla; `reason` explica cuál | **no** |

### Campos

| Campo | Fuente | Clase |
|---|---|---|
| identidad (SYSID, `vehicle_class`, `mav_type`, `autopilot`) | `HEARTBEAT` del SYSID vinculado. Un latido de autopiloto con otro SYSID en el mismo enlace, o un `MAV_TYPE` distinto del de la clase, deja la identidad en `UNKNOWN` | OBSERVED |
| misión, tarea, plan y versión | `task_context`, a partir del manifiesto validado; el hash del plan se recomprueba | — |
| `armed` y `mode` | `HEARTBEAT` (`base_mode & 128`, `custom_mode`) | OBSERVED |
| `on_ground` | `EXTENDED_SYS_STATE.landed_state`; en ArduRover, que informa `UNDEFINED`, se deriva de un `MAV_TYPE` 10 vigente | OBSERVED o DERIVED |
| `position` | `GLOBAL_POSITION_INT` | OBSERVED |
| `at_declared_start` | en tierra y a menos de 2 m del `plannedHomePosition` del plan | DERIVED |
| `waypoint_error_m` | distancia al ítem de navegación que el ejecutor declara activo (`target_index`). Sin esa declaración es `UNKNOWN`, porque el enlace no dice cuál es | DERIVED |
| `waypoint_tolerance_m` | la del ejecutor | DECLARED |
| `battery_percent` | `SYS_STATUS.battery_remaining`; el valor −1 cuenta como desconocido | OBSERVED |
| `autopilot_failsafe` | último `STATUSTEXT` que menciona «failsafe»; queda inactivo si un texto posterior dice «clear» | OBSERVED |
| `link` | `CONNECTED` si el latido del SYSID vinculado tiene ≤ 3 s; si no, `DISCONNECTED` (en vivo) o `UNKNOWN` (`RECORDING_ENDED` en un replay) | DERIVED |
| `available` | `false` si hay un conflicto de identidad, se ha perdido el enlace o hay un failsafe activo; `true` con un latido vigente | DERIVED |
| `completion` | **solo** `completion.assess_copter_execution` sobre el informe de confianza (`CONFIRMED_OBSERVATIONS`) | DERIVED o UNKNOWN |
| `task_state` | tabla siguiente | DERIVED o UNKNOWN |

### Estado de la tarea

Las reglas se aplican en este orden:

| Condición | `task_state` |
|---|---|
| finalización confirmada, pero armado ahora | `UNKNOWN` (contradicción) |
| finalización confirmada | `COMPLETED` |
| sin latido vigente del vehículo vinculado | `UNKNOWN` |
| armado | `RUNNING` |
| nunca armado desde que se abrió el enlace, en tierra y en el punto de inicio | `NOT_STARTED` |
| desarmado después de haber armado, sin informe confirmado | `UNKNOWN`: **no se infiere** que esté completada |
| resto de casos | `UNKNOWN` |

El observador nunca da una tarea por completada porque el vehículo esté desarmado, en tierra o en la última coordenada.
Ejemplos:
- el rover al terminar su ruta, sin contrato de finalización;
- drone_01 tras el failsafe, ya aterrizado.

## 2. Relojes y antigüedad

- `clock` es siempre `HOST_UTC` con la fuente `TLOG_RECEIPT`, es decir, la hora de pared a la que pymavlink recibió la
  trama.
- `clock.utc` es la recepción **más antigua** entre los valores observados que se usan. Si no hay ninguno vigente, es
  la última trama.
- **Caducidad:** un mensaje con más de `MAX_FIELD_AGE_S` (3 s, el mismo umbral que la admisión) en el instante de la
  observación pasa a `UNKNOWN`. Nunca se usa el último valor conocido.
- El reloj monotónico del adaptador solo se usa para medir una antigüedad, que es una duración, y para comprobar que
  el enlace en memoria y su `tlog` describen el mismo latido. Nunca se convierte en UTC
  (`mission-observation-v1.md` §3).

## 3. Entradas y procedencia (la elige el código, no quien llama)

| Función | Procedencia | Condición |
|---|---|---|
| `recorded(ctx, tlog, at_utc=…)` | `REPLAY_RECORDED_SITL` | el `tlog` figura con su hash en un `SHA256SUMS` de la evidencia (`NOT_SEALED`, `SEAL_MISMATCH`); el corte no es anterior a la primera trama |
| `recorded_execution(mission, run_dir, telemetry, at_utc=…)` | `REPLAY_RECORDED_SITL` | lo mismo para todos los vehículos del manifiesto. La finalización solo cuenta desde la decisión `RESULT` del coordinador (reloj de pared) |
| `fixture(ctx, tlog, at_utc=…)` | `SYNTHETIC` | tramas construidas a mano (`write_fixture_tlog`) |
| `live(ctx, vehicle, tlog)` | `LIVE_MAVLINK` | ver abajo |

**Condiciones de `live`:**
- el objeto vehículo del adaptador (`_Vehicle`) está vinculado a esta tarea (`vid` y SYSID);
- el `tlog` es `<execution_id>/<vehicle_id>.tlog`;
- el latido en memoria y el último del `tlog` son el mismo (modo y `base_mode`);
- sus antigüedades coinciden en los dos relojes, con un margen de 0,5 s + 5 % (la deriva medida en WSL2).

Con estas condiciones, un `tlog` histórico no puede pasar por vivo aunque esté en la carpeta correcta: su latido tiene
días. Tampoco pueden pasar el registro de otro vehículo o de otra ejecución, ni un proceso reiniciado que no tiene
enlace.

## 4. Compatibilidad con `MissionAdaptation`

**Camino:** observador → `adaptation_bridge.to_execution_event` (sin cambios de reglas) → `MissionAdaptation.process`.
- La procedencia se conserva: `REPLAY_RECORDED_SITL` se convierte en `REPLAY/REAL_SITL` con `replay_at`.
- `bridge.json` conserva la procedencia de cada campo.
- El único cambio en el puente: `task_snapshot` acepta `evidence=`, que se guarda en `payload.observer`.

**Filtro previo:** `observe_and_adapt` aplica antes `input_problems`. Si algún vehículo tiene `task_state`, `link` o
`available` en `UNKNOWN`, **no llama al motor**. Responde `INTERVENTION_REQUIRED`
(`INCOMPLETE_OR_STALE_OBSERVATION`), con `engine_called: false`.

**Resultados comprobados con evidencia SITL sellada:**

| Entrada | Respuesta |
|---|---|
| vuelo 14:43:30, todos `NOT_STARTED` | `CONTINUE_MONITORING` |
| vuelo 14:44:20, drones `RUNNING` | `WAIT_FOR_DEPENDENCY` (el rover espera a drone_02) |
| vuelo 14:44:36, drone_01 `COMPLETED` | `INTERVENTION_REQUIRED` (`COMPLETION_REQUIRES_TRUSTED_EVIDENCE_READER`): el motor offline no acepta finalizaciones REAL_SITL |
| fallo `EXE-f94c6caa37fc` 19:25:10, failsafe en drone_01 | `INTERVENTION_REQUIRED` (`ACTIVE_TASK_SAFETY_EVENT`) |
| final del vuelo, rover `UNKNOWN` | `INTERVENTION_REQUIRED` del filtro, sin llamar al motor |
| `LIVE_MAVLINK` (enlace de prueba) | `INTERVENTION_REQUIRED` (`LIVE_OBSERVER_NOT_ACCREDITED_IN_OFFLINE_MODULE`) |

Ninguna de estas respuestas autoriza nada: `execution_authorized` es siempre `false`.

## 5. Continuidad de V1 ante una incidencia (`tfg.v1-continuity/1`)

`plan_continuity.assess_v1` separa dos preguntas: «¿es viable la propuesta nueva?», que responde el motor, y «¿puede
seguir V1?». Usa las etiquetas del propio motor (`classify`) y no tiene reglas propias.

| Caso | Condición | Respuesta requerida |
|---|---|---|
| **B** `V1_OPERATIONALLY_INVALID` | algún vehículo de V1 con trabajo pendiente tiene una etiqueta: `COMMUNICATION_LOST`, `VEHICLE_UNAVAILABLE`, `BATTERY_AT_OR_BELOW_RESERVE`, `WAYPOINT_ERROR` o `TASK_FAILED` | no continuar con V1 hasta que decida el operador |
| **C** `V1_STATE_UNKNOWN` | no hay etiquetas, pero falta la observación o `task_state`, `link`, `available` o `battery_percent` es desconocido | intervención |
| **A** `V1_OBSERVED_SAFE` | todo observado y sin etiquetas, aunque la propuesta haya sido rechazada | V1 sigue con **su** autorización; no se concede nada nuevo |

B prevalece sobre C, y C sobre A.

**Comprobado:**
- **A:** el motor rechaza (`REJECT_ALTERNATIVE`) una ruta alternativa que elimina un punto pendiente. Las tareas
  pendientes de V1 están sanas, y la batería en reserva de drone_01 no afecta porque ya terminó su tarea.
- **B:**
  - en el escenario offline B, drone_02 no está disponible;
  - en el **fallo SITL real** `EXE-f94c6caa37fc`, se observa el failsafe GCS en drone_01.
- **C:** al final del vuelo sellado, el rover está en `UNKNOWN` y los drones con el enlace cerrado.

### Mecanismos existentes que impiden continuar con V1

| Mecanismo | Qué cubre | Qué no cubre |
|---|---|---|
| `admission.check` al iniciar cada vehículo | rechaza el inicio sin una observación viva, vigente, vinculada, desarmada y lista: enlace perdido, SYSID o no preparado | la reserva de batería y la validez de la misión |
| liberación de dependencias en `run_mission` (`ROVER_NOT_RELEASED`) | no libera una tarea dependiente si su predecesora no terminó. En `EXE-f94c6caa37fc` retuvo al rover | tareas sin dependencias |
| failsafes de ArduPilot (GCS, batería) | actúan sobre el vehículo en vuelo; el Supervisor no los cambia | el resto de la misión |
| sustitución (`check_approval` → `MANIFEST_SUPERSEDED`) | rechaza las aprobaciones de V1 | **solo si existe una versión sucesora** |
| intervención del motor (`ACTIVE_TASK_SAFETY_EVENT`, ruta `REAL`) | registra la necesidad de intervenir | no detiene nada |

**Hueco (caso B sin sucesora):**
- No hay ningún registro persistente que bloquee **nuevos inicios** de V1 cuando la evidencia la invalida y no hay
  versión nueva.
- Las aprobaciones de V1 de los vehículos que aún no han empezado siguen siendo válidas para `check_approval`. El test
  lo muestra: en el escenario B, drone_02 y rover_01 devuelven `[]`.

### Propuesta `tfg.plan-hold/0`: sin conectar y sin autoridad para el observador

> **Actualización (29/11/2026):** la conexión está implementada como `tfg.plan-hold/1` (`plan_hold.py`,
> `docs/contracts/plan-hold-v1.md`). Su creación y retirada siguen deshabilitadas hasta que exista una autenticación
> verificable de operador. La versión `/0` se conserva por sus tests.

**Lo que puede producir el observador o el evaluador:** solo `recommend_hold(assessment)`, una recomendación con
`effective: false`. `validate_hold` la rechaza (`NOT_A_HOLD_RECORD`).

**Registro de retención** (`make_hold`, emitido por un operador):

| Campo | Valor |
|---|---|
| `schema` | `tfg.plan-hold/0` |
| identidades | `mission_id`, `manifest_sha256`, `execution_id` |
| `effect` | `BLOCK_NEW_STARTS_OF_THIS_MANIFEST`, el único efecto permitido |
| fundamento | `case` (B o C) y `assessment_sha256` |
| evidencia | `evidence_event_ids` |
| emisor | `issued_by.role` `OPERATOR` y `operator_id` |
| `issued_at` | instante de emisión |
| `hold_id` | el hash del resto de campos |

**`validate_hold` lo rechaza si** (cada caso tiene su test negativo):
- el emisor no es un operador: observador, agentes, Supervisor, motor, adaptador o modelo;
- otro efecto, como liberar;
- campos extra, como `execution_authorized` o `approval`;
- el registro está alterado;
- es de otro manifiesto o de otra ejecución;
- no hay fundamento (caso A) o el hash de la evaluación no coincide;
- falta la evidencia, o la evidencia es de otra misión.

**Conexión propuesta:** `check_with_hold`. Una retención válida antepone `PLAN_ON_HOLD` a la respuesta de
`check_approval`; una retención inválida no cambia nada.

**Lo que no se ha hecho:** conectarla a `check_approval`. Es una decisión de autorización y le corresponde al
responsable. Se deja preparada con sus pruebas.

## 6. Tests (`tests/test_task_observer.py`, 18 tests)

| Tema | Qué comprueba |
|---|---|
| observación completa | clases y antigüedades de cada campo sobre el `tlog` sellado; error al objetivo solo con un objetivo declarado |
| finalización | solo con el informe de confianza; sin informe, o con un hash falsificado, queda `UNKNOWN` aunque esté desarmado, en tierra y en el inicio; el rover nunca queda completado |
| datos incompletos | campos `UNKNOWN`, que no llegan al motor; el filtro no crea sesión |
| caducidad | enlace perdido en vivo; `RECORDING_ENDED` en un replay; un corte anterior a la grabación se rechaza |
| estados contradictorios | SYSID ajeno en el enlace; completada pero armada; dos instantáneas que discrepan (`CONFLICTING_FIELD`) |
| identidades | `MAV_TYPE` erróneo; SYSID de otro vehículo; ejecuciones mezcladas; plan con un hash distinto |
| vivo frente a replay | `tlog` histórico con un vehículo «vivo» (`NOT_LIVE`); copia sin sellar (`NOT_SEALED`); reetiquetado (`INVALID_OBSERVATION`); enlace y registro discrepantes; otro vehículo; otra ejecución |
| reinicio | otro proceso recalcula el mismo `event_id`; sin enlace no hay vivo |
| causalidad y procedencia | una sesión del motor con tres instantes en orden; procedencia por campo; diario encadenado por hashes; `input_sha256` |
| V1 | casos A, B (offline y fallo SITL real) y C; hueco visible; validez y casos negativos de la retención |

## 7. Qué falta para una prueba SITL con un fallo controlado

El fallo ya existe y está grabado: `sitl_run --fault-gcs-silence drone_01:2` (`EXE-f94c6caa37fc`). El observador lo
interpreta correctamente en replay. Para hacerlo **en vivo** faltan estos pasos:

1. **Un enganche de solo lectura en el ejecutor SITL.**
   - Qué falta: que `run_mission` o `MavlinkSitlAdapter` expongan, mientras dura la ejecución, el `_Vehicle` de cada
     vehículo y la ruta de su `tlog` a un hilo que llame a `task_observer.live` periódicamente y guarde las
     instantáneas.
   - Hoy no existe.
   - Implica tocar `sitl_mavlink_adapter.py`, un contrato de seguridad, así que necesita revisión. El enganche no puede
     enviar nada.
2. **El objetivo activo.** El ejecutor tiene que publicar qué ítem de navegación persigue. Hoy solo queda en
   `events.jsonl`, con reloj monotónico. Sin eso, `waypoint_error_m` sigue `UNKNOWN`.
3. **La ruta REAL del motor.** Hoy responde `INTERVENTION_REQUIRED` a cualquier dato vivo. Hace falta un único cambio
   explícito que acepte solo las instantáneas de `task_observer.live`, comprobadas con `is_snapshot` y `live_check`.
   Aun así, solo recomendaría: no ordena nada.
4. **Finalización REAL_SITL en el motor.** Hoy exige `SIMULATED_ADAPTER`. Habría que pasarle el `evidence_root` de
   confianza y `assess_copter_execution` con `data_kind='REAL_SITL'`.
5. **Un contrato de finalización para el rover.** No existe, así que el rover nunca queda `COMPLETED`.
6. **La decisión sobre `tfg.plan-hold/0`:** conectarla o no a `check_approval`. Es del responsable.
7. **La ejecución:**
   - arrancar el contenedor y SITL con la autorización del ciclo de vida;
   - aprobaciones `OPERATIONAL` nuevas para esa ejecución, firmadas por Joel;
   - sin Gazebo, que sigue en NO-GO;
   - con `PASSIVE_SCOPE_POLICY_ENABLED=False` y los failsafes sin tocar.
