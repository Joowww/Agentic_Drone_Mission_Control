# Experimento `two_drones_no_camera` (B) frente a AUT-3 (A)

Este plan está preparado el 11/11 y **no se ha ejecutado**. Cada paso con efectos necesita la autorización indicada.

Todo se ejecuta desde `/home/joelm/TFG/Agentic_Drone_Mission_Control`, nunca desde un *worktree*. Los comandos de
lifecycle van sin envoltorios (`timeout`, `env`, `nohup`) y cada uno se ejecuta una sola vez. Las evidencias se guardan
en un directorio nuevo, `/home/joelm/TFG/recovery-evidence-2026-11-1X-noncam/`, con su `SHA256SUMS`.

| Referencia | Valor |
| --- | --- |
| Contenedor | `/tfg-ardupilot-gazebo` `0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f` |
| Arranque del host y del contenedor | `eb037bb3-ab16-436b-bfca-4845d67aa793`, `StartedAt` `2026-11-11T15:19:48.814402903Z` |
| Cadena histórica | `891dab60-75f4-4008-b63d-2623ca5221a4`, que hoy termina en `b8ac9176…` |
| Base A (AUT-3, owner `23cf91d0-…`) | RTF 0,045 (Gazebo) y 0,044–0,048 (ArduPilot). CPU del contenedor 351–480 %: `gz sim` ~165 % (un hilo ~91 %), cada `arducopter` ~58–64 %, cada `mavproxy` ~13–21 %. «Drained n packets» de los dos drones cada ~2,5 s reales. Readiness `ERROR` a los 180 s (`v2` «Armable» en el intento 14, `v1` nunca) |

## A. P3 (aplicación) y P4 (comprobación)

**P3** se ejecuta solo con el texto de Joel `AUTHORIZE_DIAGNOSTIC_DISPOSITION 891dab60-75f4-4008-b63d-2623ca5221a4 <S'>`.
Justo antes se repite R0 de [simulation-recovery-2026-11-11.md](simulation-recovery-2026-11-11.md) §2.2, adaptado al
estado actual:
- precheck `BLOCKED` por el cambio de lector, y por ningún otro motivo;
- contenedor `running` con el `StartedAt` de la tabla, un solo `bash` y el `ros2-daemon` residual;
- en `vehicle_locks`, solo `history`, `registry.lock` y `v1.execution.lock`.

```bash
sha256sum missions/generated/historical_dispositions/891dab60-75f4-4008-b63d-2623ca5221a4/intent.json missions/generated/historical_dispositions/891dab60-75f4-4008-b63d-2623ca5221a4/originals.json missions/generated/historical_dispositions/891dab60-75f4-4008-b63d-2623ca5221a4/revisions/*/*.json
.venv/bin/python -m tools.rover_xrce_trace.historical_disposition apply-successor-reviewed --owner 891dab60-75f4-4008-b63d-2623ca5221a4 --scope-sha256 <S'> --authorization "AUTHORIZE_DIAGNOSTIC_DISPOSITION 891dab60-75f4-4008-b63d-2623ca5221a4 <S'>"
```

**P4**, solo lectura:
```bash
.venv/bin/python -m tools.rover_xrce_trace.historical_disposition diagnostic-precheck
.venv/bin/python -m tools.rover_xrce_trace.historical_disposition query --owner 891dab60-75f4-4008-b63d-2623ca5221a4
```

Se acepta con:
- precheck `SATISFIED`, `disposition_consumed: true`, `scope_changed_fields: []`;
- la cadena termina en `<S'>`, con el protocolo `EXACT_CONSUMER_SUCCESSOR_V1` y `reader_revision` limitado a `tools/simulation_profiles.py`;
- los hashes anteriores no cambian y solo se añade `revisions/<S'>/`.

Fallos posibles:
- **Error antes de escribir:** no hay efectos. Se repite P2, y un S' distinto necesita autorización nueva.
- **Salida perdida:** solo `query`, nunca un segundo `apply`.
- **`APPLYING_UNCONFIRMED`:** no se reintenta, ni se borra ni se edita nada. Se informa.

**Si el contenedor se reinicia entre P2 y P4,** cambia `StartedAt` y S' deja de servir (§2.1 del procedimiento).

## B. START controlado (AUT-B1)

Precondiciones, todas de solo lectura:
- P4 aceptado;
- `git status` limpio y HEAD igual al revisado en P2;
- el contenedor de la tabla, con un solo `bash` y el `ros2-daemon`;
- `protected_session_state()` → `[] CLOSED None`;
- `pgrep` de procesos de rol vacío;
- las tres políticas en `False`;
- opcional, decisión de Joel: parar antes los contenedores ajenos (`kind-control-plane` usaba ~34 % de CPU) y anotarlo, porque cambia el host respecto a A.

