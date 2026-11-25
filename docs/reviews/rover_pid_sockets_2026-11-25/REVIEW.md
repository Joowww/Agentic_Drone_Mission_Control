# Revisión independiente PID / sockets del rover (25/11/2026)

Autor: sesión del supervisor (worktree `Agentic_Drone_Mission_Control_supervisor`). Solo lectura sobre el
checkout del controlador y las evidencias. No se ejecutó START, Docker, Gazebo, ARM ni movimiento. No se modificó
ningún archivo del controlador. Reproducciones: `test_repro_socket_inventory.py` (6/6, proc sintético).

## 1. Diagnóstico

**El `PROCESS_INVALID_OR_ZOMBIE` histórico era un zombi real. No era un `stat` mal formado, ni una diferencia
de namespaces, ni una carrera.**

| Hecho | Fuente |
|---|---|
| La sesión `d22edcbf` (23:31Z) usó el colector **legacy** `tools/rover_xrce_trace/socket_inventory.py` (sha `e26d1628…`) | `runtime/d22edcbf…/diagnostic-monitor.json` → `query_diagnostic.helper_sha256` |
| La sesión `22992775` (06:47Z) usó el colector **nuevo** `demo_20261124/diagnostic_helpers/socket_inventory.py` (sha `4b42b292…`) | ídem para `22992775…` |
| En la 06:47Z, el PID 181 está en `Z`, `ppid 83`, `start_ticks 4016924`, igual en las dos pasadas de las dos observaciones, con el directorio fd vacío | `diagnostic-sockets.jsonl` → `terminal_non_owners`, `process_observations` |
| El PID 83 es `[exec -6]`, que corresponde a `exec mavproxy.py …` de `ardupilot_sitl/launch.py:308` («exec … so mavproxy (though not its subprocesses!) get signals»). MAVProxy lanza un hijo unos 0,74 s después del SITL y nunca lo recoge | `launch.log:47`; copia de la fuente en `…/rover_status_diagnostic_build_2026_10_31/…/ardupilot_sitl/launch.py:308` |
| El PID 181 se repite en las dos sesiones porque el orden de lanzamiento es determinista dentro de un PID namespace nuevo. En la 23:31Z la última lectura (OBSERVED) fue `/proc/181/stat`, la misma posición del barrido | `reads` de ambos journals |
| El parser legacy devuelve `PROCESS_INVALID_OR_ZOMBIE` tanto para `Z` como para un stat truncado, así que el código por sí solo no permite distinguirlos a posteriori. Sí los distinguen el `ppid 83`, el estado `Z` repetido y el fd vacío de la 06:47Z | reproducción F1 |

**Estado actual: con el código nuevo y la evidencia de las 06:47Z, el bloqueo PID/sockets queda superado.**
He ejecutado `analyze_series` del controlador sin modificarlo (`python -B`) sobre ese journal:

- `series_state = REPEATED_ENDPOINT_PROCESS_CANDIDATE_ONLY`, sin errores, en 2 de 2 observaciones
  `EXACT_ENDPOINT_UNIQUE_VISIBLE_PROCESS_CANDIDATE`.
- Writer de `rt/ap/v3/status`: agente con PID 75 y `start 4016849`, sesión XRCE 129, peer crudo 20713 →
  normalizado 59728 (cambio de orden de bytes correcto).
- Socket 127.0.0.1:59728 → 127.0.0.1:2019, inodo 3433411, fd 16. Su propietario único es `ardurover`, PID 81,
  `start 4016850`, `--instance 2 --sysid 3`, en el mismo net/pid ns que el ancla.
- Con `fdm_sends` + `model_source` (PID 74): la observación 2 da `FDM_DESTINATION_TO_VISIBLE_SITL_SOCKET_OBSERVED`
  con receptor PID 81 (0.0.0.0:52004, fd 9). **El XRCE y el FDM apuntan al mismo proceso ardurover.** La
  observación 1 es anterior al primer envío FDM, que es lo esperado.
- El analizador legacy, que todavía usan `tools/rover_passive_validation.py:411,495` y
  `tools/rover_environment_identity.py:187,300`, también acepta ese journal.
