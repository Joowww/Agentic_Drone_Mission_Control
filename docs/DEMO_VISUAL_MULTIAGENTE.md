# Demo visual: de la petición al vuelo SITL (para Toni, unos 5 minutos)

Muestra la misión ya realizada (`EXE-240672bc97e8`, REAL_SITL, `COMPLETED`) a partir de su evidencia sellada.

**No necesita** arrancar SITL, Docker, proveedores LLM ni red. El visor es de solo lectura: no ejecuta ni autoriza nada.

## Arranque

Desde el worktree de esta rama, con el `.venv` del proyecto:

```bash
PYTHONPATH=. .venv/bin/python -m mission_control viewer --port 8765
```

Salida esperada: `Mission viewer on http://127.0.0.1:8765`.

Abre `http://127.0.0.1:8765/story.html`. En el selector aparecen siete entradas: la misión REAL_SITL y seis ejecuciones
registradas de los cuatro modos.

## Guion (unos 5 minutos)

| Min | Qué enseñar | Dónde | Qué se ve |
|---|---|---|---|
| 0:00 | **El modo** | banda superior | `REAL_SITL` en verde: «Reproducción de evidencia REAL_SITL registrada… No es un vuelo en directo» |
| 0:30 | **La petición** | §1 | texto original; misión `SUP-20261128T143626Z-cfd65e71bf`, manifiesto `497b8ba0…`; agentes deterministas y heurísticos, sin LLM |
| 1:00 | **Los agentes** | §2 | SupervisorAgent (16 mensajes), dos DroneAgent y un RoverAgent |
| 1:30 | **Trazabilidad** | §3, una tarjeta por vehículo | delegación → propuesta → validación del Supervisor → `ACCEPT_PLAN_PENDING_AUTHORIZATION` → revalidación → aprobación de `joelm` → coordinador → SYSID → evidencia de finalización |
| 2:30 | **Trayectorias** | §4, pulsar ▶ | planificada (discontinua) frente a ejecutada (MAVLink del `tlog`), con la hora UTC registrada |
| 3:15 | **Vehículos** | §5 | `COMPLETED`; velocidad máxima frente a límite (3,11/3,333, 2,55/2,778 y 0,44/0,5 m/s); distancias a waypoints; modos |
| 3:45 | **Orden causal** | §6, filtrar por `mavlink` / `coordinator` | `EXECUTE` → GUIDED → armado → despegue → `LAND` → en tierra → desarmado → `RESULT`; el rover arranca 0,003 s después del segundo dron |
| 4:15 | **Métricas** | §7 | planificación 0,19 s · admisión 39,3 s · drones 51,1 s · rover 40,6 s · total 131,0 s · 206 comandos, 0 rechazados |
| 4:40 | **Verificación** | §8 | `sitl_verify` 22/22; sellos 23 + 91 verificados; manifiesto = aprobación = ejecutado en los tres planes |

Después, opcional: elige `[SIMULATED_ADAPTERS] route-fault` para enseñar la replanificación del RoverAgent y la
autorización antigua rechazada (`MANIFEST_SUPERSEDED`). Los modos REPLAY y OFFLINE_VALIDATION llevan sus propias bandas.

## Exportar métricas y series (CSV/JSON)

```bash
PYTHONPATH=. .venv/bin/python -m multiagent.supervisor.mission_story export --out /tmp/demo-export
```

Genera:
- `story.json` y `metrics.json`;
- `phases.csv`, `vehicles.csv`, `waypoints.csv` y `timeline.csv`;
- `trajectory_<vehículo>.csv`, con `t_s` como primera columna, que PlotJuggler carga con *Data > Load CSV*;
- `export-manifest.json`, con los hashes.

Opik: se reutilizan los `opik_dry_run.json` ya registrados (`DRY_RUN_NOT_SENT`); no se envía nada.

## Relojes

| Datos | Reloj |
|---|---|
| Mensajes de agentes, aprobaciones y decisiones del coordinador | UTC del host |
| Transiciones MAVLink y posiciones | hora UTC de recepción que pymavlink escribe en el `tlog` (mismo reloj) |
| `t` de `events.jsonl` | reloj monotónico del adaptador: se muestra como segundos relativos y no se coloca en UTC (ver la nota del §6) |

Capturas reales de esta interfaz: `evaluation/visual_demo_20261128/captures/`.
