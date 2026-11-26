# Estado de integración (26/11/2026, noche)

Nada fusionado en `main` ni publicado.

## Ramas

| Rama | Dónde | Contenido nuevo hoy |
|---|---|---|
| `integration/tfg-2026-11-25` (unificada) | worktree `Agentic_Drone_Mission_Control_unified` | todo lo siguiente, por merge (rama del rover) y cherry-pick (supervisor) |
| `integration/rover-isolated-demo` | checkout principal | incidente P1–P4 (`032824183`), harness SafeFlight SITL v2 (`299c3224f`, `c14f4fe9f`), docs |
| `integration/multiagent-supervisor` | worktree `_supervisor` | coordinador 2+1 (`ab43ee4f3`), `run-sim` y visor (`71953c415`), arreglo CLI (`d87785d05`) |
| `feature/desktop-sitl-authorization` (repo SafeFlight) | worktree `SafeFlightDesktop-sitl-auth` | sesión SITL (`270841e`), cierre de página en vuelo (`d1b0609`), fixtures `executor.log` (`2b469c3`), matriz de validación (`1e6e9b7`) |

La rama unificada se reescribió para quitar trailers de coautoría (mapa en
`docs/integration-trailer-cleanup-2026-11-25.md`): los commits del supervisor entran por **cherry-pick**.

## Comprobaciones

- Unificada contra `main`: `git merge-tree` sin conflictos; 0 trailers de coautoría.
- Revisión de fuentes (`start_sim_backend.sh`, `present_recovery.py`): cadenas ancla + parche registrado →
  archivo actual → fijación de la revisión del 24/11, recalculadas en cada prueba
  (`docs/reviews/source-revisions-2026-11-26.md`). Invariantes revisados: solo el perfil `rover_only` cambia
  (despliegue privado verificado por hash; exclusión pasivo/diagnóstico); la adquisición final exige
  continuidad preparación→ventana final (boot, contexto de reloj, ejecución inicial, `init_ticks`).
- Pruebas afectadas en la unificada tras los cambios de hoy: 1676 pasan, 0 fallan.
- Batería completa en worktree limpio: ver `docs/test-environment.md` (resultado de esta noche al pie).
- Evidencias `f47a70d4`: 18/18 archivos con el hash registrado; idénticas en ambas ramas.
- SafeFlight Desktop (rama SITL): 330 pasan desde un clon limpio.

## Criterios pendientes antes del merge a `main`
1. Revisión humana del resultado de la batería completa de esta noche.
2. Decidir si `feature/desktop-sitl-authorization` se integra en la rama de Desktop (repo SafeFlight).
3. Opcional: prueba del failsafe del vehículo con corte solo del tramo UDP y MAVProxy sin heartbeat propio.
4. Autorización explícita de merge y push.
