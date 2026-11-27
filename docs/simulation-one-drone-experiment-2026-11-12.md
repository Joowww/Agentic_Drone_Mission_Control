# Experimento `one_drone_no_camera` (B) frente a `two_drones_no_camera` (A)

Plan del 12/11, **no ejecutado**. Objetivo: saber si el coste del hilo principal de Gazebo (~3,2 ms de CPU por paso de
1 ms con dos drones) depende del número de vehículos.

Mismas reglas que [simulation-lean-bridge-experiment-2026-11-12.md](simulation-lean-bridge-experiment-2026-11-12.md):
- el checkout principal;
- los comandos de lifecycle sin envoltorios y una vez cada uno;
- solo lectura de `/proc` (sin `ptrace` ni `gdb`);
- evidencias nuevas con `SHA256SUMS`;
- el contenedor nunca se para.

## Qué cambia

`one_drone_no_camera` es `two_drones_no_camera` (bridge completo) con `drone_count:=1`.

| | A (`two_drones_no_camera`) | B (`one_drone_no_camera`) |
| --- | --- | --- |
| Mundo y física | `runway`, paso de 1 ms | Igual |
| Modelo | Iris sin cámara | Igual |
| Vehículos | `drone1/v1` (sysid 1, 5760) y `drone2/v2` (sysid 2, 5770) | Solo `drone1/v1` (sysid 1, 5760) |
| SITL / DDS | 2 `arducopter`, 1 `micro_ros_agent` | 1 `arducopter`, 1 `micro_ros_agent` |
| Parámetros de ArduPilot, sensores y plugins | — | Igual |
| Referencia | RTF 0,2572 (owner `dd0d1a2d`, 12/11 16:37Z) | Por medir |

## Requisito previo

El perfil está en `tools/simulation_profiles.py` (lector fijado). Antes de cualquier START hay que aplicar el sucesor
`EXACT_CONSUMER_SUCCESSOR_V1` revisado (P3 con la autorización de Joel y P4 con el precheck `SATISFIED`).

El primer precheck tras un rato inactivo puede dar `fresh_observation` (el primer `docker exec` en frío). Una segunda
lectura de solo lectura lo resuelve.

## Secuencia (START y STOP con autorización propia)

```bash
.venv/bin/python -m tools.simulation_lifecycle start --headless --profile one_drone_no_camera
bash /home/joelm/TFG/recovery-evidence-2026-11-12-ab/measure.sh B1D <owner> <directorio de evidencias nuevo>
.venv/bin/python -m tools.simulation_lifecycle stop --profile one_drone_no_camera
```

**Antes de medir, en solo lectura:**
- `gz model --list` debe dar `runway` y `drone1`, **sin `drone2`**;
- `docker top` debe mostrar 1 `arducopter` (`--instance 0 --sysid 1`), 1 `mavproxy`, 1 `parameter_bridge` en `/drone1` y 1 `micro_ros_agent` en 2019;
- en `ros2 topic list`, `/ap/v1/*` y `/drone1/*`, sin `/ap/v2` ni `/drone2`.

**Durante la medida:** `measure.sh` (en `/home/joelm/TFG/recovery-evidence-2026-11-12-ab/`) hace dos ventanas de 20 s y muestreo de `/proc`. Los pasos de `drone_02` saldrán `REFUSED` porque el vehículo no está en el perfil. Es lo esperado y se anota; se mide solo `drone_01`.

**Después:** STOP, S8 y precheck `SATISFIED` a los ≥ 60 s.

## Qué se mide y cómo se interpreta

Para cada ventana:
- RTF con los dos relojes;
- CPU total de `gz sim`, de su hilo principal, de `arducopter`, `mavproxy` y del bridge;
- memoria;
- frecuencias y edades de `odometry`, `status` y `navsat`;
- acreditación;
- «Drained» y errores.

| Resultado de B | Interpretación |
| --- | --- |
| RTF ≈ 2 × A (≈ 0,5) y hilo principal parecido | El coste por paso escala con los vehículos (*lockstep* en serie y plugin por dron). Con dos drones el límite sigue siendo el cálculo por vehículo |
| RTF ≫ 2 × A (por ejemplo, ≥ 0,8) | Hay además un coste no lineal (contactos entre drones, colisiones, contención) |
| RTF ≈ A | El coste es fijo (mundo, render inicial, sistemas globales) y no depende de los drones |

- **Readiness:** solo si B alcanza RTF ≥ 0,5 en `drone_01` con muestras `MEASURED`. Una sola llamada a `check_simulation_ready(profile='one_drone_no_camera')` y `v1` «Armable». Sin usar `mission_execution_gate`, que sigue ligado al perfil por defecto hasta resolver J4.
- **Sin armar ni mover.**

## Siguiente paso según el resultado

Si un dron alcanza RTF ≥ 0,5:
1. Implementar J4 ([diseño](j4-active-simulation-binding-2026-11-12.md)).
2. Revisión técnica independiente antes de continuar.
3. Primer vuelo corto de `v1` con `one_drone_no_camera`, con AUT-4 explícita (`missions/examples/simulation_navigation_smoke.json`).

Los dos drones simultáneos quedan para después, con la causa del coste ya identificada.
