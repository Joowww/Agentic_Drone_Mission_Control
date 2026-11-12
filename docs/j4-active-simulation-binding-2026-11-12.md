# J4: ligar la readiness y la ejecución a la simulación realmente arrancada

Diseño del 12/11, **no implementado**. Afecta solo a archivos no fijados, pero se hará en un cambio aparte para no mezclarlo
con el alcance revisado del experimento de un dron.

## 1. Problema (verificado en el código)

| Lugar | Qué hace hoy |
| --- | --- |
| `tools/simulation_status.py:88` | `check_simulation_ready(profile: str = "two_drones")` |
| `tools/mission_execution_gate.py:62` | `check_simulation_ready()` → siempre `two_drones` |
| `graph/virtual_preflight_graph.py:133` (`readiness_node`) | `check_simulation_ready()` → siempre `two_drones` |
| `tools/hermes_mcp_server.py:376` (herramienta MCP) | `check_simulation_backend()` → siempre `two_drones` |
| `tools/simulation_mission_executor.py:422` | Vuelve a llamar a `check_mission_execution_ready` (la misma puerta) |
| `tools/simulated_vehicle.py` | Fija `drone_01→v1` y `drone_02→v2`, sin mirar qué perfil está activo |

Consecuencias:
- Con `two_drones_no_camera` o `two_drones_nocam_lean_bridge` activos, la readiness comprueba `two_drones`. Como las comprobaciones observables coinciden, sale `READY` sin que nada la ligue al START real.
- Con `one_drone_no_camera`, una misión de `drone_02` pasaría la validación y la selección de vehículo. Solo la frenaría la readiness de `two_drones`, que fallaría por `/ap/v2`: un rechazo por casualidad, no por diseño.
- Ningún camino comprueba el owner del START ni que la ejecución del contenedor sea la de ese START.

## 2. Fuente de verdad: `tools/active_simulation.py` (nuevo)

```python
def resolve_active_simulation() -> dict:
    """Read-only. status: BOUND | BLOCKED | UNKNOWN. Never starts, stops or signals."""
```

Devuelve `BOUND` solo si se cumple todo lo siguiente. Si no, devuelve `BLOCKED` o `UNKNOWN` con `reasons`, nunca un
valor por defecto:

1. **Ninguna operación en curso:** no hay `vehicle_locks/lifecycle.json`, `vehicle_execution_lock.restriction()` es `None` y `protected_session_state()` no tiene sesión pasiva abierta ni diagnóstica abierta.
2. **Último registro de lifecycle:** se toma el más reciente por `started_at` entre los `simulation_lifecycle/*/operation.json`, leídos con los lectores protegidos de `simulation_lifecycle`. Un registro ilegible da `UNKNOWN`. El último debe ser `action == "start"`, `state == "FINISHED"`, `movement_authorized is False` y `scope == "SIMULATION_INFRASTRUCTURE_ONLY"`. Si es un STOP o un RESTART, o está en otro estado, da `BLOCKED`, porque no hay START vigente.
3. **Misma ejecución de contenedor:** `environment_execution` del registro == `reconciliation_environment.inspect_active_execution()` (identidad persistente, `container_started_at` y `container_boot_id`). Un owner de otra ejecución, por ejemplo anterior a un reinicio, da `BLOCKED`.
4. **Árbol de lanzamiento vivo y único:** `simulation_lifecycle.read_container_inventory()`. Se exige:
   - `ambiguous == []`;
   - una sola raíz `ros2 launch` del proyecto;
   - `argv` igual a `['ros2', 'launch', package, launch_file, *profile.fixed_launch_arguments, 'gui:=…']`, con la misma regla que ya usa `simulation_lifecycle` para inspeccionar los cierres;
   - `profile_tag` (el `TFG_SIM_PROFILE` real del proceso) == `profile` del registro;
   - `launch_state_mtime` dentro de la ventana `started_at`…`finished_at` del START.
5. **Resultado:** `{"status": "BOUND", "owner_id", "profile", "environment_execution", "launch_root": {"pid", "start_ticks"}, "observed_at"}`.

La lógica de comparación de `argv` sale a una función compartida en `simulation_lifecycle.py`, que no está fijado, sin
cambiar su comportamiento.

## 3. Cambios en los consumidores

