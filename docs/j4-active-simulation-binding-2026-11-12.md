# J4: readiness y ejecución ligadas a la simulación realmente arrancada

**Implementado el 12/11** en archivos no fijados. No se ha tocado ningún lector fijado, ningún contrato histórico ni
`tools/hermes_mcp_server.py`, que está fijado por el caso ejecutado `agri-planning-container` del 28/10. Validado solo
offline; la primera vinculación real llegará con el próximo START autorizado.

## 1. Problema original (verificado)

| Lugar | Antes |
| --- | --- |
| `tools/simulation_status.py` | `check_simulation_ready(profile="two_drones")` |
| `tools/mission_execution_gate.py` | `check_simulation_ready()` → siempre `two_drones` |
| `graph/virtual_preflight_graph.py` (`readiness_node`) | `check_simulation_ready()` → siempre `two_drones` |
| `tools/hermes_mcp_server.py` (herramienta MCP) | `check_simulation_ready()` → siempre `two_drones` |
| `tools/simulation_mission_executor.py:422` | Vuelve a llamar a la puerta (la misma comprobación) |
| `tools/simulated_vehicle.py` | `drone_01→v1` y `drone_02→v2` fijos, sin mirar el perfil activo |

Ningún camino comprobaba el owner, el perfil, la ejecución ni el lanzamiento del START real. Con `one_drone_no_camera`,
una misión de `drone_02` solo fallaba por casualidad, porque `/ap/v2` no existe.

## 2. Contrato `tfg.active-simulation/1` (`tools/active_simulation.py`, nuevo)

`resolve_active_simulation()` solo lee y devuelve `BOUND`, `BLOCKED` o `UNKNOWN`. Siempre incluye
`movement_authorized: false`. Da `BOUND` solo si se cumple **todo** lo siguiente:

1. **Nada en curso:**
   - sin `lifecycle.json` ni `reconciliation.json` (`infrastructure_restriction()`);
   - sin sesión pasiva abierta;
   - sesión diagnóstica ausente o `CLOSED`.

   Las reservas de vehículo (`v1.json`, `v2.json`) no bloquean: las toma el propio ejecutor antes de su puerta, y su exclusión la gestiona `vehicle_execution_lock`.
2. **Último registro de lifecycle:** el más reciente por `started_at` debe ser un `start` `FINISHED`, de infraestructura y con `movement_authorized: false`.
   - Se leen con los lectores protegidos de `simulation_lifecycle`. Un registro corrupto o en el directorio de otro owner da `UNKNOWN`.
   - Un STOP posterior, un START `UNCONFIRMED` o un perfil desconocido dan `BLOCKED`.
3. **Misma ejecución:** `environment_execution` del START == `inspect_active_execution()` (identidad, `StartedAt` y arranque), y el arranque registrado en el START == el arranque actual.
4. **Lanzamiento** (`read_container_inventory`):
   - el inventario es del mismo arranque y no hay procesos ambiguos;
   - el archivo de estado tiene exactamente una identidad, y esa raíz está viva con los mismos *start ticks* (sin PID reutilizado);
   - la raíz es posterior al arranque del contenedor y coincide con el archivo de PID;
   - `argv` es exactamente el del perfil (`launch_argv_matches`, la misma regla que ya usaba el cierre de STARTs);
   - `TFG_SIM_PROFILE` de la raíz es el perfil del registro, ningún proceso lleva otro perfil y no hay una segunda raíz;
   - el estado se escribió dentro de la ventana del START.
5. **Vehículos:**
   - un proceso SITL por vehículo del perfil, con `--sysid N` y `--instance N-1` de `/ap/vN`, y ningún otro;
   - un bridge por namespace `/<robot>` del perfil, y ningún otro.

Resultado `BOUND`: `owner_id`, `profile`, `gui`, `environment_execution`, `launch_root {pid, start_ticks}`,
`start_record` y `vehicles[]` (`vehicle_id`, `interface`, `robot_name`, `sysid`, `instance`, `sitl_pid`,
`sitl_start_ticks`).

