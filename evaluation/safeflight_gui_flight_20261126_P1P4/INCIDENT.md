# Incidente: vuelo SITL manual P1–P4 desde SafeFlight Desktop (26/11/2026)

Solo simulación (contenedor `tfg-safeflight-sitl`, ArduCopter SITL 4.8.0-dev). Evidencias originales copiadas sin
modificar a `container/` (con `container.SHA256SUMS`) y `safeflight_logs/`.

## Veredicto

| Nivel | Estado |
|---|---|
| Trayectoria (P1–P4 alcanzados) | **COMPLETADA**: los 4 puntos alcanzados (cerca de 0,23 / 0,06 / 0,13 / 0,00 m, a 5,0 m) |
| Misión (aterrizaje y desarmado) | **NO COMPLETADA**: no hubo LAND/RTL ni DISARM |
| Estado final del vehículo | ARMADO, GUIDED, en estacionario sobre P4 a 5 m (seguía así al revisar, t = 1692 s) |
| Contenedor / ArduCopter / MAVProxy | Vivos (exit 0, sin OOM); **no** murió la simulación |
| SafeFlight | Proceso vivo y misma ventana `flet.exe`; **la sesión de página se cerró** y con ella el enlace MAVLink |

## Cronología (t0 = 19:11:29.6Z, inicio del tlog)

| t (s) | Hora UTC | Evento |
|---|---|---|
| 0–41 | 19:11:30–19:12:11 | SITL arranca, EKF y GPS listos |
| 221, 289 | 19:15:10, 19:16:18 | HEARTBEAT ajenos con SYSID 1/1 (`seq` siempre 1, GUIDED armado): generador sintético externo en el enlace — ver abajo |
| — | 19:30:08 | SafeFlight (worktree `SafeFlightDesktop-sitl-auth`) arranca; sesión SITL autorizada (log l. 39) |
| 1369.2 | 19:34:18.8 | SafeFlight → GUIDED (ACK aceptado) |
| 1369.5 | 19:34:19.1 | ARM (aceptado); 1370.1 armado |
| 1370.3 | 19:34:19.9 | TAKEOFF 5 m (aceptado); altura máx. 5,06 m |
| 1377.0 → 1382.0 | | P1 enviado → alcanzado (0,23 m) |
| 1381.6 → 1387.0 | | P2 enviado → alcanzado (0,06 m) |
| 1386.6 → 1396.3 | | P3 enviado → alcanzado (0,13 m) |
| 1394.7 → ≈1403.6 | | P4 enviado → «Waypoint 4 alcanzado», «Trayectoria completada» (radio 1,5 m) |
| 1403.9 | 19:35:13.5 | Último mensaje de SafeFlight (HEARTBEAT); log: `SESIÓN CERRADA (close)` → `DroneManager global destruido` → nueva sesión de página |
| 1404–1692 | | El vehículo sigue armado en GUIDED sobre P4; MAVProxy (255/230) sigue enviando HEARTBEAT |

Recorrido 139,7 m; velocidad horizontal máxima 9,65 m/s (el slider de velocidad de SafeFlight no se envía; manda
el autopiloto).

## Causa raíz

1. **Defecto de SafeFlight (corregido):** un cierre/recarga de la página Flet (`page.on_close`) ejecuta
   `_on_closing`, que destruía el `DroneManager` global y su enlace aunque el vehículo estuviera armado. La
   ventana se reconectó con una sesión nueva sin enlace: el vehículo quedó en vuelo sin estación de tierra.
   El disparador exacto del cierre de página (0,3 s después del último waypoint) no queda registrado: el log no
   tiene marcas de tiempo, `flet.exe` no se reinició y no hay errores en el registro de Windows.
2. **Por qué no actuó el failsafe:** `FS_GCS_ENABLE=1`, pero MAVProxy envía su propio HEARTBEAT al autopiloto;
   para ArduCopter la estación de tierra nunca se perdió. Mismo riesgo con la Raspberry Pi y el Cube real.
3. **Emisores ajenos:** a las 19:15 y 19:16 entraron en el enlace HEARTBEAT con SYSID 1/1 de un generador
   sintético (coinciden con `scripts/mavlink_test_sender.py --armed --mode 4`, destino por defecto
   `127.0.0.1:14560`). No coinciden con el vuelo (19:34) pero demuestran que el puerto 14560 puede recibir
   emisores externos; DroneKit en `udpin` envía los comandos a todos los emisores que ha visto.

## Corrección mínima (rama `feature/desktop-sitl-authorization`)

`DroneManager.retain_link_on_ui_close`: si el vehículo está armado o hay sesión de control, cerrar la página
conserva enlace, supervisión y `DroneManager`; los controladores se detienen y la sesión queda SUSPENDIDA (solo
LAND/RTL) sin enviar ningún comando; CONECTAR en la página reconectada recupera el enlace. 4 pruebas nuevas.