| Archivo | Cambio |
| --- | --- |
| `tools/simulation_status.py` | `check_simulation_ready(*, profile)` sin valor por defecto. Nueva función `check_bound_simulation_ready()`: (a) `resolve_active_simulation()` → si no es `BOUND`, `BLOCKED`; (b) readiness con `profile=binding["profile"]`; (c) se repite (a) y se exige el mismo owner y la misma raíz de lanzamiento; si cambió, `BLOCKED`. Devuelve la readiness con `binding` |
| `tools/mission_execution_gate.py` | Usa `check_bound_simulation_ready()`. Exige que `(vehicle_id, simulated_vehicle)` de la misión esté en `get_profile(binding.profile).bindings`; si no, `BLOCKED` con la etapa `VEHICLE_NOT_IN_ACTIVE_PROFILE`. Acepta `expected_owner` (opcional solo para llamadas manuales): si se pasa y no coincide, `BLOCKED` |
| `graph/virtual_preflight_graph.py` | `readiness_node` guarda `binding` en el estado. `execute_node` vuelve a resolver la vinculación **justo antes** de ejecutar: si el owner o la raíz no coinciden, `BLOCKED` sin llamar al ejecutor, y se pasa `expected_owner` al ejecutor |
| `tools/simulation_mission_executor.py` | Pasa `expected_owner` a su llamada a la puerta (l. 422) |
| `tools/preflight_sequence_worker.py` (H2 secuencial) | Fija el owner de la primera misión. La segunda exige el mismo owner; si no, `BLOCKED` |
| `tools/hermes_mcp_server.py` | La herramienta `check_simulation_ready` devuelve `check_bound_simulation_ready()`, con el owner y el perfil efectivos |
| Informes de prevuelo | Guardan `binding.owner_id` y `binding.profile` |

Lo que no cambia:
- **Nada concede vuelo:** `APPROVED` + `READY` + `BOUND` sigue sin autorizar un vuelo por sí solo. La ejecución sigue exigiendo la llamada explícita de prevuelo autorizada por Joel, con los flags actuales (`movement_authorized` del lifecycle siempre `False`).
- **Ningún archivo fijado:** ni `simulation_profiles.py` ni `sim_processes.py` ni `start_sim_backend.sh`. No hace falta revisión protegida.

## 4. Pruebas propuestas (`tests/test_active_simulation_binding.py` y ajustes)

Con directorios de lifecycle sintéticos, `inspect_active_execution` y `read_container_inventory` como dobles:

1. START `FINISHED` + misma ejecución + raíz única con `argv` y `profile_tag` correctos → `BOUND`, con el owner y el perfil del registro.
2. El último registro es un STOP → `BLOCKED`.
3. START `UNCONFIRMED` → `BLOCKED`. Un registro ilegible o JSON roto → `UNKNOWN`.
4. Lease `lifecycle.json` presente, restricción activa o sesión pasiva o diagnóstica abierta → `BLOCKED`.
5. `container_started_at` o `boot_id` distintos (reinicio) → `BLOCKED` (owner antiguo).
6. `profile_tag` distinto del perfil del registro → `BLOCKED`.
7. `argv` de otro perfil (por ejemplo, el registro dice `two_drones_no_camera` y la raíz lleva `bridge_variant:=reduced`) → `BLOCKED`.
8. Dos raíces, ninguna raíz o `ambiguous` no vacío → `BLOCKED`.
9. `launch_state_mtime` fuera de la ventana del START → `BLOCKED`.
10. `check_bound_simulation_ready`: si la vinculación cambia entre antes y después de la readiness → `BLOCKED`. La readiness se pide con el perfil vinculado (se comprueba con un doble de `subprocess` y `TFG_SIM_PROFILE`).
11. Puerta con `one_drone_no_camera` vinculado y una misión de `drone_02` → `VEHICLE_NOT_IN_ACTIVE_PROFILE`. Con `drone_01` → sigue al resto de comprobaciones.
12. Grafo: si la vinculación cambia entre `readiness_node` y `execute_node` → `BLOCKED` sin llamar al ejecutor (doble que falla si se invoca).
13. H2: si cambia el owner entre la primera y la segunda misión → la segunda queda `BLOCKED`.
14. Regresión: ningún camino llama ya a `check_simulation_ready()` sin perfil (búsqueda por AST en `tools/`, `graph/` y `multiagent/`).
15. `APPROVED` + `READY` + `BOUND` sin la autorización explícita de prevuelo → sin ejecución (pruebas existentes de la puerta y del grafo).

## 5. Orden propuesto

1. Experimento de un dron, ya preparado.
2. Implementar J4 (solo archivos libres), con sus pruebas y la suite completa.
3. Revisión de Codex.
4. Primer vuelo de `v1` con el perfil que se elija, si el RTF lo permite, con AUT-4 explícita.