`same_simulation(a, b)` compara todo eso. `expected_simulation(binding)` es un `contextvar` que obliga a que cualquier
readiness o puerta dentro del ámbito observe esa misma simulación.

## 3. Cambios en los consumidores

| Archivo | Cambio |
| --- | --- |
| `tools/simulation_status.py` | `check_bound_simulation_ready()`: (1) vinculación; (2) si hay ámbito esperado, debe coincidir; (3) readiness con el perfil vinculado; (4) nueva vinculación, que debe ser idéntica; (5) la readiness debe ser de ese perfil. `check_simulation_ready(profile=None)` sin perfil delega en la vinculada; con perfil explícito, igual que antes |
| `tools/mission_execution_gate.py` | Usa la readiness vinculada. Exige que `(vehicle_id, interface)` de la misión esté en `binding.vehicles` (`VEHICLE_NOT_IN_ACTIVE_PROFILE`). Devuelve `simulation_owner_id` y `simulation_profile` |
| `graph/virtual_preflight_graph.py` | `readiness_node` guarda `simulation_binding` y rechaza vehículos fuera del perfil. `execute_node` vuelve a vincular **justo antes** de ejecutar: si cambió, `BLOCKED` sin llamar al ejecutor; si no, ejecuta dentro de `expected_simulation(binding)` |
| `graph/virtual_preflight_state.py` | Campo `simulation_binding` |
| `tools/preflight_sequence_worker.py` (H2) | La segunda misión exige la vinculación registrada en el informe de la primera y se ejecuta dentro de `expected_simulation` |
| `tools/simulation_lifecycle.py` | Extrae `launch_argv_matches()` de `assess_start_close` sin cambiar su comportamiento |
| `deploy/app/…dockerignore`, `deploy/planner/…dockerignore` | Regeneradas con `tools.agri_scenario_distribution dockerignore`: incluyen `tools/active_simulation.py` |

**Herramienta MCP:** `tools/hermes_mcp_server.py` sigue igual, byte a byte. Llama a `check_simulation_ready()` sin
argumentos, que ahora es la readiness vinculada, así que sigue sin haber perfil por defecto.

**Ejecutor:** su puerta interna (l. 422) se ejecuta dentro del ámbito esperado que abre el grafo. Si la simulación
cambió entre el grafo y el ejecutor, bloquea antes de armar.

## 4. Condiciones de carrera

| Ventana | Protección |
| --- | --- |
| Durante la readiness | Vinculación antes y después de la readiness, que debe ser idéntica |
| Entre la readiness (grafo) y la ejecución | `execute_node` vuelve a vincular antes de llamar al ejecutor |
| Entre el grafo y la puerta del ejecutor | La puerta interna vuelve a vincular dentro de `expected_simulation` |
| Entre la primera y la segunda misión de H2 | La segunda exige la vinculación del informe de la primera |
| **Residual** | Entre la última puerta del ejecutor y el armado (pocos segundos), un STOP **externo** podría cambiar la simulación. Lo mitiga la exclusión de `vehicle_execution_lock`: el lifecycle no admite STOP con reservas activas. No queda cubierto un reinicio del contenedor o del host en ese intervalo; el ejecutor fallaría al leer la telemetría |

## 5. Separación de responsabilidades

| Resultado | Significa | Lo que no significa |
| --- | --- | --- |
| `APPROVED` (validación) | La misión cumple las reglas deterministas | No autoriza ejecutar |
| `READY` + `BOUND` (readiness vinculada) | La simulación real está lista y es esta | No autoriza mover. Todos los resultados llevan `movement_authorized: false` |
| `execution_authorized` (puerta) | Precondición de ejecución cuando un operador **ya ha pedido** la ejecución (MCP `execute_approved_mission`, `start_virtual_preflight` o una secuencia) | Nada de esto inicia un vuelo por sí solo |

## 6. Pruebas