Una sola vez, en segundo plano y guardando la salida:
```bash
.venv/bin/python -m tools.simulation_lifecycle start --headless --profile two_drones_no_camera
```

Se acepta con `SUCCESS`, una operación `FINISHED` con `"profile": "two_drones_no_camera"`, `"gui": false` y
`movement_authorized: false`.

Un `ERROR`, `BLOCKED`, `UNCONFIRMED` o un resultado perdido detienen la secuencia:
- no se reintenta;
- se inspecciona con `.venv/bin/python -m tools.simulation_lifecycle inspect-start-close`;
- un cierre necesita autorización nueva.

## C. Owner y vínculo de cada muestra

- **El owner** es `operation.owner_id` de la salida JSON del START. El registro queda en `missions/generated/simulation_lifecycle/<owner>/operation.json`, y `backend.log` en el mismo directorio.
- **Cada muestra de métricas** recibe `--lifecycle-id <owner>`. `rover_sim_metrics` exige que ese registro sea un START `FINISHED` cuyo perfil contenga el vehículo, y que el contenedor muestreado sea la ejecución activa.
- **En el `binding` de cada salida** hay que comprobar:
  - `lifecycle_id == <owner>`;
  - `profile == "two_drones_no_camera"`;
  - `vehicle.vehicle_id` correcto;
  - `environment_execution.container_started_at` igual al de la tabla.
- Cada archivo de evidencia lleva el owner en el nombre: `B-<owner8>-drone_01.json`.

## D. RTF sin mezclar diagnóstico y medidas acreditadas

```bash
.venv/bin/python -m tools.rover_sim_metrics 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f --lifecycle-id <owner> --vehicle drone_01 --window-s 20
.venv/bin/python -m tools.rover_sim_metrics 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f --lifecycle-id <owner> --vehicle drone_02 --window-s 20
```

Primero se toman con los vehículos en reposo, después de la readiness (E). Se repiten una segunda vez para ver si son
estables.

- **Acreditada:** solo la muestra con `summary.accreditation == "MEASURED"` y `accreditation_reasons == []`. En ella valen `summary.real_time_factor` (reloj de Gazebo), `clocks.ardupilot.real_time_factor` y las edades de recepción y de origen.
- **`NOT_ACCREDITED`:** el RTF y las frecuencias se anotan como *diagnósticos*, con sus motivos (`STREAM_NOT_FRESH:*`, `CLOCK_REGRESSION_OR_RESET`…). Nunca cuentan para el criterio de vuelo.
- **`container_load`** es de todo el contenedor, nunca de un dron.

## E. Readiness de v1 y v2

Una sola vez, sin repetirla en bucle:
```bash
.venv/bin/python -c "import json;from tools.simulation_status import check_simulation_ready as c;print(json.dumps(c('two_drones_no_camera')))"
```

Solo consulta `/ap/vN/prearm_check`, que no arma. Se acepta con `ready: true` / `READY` en menos de 180 s, `status`
`PASS` y `prearm` `PASS` («Vehicle is Armable») para `v1` y `v2`. Se anota el número de intentos por vehículo; en A
fueron 15 sin éxito y 14.

`mission_execution_gate` llama a `check_simulation_ready()` con el perfil por defecto (`two_drones`). Las comprobaciones
observables son idénticas, pero esa readiness no queda ligada al perfil del START (riesgo J4).

## F. Desaparición de las pausas por fotograma

Todo en solo lectura, sobre el último directorio de log de Gazebo:
```bash
docker exec 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f bash -c 'L=$(ls -td /root/.gz/sim/log/* | head -1)/server_console.log; echo $L; grep -c "Drained n packets" $L; grep -c "GstCameraPlugin\|CameraZoomPlugin" $L; grep "Drained n packets" $L | tail -20'
docker exec 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f bash -lc 'gz topic -l | grep -ci camera'
```

- **Pausas:** contar los «Drained» con marca de tiempo dentro de cada ventana de D, y calcular el intervalo medio.
  - En A había una pareja cada ~2,5 s reales, coincidiendo con el periodo de 0,1 s simulados de la cámara.
  - En B se acepta con 0 «Drained» periódicos. Alguno aislado durante el arranque es tolerable.
- **Cámara:** ninguna línea de `GstCameraPlugin` ni de `CameraZoomPlugin`, y ningún topic de cámara.
- **Modelos:** `gz model --list` debe mostrar `runway`, `drone1` y `drone2`.

## G. Comparación con A

En la misma ventana que D:
- `docker top <contenedor> -eo pid,pcpu,nlwp,etime,comm` y `docker stats --no-stream`;
- la CPU por hilo de `gz sim` durante 5 s, con el mismo método que en el diagnóstico de A: lectura de `/proc/<pid>/task/*/stat` dentro del contenedor (evidencia `D1-gz-threads.txt`);
- `free -m` y `uptime` en el host.