- PID/starttime: el parseo por el último `)` y el campo 22 (`fields[19]` tras el estado) es correcto en el código
  nuevo. Que varios procesos compartan `start_ticks` (72/74/75/77/79 = 4016849) es legítimo, porque se lanzan en
  el mismo tick. La identidad (pid, start, boot) es coherente porque el colector exige el mismo pid/net ns que el
  ancla.

Lo que falta para la admisión ya no es PID/sockets. Son los bloqueadores restantes que el propio controlador
registra: GUID_TIMEOUT 3→2 con escritura y restauración protegidas, y un START nuevo con declaraciones.

## 2. Defectos concretos

**F1. Colector legacy: bloquea con cualquier zombi ajeno.** Ya está resuelto en el colector nuevo.
`tools/rover_xrce_trace/socket_inventory.py:236-239` (`_owners.start`) y `:151` (`_identity`). Un zombi
cualquiera del namespace aborta el inventario, y se usa el mismo código para un stat mal formado. Además,
`.decode()` en modo UTF-8 estricto falla si `comm` no es UTF-8. Riesgo: cualquier camino que todavía despliegue
el colector legacy (`tools/rover_xrce_trace/selection.py:71`, copia `socket_inventory.py` a `/tmp`) volverá a
bloquearse siempre, porque el zombi de MAVProxy es determinista.
*Corrección mínima:* retirar el colector legacy de todo despliegue, o portar `parse_process_stat` + la prueba
de terminal no propietario (`demo…/socket_inventory.py:150-171, 270-279`). Prueba: `test_F1_*`.

**F2. Colector nuevo: un no propietario que pasa a zombi durante el barrido anula la serie.**
`demo…/socket_inventory.py:261-263` + `:292` (`start(pid)` = `_stat(..., terminal=False)` tras el listado de fd)
+ `:171`. Si un proceso ajeno (por ejemplo `create`, PID 86, que sale tras crear el modelo, o hijos de MAVProxy
o `ros2`) termina entre su listado de fd, que es completo y no contiene ningún inodo objetivo, y el stat
posterior, el snapshot queda `INCOMPLETE`. Entonces `analyze_series` (`:780-781`, `all(... EXACT ...)`) descarta
la serie entera. En una prueba de movimiento de unos 60 s, con 12 o más observaciones, esto es un riesgo real de
NO_GO espurio.
*Corrección mínima* (no relaja la atribución). En `_owners`, sustituir `ticks_after,stat_after=start(pid)` por:
```python
after,stat_after=_stat(reader,pid,terminal=True)
if after['start_ticks']!=ticks:raise Incomplete('PID_RECYCLED_DURING_FD_SEARCH')
if after['state'] in ('Z','X','x'):
    if pid in protected or fd_values:raise Incomplete('PROCESS_INVALID_OR_ZOMBIE')
    reader.terminal_non_owners.append({**after,'proof':'EXITED_AFTER_COMPLETE_FD_LISTING_WITHOUT_TARGET',
        'source_reads':[stat_before,fid,stat_after]})
    continue
ticks_after=after['start_ticks']
```
Un `ENOENT` sigue bloqueando, porque sin el zombi no se puede probar que sea el mismo proceso. El propietario o
un PID protegido siguen bloqueando. Pruebas: `test_F2_transient_non_owner…` debe pasar a
`REPEATED_READS_AGREE` con `terminal_non_owners` del PID 83, y `test_F2_same_race_on_the_owner…` debe seguir
`INCOMPLETE`.

**F3. El analizador no re-deriva la cobertura del barrido.** `validate_inventory` (`:429-485`) comprueba la
procedencia de los propietarios, pero no que **todo** PID visible tenga su `/proc/<pid>/fd` listado (o una prueba
terminal) en cada pasada. Sin embargo, la unicidad («UNIQUE_VISIBLE_PROCESS») depende exactamente de eso.
Reproducción: se borra la lectura de `/proc/83/fd` de la segunda pasada y la fila se sigue aceptando como EXACT.
*Corrección mínima:* en `validate_inventory`, para cada PID con lectura `/proc/<pid>/stat` dentro de
`owners_*`, exigir 2 lecturas `OBSERVED` de `/proc/<pid>/fd` o una entrada en `terminal_non_owners`. Exigir
también `search_counts.fd_lists_completed == 2*visible_pids`. Prueba: `test_F3_*` debe pasar a
`UNKNOWN/ValueError`.