- **`tests/test_active_simulation_binding.py`:** 56 pruebas.
  - START válido con uno y con dos drones;
  - owner antiguo, sin START, STOP posterior;
  - `UNCONFIRMED`, `STARTED` y `FAILED`;
  - operación en curso, sesiones abiertas o desconocidas;
  - registro corrupto o en otro directorio, perfil desconocido;
  - otra ejecución, otra identidad, otro arranque;
  - fallo de la ejecución y del inventario, inventario de otro arranque;
  - PID reutilizado, raíz anterior al contenedor, archivo de PID distinto;
  - `TFG_SIM_PROFILE` distinto en la raíz o en un hijo, `argv` de otro perfil;
  - dos raíces, dos identidades, procesos ambiguos, estado fuera de la ventana;
  - segundo dron en `one_drone`, SITL ausente o sysid incorrecto, bridge ajeno;
  - readiness con el perfil vinculado, cambio de owner durante la readiness, readiness de otro perfil, fallo del backend;
  - ámbito esperado distinto;
  - `drone_02` en `one_drone` y `drone_01` aceptado con el owner;
  - vinculación falsificada en la puerta;
  - cambio de owner o STOP entre la readiness y la ejecución (el ejecutor no se llama), ejecución dentro del ámbito;
  - vehículo fuera del perfil en el grafo, H2, MCP;
  - `APPROVED`/`READY`/`BOUND` sin vuelo;
  - AST: ninguna llamada sin perfil y ningún import de la readiness sin vincular en el grafo ni en la puerta.
- **Pruebas de mutación** en memoria: al desactivar las reglas de PID, perfil, ejecución, raíz única y namespaces, cada prueba correspondiente falla (5 de 5).
- **Pruebas existentes adaptadas:** donde sustituían la readiness sin perfil, ahora reciben una vinculación `BOUND` explícita (`tests/active_simulation_fakes.py`). Se conservan sus aserciones, incluidas las de «nunca se llama».
- **`test_simulation_profiles`:** la prueba del perfil por defecto se sustituye: sin perfil ahora es la readiness vinculada, nunca `two_drones`.

## 6b. Corrección tras la auditoría técnica (13/11)

La revisión técnica asistida examinó `31b5d84f2`. Su veredicto: GO condicionado para diagnóstico sin movimiento y NO-GO para armado. Encontró dos bloqueantes, ya corregidos.

### Cambio de destino A→B

**Causa raíz:** la vinculación se comprobaba en la puerta, pero el transporte (`ros2_flight_control._run_ros_command`) enviaba cada orden a `docker exec tfg-ardupilot-gazebo` (por **nombre**) y `/ap/vN`, sin ninguna identidad. Si A se sustituía después de validarse, por otro contenedor con el mismo nombre o por otro lanzamiento o START, las órdenes llegaban a B.

**Corrección:**
- **Destino inmutable:** `FlightTarget` (congelado) se construye **una vez**, a partir de la vinculación que aceptó la puerta: owner, perfil, ID del contenedor, `StartedAt`, arranque, raíz del lanzamiento (pid + *ticks*), vehículo, interfaz, sysid y SITL (pid + *ticks*).
- **Ámbito del intento:** `flight_target_scope` lo instala para todo el intento (`_execute_authorized_mission`) y rechaza un segundo destino distinto.
- **Comprobaciones en el transporte, antes de enviar cada orden** (`_bound_target_for`):
  1. Sin destino, no se envía.
  2. El comando solo puede direccionar `/ap/<interfaz del destino>/`.
  3. `assert_target_current`: no hay operación de lifecycle en curso y el registro más reciente sigue siendo **ese** START `FINISHED`. Un STOP o un START nuevo rechazan.
- **`docker exec` por ID de contenedor:** un contenedor sustituto con el mismo nombre es inalcanzable.
- **Guarda dentro del contenedor, en el mismo `exec` y justo antes de ROS** (`target_guard_script`): exige el mismo arranque, la raíz y el SITL vivos con sus *ticks* exactos, y `--sysid N`. Si algo falla, sale con 97 y no se envía nada.
- **Acreditación del resultado:** el ejecutor sella su resultado con `flight_target`. El grafo solo acredita un éxito si lleva el destino exacto del intento **y** ese START sigue vigente al recibirlo. Una respuesta tardía o de otra simulación da `ERROR`, nunca `PASSED`.