| Medida | A | B | Fuente |
| --- | --- | --- | --- |
| RTF, reloj de Gazebo (`drone_01`/`drone_02`) | 0,045 / 0,046 (diag.) | | D |
| RTF, reloj de ArduPilot | 0,044 / 0,048 (diag.) | | D |
| Acreditación | `NOT_ACCREDITED` en los dos | | D |
| CPU del contenedor | 351–480 % | | G |
| `gz sim` (hilo más cargado) | ~165 % (~91 %) | | G |
| Cada `arducopter` / `mavproxy` | ~58–64 % / ~13–21 % | | G |
| Memoria del contenedor | 1,2 GiB | | G |
| «Drained» por minuto | ~48 (pareja cada ~2,5 s) | | F |
| Readiness | `ERROR` a los 180 s | | E |

## H. STOP protegido de B (AUT-B2)

Antes de pararlo:
- se lee una vez `/ap/v1/status` y `/ap/v2/status` (`armed: false`);
- se comprueba que el owner es el de C;
- se comprueba que no hay restricciones ni estados inciertos.

Una sola vez:
```bash
.venv/bin/python -m tools.simulation_lifecycle stop --profile two_drones_no_camera
```

Se acepta con `SUCCESS` y `remaining: []` en `backend.log`. Después, S8:
- `docker top` muestra solo `bash` y el `ros2-daemon`;
- no queda ningún puerto del perfil abierto;
- el contenedor sigue `running` con el mismo `StartedAt`;
- a los ≥ 60 s, `diagnostic-precheck` da `SATISFIED`.

**Si el STOP falla o queda incierto,** no se repite ni se matan procesos: se informa. **Nunca** se para el contenedor.

## I. Si el RTF sigue por debajo de 0,5

1. **RTF de B ≥ 0,23** (5 × A) sin «Drained»: la hipótesis queda confirmada y el límite pasa a otro sitio. Se repite el diagnóstico pasivo de A (CPU por hilo, `wchan`) para localizarlo.
2. **Siguiente hipótesis: la GPU.** El render usa `D3D12 (Intel(R) UHD Graphics)` y no la NVIDIA, aunque estén sus bibliotecas en `/usr/lib/wsl/lib`.
   - Seleccionar el adaptador con `MESA_D3D12_DEFAULT_ADAPTER_NAME=NVIDIA` solo para el servidor de Gazebo.
   - Vía revisable: `SetEnvironmentVariable` en `tfg_demo_2drones.launch.py`, que no está fijado. Vía no revisable: `start_sim_backend.sh`, fijado y no revisable en el mismo arranque.
   - Sin tocar drivers ni dispositivos.
   - Antes, comprobar en solo lectura que Mesa D3D12 lista la NVIDIA, sin arrancar Gazebo.
3. **Si B no mejora nada** (RTF < 0,1): la cámara no era el cuello. Se revisan:
   - el `lock_step` y el paso de 1 ms (1000 pasos por segundo simulado con dos SITL en *lockstep*);
   - el reparto de núcleos;
   - la carga de los contenedores ajenos.
   Ningún cambio de física se aplica sin revisión.
4. **En todos los casos:** se registra B como medida, nunca se declara un vuelo validado y se cierra con H.

## J. Condiciones para autorizar el primer vuelo de v1 (AUT-4)

1. **RTF:** B cumple RTF ≥ 0,5 en `drone_01` y `drone_02` con muestras `MEASURED`, en las dos ventanas de D. Con un RTF entre 0,3 y 0,5, la misión de ~4 min duraría ~8–13 min reales: se decide aparte.
2. **Readiness:** `READY` con `v1` y `v2` «Armable»; sin «Drained» periódicos; identidad `drone1→v1` (sysid 1, 5760) y `drone2→v2` (sysid 2, 5770), con un solo `micro_ros_agent` en 2019.
3. **Ciclo completo limpio:** START → medida → STOP → precheck `SATISFIED`. El vuelo se hace en un START nuevo, no en el del experimento.
4. **El camino de misión debe usar la misma simulación que se ha medido.** `mission_execution_gate` comprueba la readiness del perfil `two_drones` por defecto: es equivalente en lo observable, pero hay que aceptarlo expresamente o ligarlo al perfil del START antes del vuelo, con un cambio aparte y revisado.
5. **La misión:** `missions/examples/simulation_navigation_smoke.json` (`drone_01→v1`, 1 waypoint), validada `APPROVED` offline, con `start_virtual_preflight(..., "w1-two-drones-v1-r01")` de `tools.virtual_preflight_jobs`. Se acepta con un informe `PASSED` del grafo, pose final a ≤ 1 m del despegue, `armed=false` y `flying=false`.
6. **Autorizaciones explícitas de Joel:** AUT-4 para la misión de `v1` y el STOP posterior. AUT-5 (`v2`) solo si AUT-4 pasa.

Esto valida cada dron por separado, **no** la coordinación simultánea.
