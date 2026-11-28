# Revisión técnica: primer vuelo SITL nativo con planes de Supervisor → DroneAgent / RoverAgent (28/11/2026)

**Estado: preparado, NO ejecutado.**

- No se ha arrancado SITL ni se ha enviado MAVLink.
- No se ha creado ninguna aprobación operativa.

Rama `integration/agents-multivehicle-sitl`. La misión propuesta está en `proposal/`, generada con
`python -m multiagent.supervisor.agents_sitl --mode REAL_SITL`. Los datos extraídos están en `facts.json`, y
`offline-approval-probe.json` comprueba que una aprobación offline no vale para REAL_SITL.

## 1–3. Misión propuesta por los agentes

`SUP-20261128T143626Z-cfd65e71bf`:

- Escenario: `sitl_joint_native_v1`.
- `execution_id` reservado: `EXE-240672bc97e8`.
- Petición: «inspección con dos drones y un rover; dos sectores aéreos; el rover visita tres puntos a 0,5 m/s como
  máximo, con tramos de 6 m como máximo, sin volver al origen».

**Delegación** (diario `agents/messages.jsonl`):
- El SupervisorAgent delega `AIR_SECTOR_A` y `AIR_SECTOR_B` a los dos DroneAgent, y `GROUND_rover_01` al RoverAgent.
- Cada DroneAgent propone los dos sectores, ambos `FEASIBLE`.
- El RoverAgent propone su ruta (`PROPOSED_PENDING_AUTHORIZATION`).
- El Supervisor asigna A→`drone_01` y B→`drone_02`.

| Vehículo | Clase / SYSID / endpoint | Tarea ejecutor (agente) | Límite → consigna autopiloto | Pasos (altura) | Plan sha256 |
|---|---|---|---|---|---|
| `drone_01` | ArduCopter / 1 / `tcp:5760` | `AIR_drone_01` (`AIR_SECTOR_A`) | 3,333 → 3,0 m/s | TAKEOFF 5 m, 2 WAYPOINT 5 m, LAND | `44210be1…` |
| `drone_02` | ArduCopter / 2 / `tcp:5770` | `AIR_drone_02` (`AIR_SECTOR_B`) | 2,778 → 2,5 m/s | TAKEOFF 5 m, 2 WAYPOINT 5 m, LAND | `5c605392…` |
| `rover_01` | ArduRover / 3 / `tcp:5780` | `GROUND_rover_01` | 0,5 → 0,45 m/s | 3 WAYPOINT, tramos ≤ 6 m | `89415a0e…` |

Las coordenadas de cada paso están en `facts.json`.

**Dependencias:**
- El manifiesto declara `GROUND_rover_01` después de `AIR_drone_02`, condición `COMPLETED`, por proximidad aire-tierra de 4,11 m < 8,5 m.
- El coordinador es más estricto: el rover solo se libera si **los dos** drones terminan `COMPLETED`. Mientras vuelan, el rover solo se pre-admite en lectura.

## 4–5. Hashes y procedencia

- **Manifiesto:** `manifest_sha256` `497b8ba0…`. Los tres `.plan` en disco coinciden con su hash, y el despachador del ejecutor da `ALL_VALIDATED_NOT_EXECUTED` (perfil `SITL_NATIVE`).
- **Procedencia: viene de los agentes, no de una fixture.** El diario de agentes verifica (`verify_messages` OK). La revalidación offline:
  - reconstruyó los planes a partir de las propuestas y modelos declarados de los agentes;
  - los comparó byte a byte;
  - pasó los verificadores existentes (`REVALIDATED_PENDING_TEST_APPROVAL`).

  Ninguna parte del flujo lee la misión histórica para construir esta: solo se usa para comparar (abajo).

## 6. Comparación con `EXE-d068372b60b9`

| | Histórica (27/11, volada el 28/11) | Propuesta |
|---|---|---|
| Misión / manifiesto | `SUP-20261127T190007Z-6ce40de7ee` / `0e27305d…` | `SUP-20261128T143626Z-cfd65e71bf` / `497b8ba0…` |
| `.plan` y JSON de misión de los 3 vehículos | — | **idénticos byte a byte** |
| Diario de agentes especializados | **no existe** (Supervisor anterior a la arquitectura jerárquica) | sí: delegación, propuestas y validación |
| Aprobación en REAL_SITL | heredada `OFFLINE_FIXTURE_ONLY` más una frase | registro de operador `OPERATIONAL`, ligado a `EXE-240672bc97e8` |
| Admisión | comprobaciones del adaptador | además, la observación viva `admission.py`, registrada en `events.jsonl` |

**Qué hay de nuevo:**
- la procedencia por agentes;
- el contrato de autorización;
- el registro de la admisión.