**F4 (menor). `diagnostic_capture.py:41`** lanza `monitor.py` con `Popen` sin `wait`. Si el monitor termina
antes, deja un zombi bajo el PID 71. Hoy el colector nuevo lo tolera, pero `process_snapshot` (`:25`) lo
registraría como `state Z` sin contexto. Basta con documentarlo o recogerlo con `wait` en el `finally`.

## 3. Qué transmitir al responsable del controlador

1. El histórico del PID 181 queda explicado: es un zombi de MAVProxy, ya superado por el colector nuevo. La
   evidencia de las 06:47Z cumple la etapa de sockets para el writer de status y para el FDM, con el mismo
   ardurover (PID 81).
2. F2 antes de la prueba con movimiento: un parche de unas 8 líneas y 2 tests.
3. F3: endurecer el analizador (unicidad).
4. F1: no volver a desplegar el colector legacy.

## 4. Incompatibilidades con el supervisor (resueltas en archivos del supervisor)

- `rover_contract.check_request` comparaba `cruiseSpeed` solo con el límite **de la propia petición**, que sale
  del escenario (1,0 m/s). No miraba `DO_CHANGE_SPEED` (178, `params[1]`), y el plan de ejemplo lo fija a 1,0.
  `multiagent/supervisor/rover_plan_execution.safety_check` lo limita ahora al envoltorio del controlador
  (0,10 m/s, fijado con el sha de `tools/rover_demo_control.py`) y bloquea los 178 que no sean explícitos o que
  excedan el límite.
- El informe de `rover_demo_control.run` no tiene `schema`, y `movement_success` se calcula solo con la última
  muestra. El supervisor lo re-deriva a partir de las muestras y nunca lo trata como ejecución de un `.plan`.
  *Sugerencia paral responsable del controlador:* añadir `schema: tfg.rover.first-metre-report/1` y el `lifecycle_id` en el informe.

## 5. Verificación del parche F2 (sobre una copia en scratchpad, no en el checkout del controlador)

Con el parche de F2 aplicado a una copia del helper nuevo:
- `test_F2_transient_non_owner…` pasa a `REPEATED_READS_AGREE`. El test DEFECT falla, que es lo esperado
  porque el defecto ha desaparecido.
- `test_F2_same_race_on_the_owner…` sigue `INCOMPLETE`.
- La suite del controlador `tests/test_rover_demo_socket_processes.py`, redirigida a la copia, pasa 16/16.

## 6. Qué falta para conectar el primer metro con Hermes

1. **Primer metro real** (controlador): START nuevo + GUID_TIMEOUT 3→2 protegido + las 4 declaraciones de
   `rover_demo_control.declarations(scope)`, ejecutado por Joel.
2. **Persistencia del informe** (controlador): hoy `rover_demo_control.run` devuelve un dict sin `schema` y no consta
   en qué fichero se guarda. El supervisor necesita su ruta y su sha256 junto al `request.json`/`result.json`
   del ciclo de vida, para llamar a `rover_plan_execution.read_first_metre`.
3. **Herramienta MCP de solo lectura** (supervisor, pendiente): exponer a Hermes `rover_readiness`
   (= `read_first_metre` + `binding_check`) en `multiagent/supervisor/mcp_server.py`. Hermes la consulta pero no
   la acciona; ninguna herramienta de Hermes arma ni mueve el rover.
4. **Manejador de `tfg.rover.plan-mission-execution/1`** (controlador, después del primer metro): admisión en vivo,
   subida y readback MAVLink, `safeflight.sitl-result` v1 + receipt. Cuando exista, el supervisor ya lo lee
   (`read_plan_result`) y lo integra (`vehicle_state`).
5. **Evidencia de marco** geográfico→odom y un scope de ruta completo. Sin ellos, cualquier `.plan` de más de un
   tramo queda `OUTSIDE_FIRST_METRE_SCOPE` y BLOCKED.
