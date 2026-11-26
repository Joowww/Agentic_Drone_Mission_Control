# Siguiente incremento: misión coordinada 2 ArduCopter + 1 ArduRover (propuesta, 26/11/2026)

Reutiliza solo piezas ya demostradas; no repite hitos cerrados.

## Lo que ya existe y está acreditado

| Pieza | Evidencia |
|---|---|
| Hermes → MCP → EETAC → LangGraph genera un `.plan` por vehículo | session-h01 (2 drones + rover, 24/11); f47a70d4 (rover, 26/11) |
| Dron: ejecución GUIDED protegida (GUIDED, ARM, TAKEOFF, waypoints, regreso, LAND) | H2, SITL 24/10 (`COPTER_GUIDED_SEQUENCE_H2`); el supervisor prepara la petición exacta (`DroneH2RequestAdapter`), nunca la envía |
| Rover: `.plan` → objetivos GUIDED en Gazebo, cierre y restauración | 29cb7a93 y f47a70d4 (`PLAN_MISSION_COMPLETED`) |
| Informe, visor web y enlace misión ↔ sesión por SHA-256 del plan | f47a70d4 |

## Límite medido que condiciona el diseño

| Mundo Gazebo en el portátil | RTF |
|---|---|
| 2 drones + rover, sin cámaras | 0,24 |
| 1 dron | 0,41 |
| Solo rover (demo aislada) | 0,66 |

El ejecutor del rover exige RTF ≥ 0,5 (presupuesto derivado de la ruta); en el mundo conjunto no se cumple.

## Propuesta: coordinación por dependencias, mundos separados, un solo supervisor

1. **M5a — Planificación conjunta (offline).** Escenario `gazebo_joint_v1` = el del rover + dos sectores aéreos
   cerca del origen de `runway.sdf` (alturas y velocidades dentro de los límites de H2). Hermes/EETAC planifica
   «dos drones inspeccionan los sectores; después el rover visita los tres puntos». Validación por vehículo con
   `plan_dispatch` y prueba de que los tres `.plan` son aceptados por sus ejecutores (como `691e907b` hoy).
2. **M5b — Drones.** Petición H2 preparada por el supervisor para `drone_1` y `drone_2` (perfil de un dron, RTF
   0,41, uno tras otro; o `two_drones` si se mide RTF suficiente). Resultado `safeflight.sitl-result` ingerido por
   el supervisor.
3. **M5c — Rover condicionado.** El supervisor solo libera el `.plan` del rover cuando los resultados de los
   drones son `COMPLETED` (dependencia ya modelada en el planificador). Ejecución con la sesión protegida actual
   (`prepare-motion --route-plan` + 7 autorizaciones).
4. **M5d — Informe y web conjuntos.** Una misión con tres vehículos: estado por vehículo, rutas previstas, y la
   trayectoria del rover; para los drones hace falta grabar su telemetría (traza equivalente a `trace.jsonl`).
5. **M5e — Simultaneidad real** en la máquina remota (mundos en paralelo o un mundo con RTF suficiente), según
   `docs/remote-simulation-architecture.md`.

## Bloqueos actuales

- El host se ha reiniciado (boot `ec57bbac…`) y Docker Desktop no está en marcha: el ciclo de vida protegido de
  drones necesita su sucesor de arranque y sus autorizaciones; el contenedor del rover, su START protegido.
- La grabación de telemetría de los drones para la web no existe aún.
- `executors.py` todavía describe el rover como BLOCKED: hay que conectarlo al ejecutor acreditado
  (`prepare-motion`) manteniendo que el supervisor prepara y el operador autoriza.

## Primer paso concreto propuesto

M5a completo y offline (escenario conjunto, misión Hermes/EETAC, validación de los tres `.plan` contra sus
ejecutores, conexión de `executors.py` al ejecutor del rover) — sin ninguna operación protegida.