**Qué procede del baseline:** la geometría, las velocidades y la configuración de SITL, que ya volaron con éxito en
`EXE-d068372b60b9`. Esto reduce el riesgo de vuelo, pero también significa que este primer vuelo valida la cadena
de agentes y autorización, **no planes nuevos**.

## 7. Políticas y aprobaciones

- `PASSIVE_SCOPE_POLICY_ENABLED = False` (`tools/simulation_lifecycle.py`, `af8d7214…`). No interviene en esta ruta: es del rover Gazebo.
- `offline-approval-probe.json`: un registro `TEST_FIXTURE` de esta misión, creado con la CLI real en una copia temporal, da:
  - `[]` con `SIMULATED_ADAPTER`;
  - `FIXTURE_APPROVAL_NOT_ACCEPTED_IN_OPERATIONAL_MODE` con `REAL_SITL`.
- `sitl_run` solo lee registros de `<misión>/approvals` y no fabrica ninguno.

## 8. Aislamiento, endpoints y failsafes

- **SITL:** un solo contenedor `--network none`, con solo `lo`; `start_sitl.sh` imprime la red y las interfaces.
- **Coordinador:** otro contenedor con `--network container:tfg-multivehicle-sitl`. `run_mission.sh` exige que la red sea `none`, `sitl_run` exige `["lo"]`, y el adaptador lo acredita.
- **Endpoints:** `tcp:5760`, `5770` y `5780` en loopback del espacio de red de SITL.
- **Sin dispositivos ni hardware:** ningún contenedor recibe `--device`; no hay `/dev/ttyUSB*` ni `/dev/ttyACM*`.
- **Failsafes:**
  - `FS_GCS_ENABLE 1` en los tres autopilotos y parámetros por defecto de ArduPilot (`copter.parm`, `rover.parm`);
  - el adaptador **no escribe ningún parámetro** (no hay `param_set` en el código): solo lee;
  - el failsafe de GCS de ArduPilot actúa si se pierde el heartbeat del supervisor.

## 9. Admisión con observaciones vivas

El adaptador solo admite un vehículo con un `admission.check` vacío sobre lo que observa en el enlace vivo:
- identidad, procedencia SITL y desarmado;
- pre-arm, GPS 3D, home y EKF;
- `FS_GCS_ENABLE` leído;
- un heartbeat de menos de 3 s y la misma ejecución.

El registro se guarda como `ADMISSION_OBSERVATION` en `events.jsonl`. Las líneas registradas de `EXE-d068372b60b9`
se rechazan (prueba `test_recorded_admissions_of_a_real_sitl_run_never_admit_a_new_execution`).

## 10. Registro, finalización, interrupción y recuperación

- **Telemetría:** por vehículo, `$OUT/telemetry/EXE-240672bc97e8/<v>.tlog`, `<v>.events.jsonl` y `<v>.completion.json`. Sus hashes van en `run.json` (`evidence_sha256`), tras cerrar el `tlog`.
- **Decisiones:** `$OUT/runs/<misión>__EXE-…/run.partial.json`, reescrito de forma atómica en cada decisión, y después `run.json`.
- **Finalización de los copter:** contrato `assess_copter_execution` sobre su informe: `CONFIRMED_OBSERVATIONS`.
- **Velocidad:** `speed_compliance` por vehículo; a partir de 1,2 × límite + 0,2 m/s el resultado es `FAILED`.
- **Si muere el supervisor:** `sitl_recover` da `INTERRUPTED` o `NOT_STARTED`, nunca `COMPLETED`, y `observe.sh` permite observar de forma pasiva lo que hacen después los autopilotos.
- **Comprobación final:** `sitl_verify` vuelve a verificar todo desde los archivos.

## 11. Confianza depositada

- **Las aprobaciones `OPERATOR_CLI` no están autenticadas.** Cualquier proceso del usuario `joelm` puede escribir los tres registros, porque el digest no lleva clave. Para este vuelo confiamos en que:
  - el usuario local es Joel y nadie más ejecuta procesos con su cuenta;
  - el grupo `docker`, que equivale a root, solo lo usa Joel.
- **Lo que sí garantiza el sistema:**
  - que una aprobación offline no abre REAL_SITL;
  - que cada aprobación vale para un plan, un manifiesto y una ejecución concretos, con caducidad;
  - que las misiones sustituidas se rechazan.
- **Lo que no garantiza:** que la aprobación la escribiera Joel. Eso quedaría resuelto con la firma propuesta (`tools/signed_policy_authorization.py`, experimental y sin conectar).
- **Lo que limita el impacto:** todo es SITL en un espacio de red sin red y sin dispositivos, así que el impacto posible es de integridad de la evidencia, no físico.

## 12. GO / NO-GO

**GO**, si se cumple todo lo siguiente antes de lanzar:

1. `docker ps -a` no muestra `tfg-multivehicle-sitl` y Docker responde.
2. El `HEAD` de la rama no tiene cambios locales (`git status` limpio) y `facts.json` sigue coincidiendo: hashes de manifiesto y planes.
3. Existen los tres registros `approvals/<v>.approval.json`, escritos por Joel, con `--session EXE-240672bc97e8` y `--mode OPERATIONAL`, en la copia de trabajo fuera del repositorio.
4. Al arrancar, `start_sitl.sh` imprime `network: none; interfaces: lo` y los tres procesos `arducopter`/`ardurover`.
5. Hay recursos libres: 6 CPU y 6 GB para SITL, más 2 CPU y 2 GB para el coordinador (el host tiene 16 CPU y 19 GB).

**NO-GO o abortar:** se cancela si ocurre cualquiera de estas cosas:
- falta un registro, o su ejecución, misión o manifiesto no coincide;
- la red no es `none`, o la interfaz no es solo `lo`;
- alguna admisión da `problems` distinto de `[]`;
- aparece un `SPEED_LIMIT_EXCEEDED`;
- un vehículo entra en un modo de failsafe no planificado;
- el coordinador supera su límite (1200 s);
- aparece cualquier contenedor o proceso SITL ajeno al esperado.

**Éxito:**
- `run.json` con `global` `COMPLETED` y `data_kind` `REAL_SITL`;
- los copter en `CONFIRMED_OBSERVATIONS`;
- el rover `COMPLETED` después de los dos drones;
- `speed_compliance` `WITHIN_LIMIT` en los tres;
- `commands_refused` vacío;
- `sitl_verify` con `verified: true`;
- tres líneas `ADMISSION_OBSERVATION` con `problems: []`.

## Comandos exactos

Se ejecutan desde `/home/joelm/TFG/Agentic_Drone_Mission_Control_agents_sitl`, y solo tras la decisión GO.

```bash
export OUT=$HOME/tfg-multivehicle-demo-runs EXECUTION_ID=EXE-240672bc97e8
```

```bash
bash tools/multivehicle_sitl/demo.sh evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission joelm
```

Esa primera ejecución copia la misión a `$OUT/missions/SUP-20261128T143626Z-cfd65e71bf__EXE-240672bc97e8`, imprime
los tres comandos `approve --mode OPERATIONAL` y termina con `NOT STARTED` (código 4). Ensayado: no toca Docker.

Joel ejecuta los tres comandos `approve` impresos; son las aprobaciones operativas, y las escribe él. Después, se
lanza el vuelo:

```bash
bash tools/multivehicle_sitl/demo.sh evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission joelm
```

Este segundo `demo.sh` hace todo el vuelo:
- arranca SITL y espera 30 s;
- ejecuta la misión (drones en paralelo, rover después);
- para SITL;
- ejecuta `sitl_verify` y deja el resultado en `$OUT/runs/<run>.verify.json`.

**Recuperación**, si el coordinador muere: la ruta de la ejecución es `$OUT/runs/SUP-20261128T143626Z-cfd65e71bf__EXE-240672bc97e8`.

```bash
bash tools/multivehicle_sitl/observe.sh 5760 1 60 drone_01-after
```

```bash
.venv/bin/python -m multiagent.supervisor.sitl_recover "$OUT/runs/SUP-20261128T143626Z-cfd65e71bf__EXE-240672bc97e8" --observer drone_01="$OUT/observe/drone_01-after"
```

**Limpieza:** el contenedor es `--rm`, así que al pararlo desaparece. La comprobación final no debe imprimir nada.

```bash
docker stop tfg-multivehicle-sitl
```

```bash
docker ps -a --format '{{.Names}}' | grep -x tfg-multivehicle-sitl
```

## Riesgos y bloqueantes

| Tipo | Detalle | Estado |
|---|---|---|
| Bloqueante encontrado y corregido | `run_mission.sh` tomaba el `mission_id` del nombre de la carpeta. Con la copia de trabajo `<id>__<EXE>`, `sitl_run` habría rechazado la frase `APPROVE SITL`. Ahora lee el manifiesto; ensayado | resuelto |
| Riesgo | la admisión espera hasta 240 s a GPS, home y EKF; si se agota, el vehículo queda `REFUSED` (fallo seguro). Ocurrió en pruebas previas con SITL frío | aceptable |
| Riesgo | primer uso real de `admission.py` con datos vivos. Probado con el autopiloto simulado y casos negativos, pero no contra ArduPilot real: un campo mal interpretado rechazaría la admisión, no la relajaría | aceptable: falla hacia el lado seguro |
| Riesgo | los registros `OPERATOR_CLI` no autenticados (punto 11) | aceptado para SITL |
| Límite | los planes son idénticos a los ya volados: el vuelo valida la cadena, no una geometría nueva | informativo |

**Conclusión:** técnicamente preparados para una ejecución exclusivamente SITL en el entorno aislado, condicionada a
los cinco puntos GO y a que Joel escriba las tres aprobaciones. No queda ningún bloqueante abierto.