### Falsos `BOUND`

| Caso | Causa | Ahora |
| --- | --- | --- |
| Bridge (o agente) duplicado | Se comparaban **conjuntos**, que absorben duplicados | Lista exacta: un bridge por namespace y un solo agente DDS en el árbol |
| SITL huérfano o de otra instancia | El SITL se buscaba entre todos los procesos «propios», no en el árbol de la raíz | Todo proceso del proyecto debe descender de la raíz, ser posterior a ella y llevar el perfil legible. Si no, `BLOCKED`, o `UNKNOWN` si el entorno es ilegible |
| Directorio de operación sin registro | Se **saltaba** al buscar el último registro | `UNKNOWN`: el historial no se puede demostrar completo. Comprobado: los 87 registros reales están completos |
| START sin `gui` | `bool(None)` se trataba como *headless* | `UNKNOWN` |
| Evidencias de instantes distintos | Lectura única | Se vuelven a leer el historial, la barrera y la ejecución al final; si algo cambió, `UNKNOWN` |
| Agente DDS sin informar o duplicado | No se comprobaba | `UNKNOWN`/`BLOCKED` |

### Pruebas de esta corrección

- **Pruebas nuevas en `tests/test_flight_target_transport.py`** (28 regresiones de seguridad):
  - los 10 criterios del transporte, con un doble que modela contenedores por ID y evalúa la guarda;
  - la guarda ejecutada con `bash` real contra `/proc` del host;
  - los falsos `BOUND`;
  - H2 con cambio de owner durante el primer vuelo.
- **`tests/test_safety_replacement_requirement.py`:** la reproducción A→B registrada, expresada como requisito.
  - **Falla** sobre `31b5d84f2`, exportado con `git archive`: se emitieron `ARM` y `TAKEOFF` hacia B.
  - **Pasa** sobre el árbol corregido.
- **Falsos `BOUND`:** las 11 regresiones fallan sobre `31b5d84f2` y pasan ahora.
- **El archivo original de reproducción** contra el árbol corregido: sus 5 afirmaciones del comportamiento vulnerable ya no se cumplen.
- **Su caso de H2** tampoco se cumple, porque el comportamiento ahora es más estricto: si el owner cambia durante el primer vuelo, la primera misión **no** se acredita.
- **Evidencias:** `/home/joelm/TFG/recovery-evidence-2026-11-13-j4fix/`.

### Riesgos residuales

- **Intervalo de milisegundos dentro del mismo `exec`**, entre la guarda y la llamada de ROS. Sustituir ahí el SITL exacto del vehículo y que otro proceso ocupe `/ap/vN` en ese instante es, en la práctica, imposible; aun así queda documentado.
- **DDS entre contenedores:** la llamada de ROS se resuelve por DDS en la red del contenedor A. Si otro contenedor ROS con `/ap/vN` compartiera esa red Docker, el descubrimiento DDS podría alcanzarlo. Hoy no hay ningún otro contenedor ROS; antes de volar hay que comprobarlo en solo lectura.
- **Recuperación tras perder el destino:** si el destino deja de ser vigente en pleno vuelo, también se rechazan las órdenes de recuperación (aterrizaje) hacia él. Es lo coherente con no ordenar nada a una simulación no autorizada, pero el vehículo de A quedaría sin orden de aterrizaje hasta intervenir a mano. El lifecycle no admite STOP ni START mientras haya reservas, así que solo un reinicio externo del contenedor o del host lo provocaría.

## 7. Limitaciones

- **Sin validación en vivo:** la primera vinculación real llegará con el próximo START autorizado. El formato del inventario coincide con el que ya consume el cierre de STARTs.
- **Coste:** cada vinculación lee dos veces la ejecución del contenedor y una vez su inventario (`docker exec`, unos segundos). La puerta del ejecutor añade otra vinculación y otra readiness.
- **`start_simulation` y `stop_simulation`** (MCP) siguen aceptando su perfil por defecto. Son operaciones de infraestructura que la vinculación reconoce después; no son rutas de misión.
