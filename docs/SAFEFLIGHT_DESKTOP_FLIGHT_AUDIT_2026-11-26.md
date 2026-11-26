# SafeFlight Desktop — auditoría del camino al vuelo físico (26/11/2026)

Revisión **solo lectura** del código. No se ha conectado al dron, no se ha ejecutado ninguna aplicación y no se ha
modificado ningún repositorio de SafeFlight. «Existe un botón» no se ha tomado como «funciona».

## 1. Qué es cada versión (comprobado)

| | Versión | Código | Cómo se ha comprobado |
|---|---|---|---|
| **A** | `C:\Users\joelm\SafeFlightDesktop`, `main` v0.0.18 + cambios **sin commit** (`App_flet.py` 18/11 12:07, `models/HeartbeatMonitor.py`) | DroneKit, sin CommandGuard | lectura del código |
| **B** | `C:\Users\joelm\SafeFlightDesktop-GitHub`, `feature/mission-plan-import` 0.3.0 (`bdaec12`) | DroneKit + `CommandGuard` + perfiles | lectura del código y de su `docs/evaluation/validation-matrix.md` |
| **C** | `dist_v0_2_rc\SafeFlightDesktop\SafeFlightDesktop.exe` (18/11 13:43) | **idéntico a A tal como está hoy** | extraído el archivo PyInstaller y comparado el bytecode (Python 3.12): `App_flet` y los 6 `models/*` coinciden con la copia de trabajo de A; `HeartbeatMonitor` **no** coincide con el `HEAD` de A |

Consecuencia: A (`python App_flet.py`) y C (`.exe`) ejecutan el mismo código. El `.env` de A fija
`ENV_MODE=prod` y `SIM_conn_str`/`REAL_conn_str = udpin:0.0.0.0:14560`; en ambos casos la conexión es la misma.

**Defecto del `HEAD` de A corregido solo en la copia sin commit:** en `HEAD`, `HeartbeatMonitor` calculaba
`time.time() - vehicle.last_heartbeat`, pero DroneKit ya devuelve los segundos desde el último HEARTBEAT; el
resultado es enorme y dispara la «pérdida de enlace» (y un LAND) nada más conectar. Si alguien hace `git checkout`
o `git stash` en A, vuelve el defecto.

## 2. Enlace Raspberry Pi → MAVProxy → Desktop

- Desktop (A, B, C) abre `udpin:0.0.0.0:14560`: **escucha** en el puerto UDP 14560 del PC Windows
  (`models/DroneConnection.py`, DroneKit `connect(..., heartbeat_timeout=30, timeout=90, wait_ready=False)`).
- MAVProxy con `--out=udpout:<IP_PC>:14560` **envía** a ese puerto. pymavlink (`udpin`) contesta a la dirección y
  puerto de origen del último paquete recibido, y MAVProxy reenvía al Cube lo que recibe por una salida `udpout`.
  El canal es **bidireccional sin configuración adicional en la Pi**: los comandos de Desktop llegan al Cube a
  través de MAVProxy. (Comportamiento estándar de pymavlink/MAVProxy; **no** comprobado en este hardware).
- `--target-system=1` debe coincidir con `SYSID_THISMAV` del Cube (por defecto 1).

Bloqueos de comunicación posibles:
1. **IP del PC**: `udpout` necesita la IP actual del PC Windows en la red de la Pi. La Pi está en `172.16.15.85` y
   la IP histórica es `172.22.0.227` (otra subred): hace falta una ruta entre ambas (misma red, VPN o 5G). Si la IP
   es incorrecta, Desktop no recibe nada y se queda en «CONECTANDO…» hasta el timeout (90 s).
2. **Firewall de Windows**: permitir entrada UDP 14560 (MAVLink) y 5004 (vídeo) a `python.exe`/`SafeFlightDesktop.exe`.
3. **Puerto serie exclusivo**: los dos comandos de MAVProxy abren `/dev/ttyACM0`; solo puede ejecutarse uno. Usar
   únicamente el de `--out=udpout:...`.
4. **Dos estaciones de tierra**: la consola de MAVProxy también puede mandar órdenes; durante la prueba solo una
   persona debe usarla y solo para leer mensajes.
5. **WSL**: si se ejecuta algo en WSL, su IP no es la del PC; el destino de `udpout` debe ser Windows.

## 3. Flujo real según el código

| Paso | A / C (Joan, `.exe`) | B (0.3.0) |
|---|---|---|
| Conexión | Botón CONECTAR → `DroneManager.setup_drone` → `DroneConnection.connect` (udpin 14560). No arma ni despega al conectar. | Igual, con la cadena del **perfil de conexión**; instala `CommandGuard` en el transporte antes de crear controladores. Arranca en **MONITOR**: ningún comando sale. |
| Telemetría | HEARTBEAT (latencia), modo, GPS satélites, velocidad, altitud, posición en mapa. **Batería comentada** (no se muestra). | HEARTBEAT con identidad (SYSID/COMPID/tipo), GPS fix y satélites, edad de la posición, ACK de comandos, modo, armado. |
| Mensajes PreArm | **No se muestran** (no se lee STATUSTEXT). | **No se muestran** (solo un texto «revisar mensajes PreArm»). Verlos en la consola de MAVProxy o en Mission Planner/QGC. |
| Pre-arm | `vehicle.is_armable` de DroneKit (modo ≠ INITIALISING, GPS fix > 1, EKF): es una aproximación, **no** los pre-arm de ArduPilot. Bucle **sin timeout ni cancelación**. | Mismo `is_armable` con **timeout 60 s** y cancelación; nunca desactiva pre-arm. ArduPilot sigue siendo quien acepta o rechaza el armado. |
| Autorización | Ninguna: el botón TAKEOFF hace todo. | Sesión de control explícita: confirmaciones de la lista previa + **SYSID escrito** que coincida; telemetría < 2 s; caduca a los 20 min; se suspende si se pierde el enlace. |
| GUIDED | `vehicle.mode = GUIDED`, reintenta 5 s. | Permiso `MODE`, espera confirmación 6 s. |
| ARM | Dentro de TAKEOFF (no hay botón ARM). `vehicle.armed = True` en bucle **infinito** hasta que el Cube lo acepte. | Permiso `ARM` (requiere GPS 3D), espera confirmación 8 s; si no, «revisar PreArm». |
| TAKEOFF | `simple_takeoff(alt)` (slider); espera al 95 % de la altura **sin timeout**. | Permiso `TAKEOFF` solo entre **1 y 10 m**; timeout 15 s + 4 s/m. |
| Dibujar trayectoria | Interruptor «crear trayectoria» + clic en el mapa (`_map_left_click_add_point`); altura constante (slider) o por punto (diálogo). Guardar/cargar JSON. | Igual. Sin límite de altura ni de distancia por punto en el código. |
| Waypoints → MAVLink | `TrajectoryController`: `SET_POSITION_TARGET_GLOBAL_INT`, `MAV_FRAME_GLOBAL_RELATIVE_ALT_INT`, solo posición; reenvío cada 0,5 s. | Igual, cada envío necesita permiso `POSITION` (GPS 3D, sesión vigente). |
| Llegada a waypoint | Distancia horizontal ≤ 1,5 m y altura ±0,8 m → siguiente. Al terminar **queda en GUIDED** sobre el último punto (no aterriza ni vuelve). | Igual. |
| Velocidad | El slider se guarda en el controlador pero **no se envía** al autopiloto: manda `WPNAV_SPEED` del Cube. | Igual. |
| LAND | Botón LAND → `vehicle.mode = LAND`, sin confirmación ni verificación de DISARM. | Botón LAND → permiso de emergencia (también con sesión suspendida), confirma el modo. No verifica DISARM. |
| RTL | **No hay botón** RTL. | Botón RTL → `return_to_launch()`, confirma el modo. |
| Rechazo de comando | Bucles que reintentan sin fin (GUIDED 5 s, luego `False`; ARM y subida sin límite). | Mensaje con la causa; ACK de comandos registrado. |
| Pérdida de telemetría | > 15 s sin HEARTBEAT → envía **LAND** por el mismo enlace perdido (poco fiable). | Suspende la sesión y **no envía nada**; depende de los failsafes del Cube (`FS_GCS_ENABLE`, batería, RC) y del piloto. |
| Cierre de la app | Detiene hilos; no envía comandos. | Igual. |
| Vídeo | RTP H.264, payload 96, UDP **5004** con SDP generado (coincide con tu `rpicam-vid | ffmpeg ... rtp://<IP_PC>:5004`), o RTSP. Puerto y modo en `%APPDATA%\SafeFlightDesktop\video_settings.json`. | Igual, configurable en el perfil. |

## 4. Qué está acreditado

| Funcionalidad | App | Implementada | Validada en SITL | Validada en hardware | Pendiente |
|---|---|---|---|---|---|
| Conexión MAVLink udpin 14560 | A/C, B | Sí | Sin evidencia en disco | Sin evidencia en disco (uso previo referido por ti) | Prueba en tierra |
| Telemetría (HB, GPS, modo) | A/C, B | Sí | B: solo generador sintético (T-13) | No | Prueba en tierra |
| Batería | B | Sí | No | No | — (A no la muestra) |
| Mensajes PreArm en la app | — | **No** | — | — | Ver en MAVProxy |
| Pre-arm con timeout | B | Sí | No | No | — (A sin timeout) |
| ARM | A/C, B | Sí | No | No | — |
| TAKEOFF | A/C, B | Sí | No (B: NOT_TESTED por seguridad) | No | — |
| Trayectoria dibujada → GUIDED | A/C, B | Sí | No | No | SITL completo |
| Llegada a waypoints | A/C, B | Sí (1,5 m) | No | No | SITL |
| LAND | A/C, B | Sí | No | No | SITL |
| RTL | B | Sí | No | No | SITL |
| Bloqueo de comandos sin sesión | B | Sí | Pruebas unitarias | No | — |
| Pérdida de enlace | A/C (LAND), B (sin comandos) | Sí | B: en pantalla con datos sintéticos (T-13 D-09) | No | Failsafes del Cube |
| Vídeo RTP 5004 / RTSP | A/C, B | Sí | B: VERIFIED en Windows (T-13) | Uso previo referido por ti | Prueba en tierra |

No existe en disco ninguna evidencia (log, captura, tlog) de un vuelo ni de un despegue en SITL hecho con
SafeFlight Desktop. La única referencia es que «se usaba antes».

> **Actualización 26/11 19:08 UTC:** la versión B se ha ejercitado contra ArduCopter SITL (sin interfaz, mismo
> código de vuelo): conexión, rechazos, GUIDED/ARM/TAKEOFF, trayectoria dibujada, LAND, pérdida de enlace y
> rechazo sin GPS, todo PASS (`docs/SAFEFLIGHT_SITL_DEMO.md`). La columna «Validada en SITL» de la tabla anterior
> pasa a **Sí (B, sin interfaz)** para esas filas; A/C siguen sin probar en SITL; nada validado físicamente.

## 5. Respuesta directa

**¿Con los comandos de la Pi y MAVProxy, abriendo SafeFlight Desktop, debería poder dibujar una trayectoria y
ejecutarla sobre el Cube Orange?**

- **Implementado en código: sí**, en A/C y en B (conexión bidireccional por MAVProxy, GUIDED, ARM, TAKEOFF,
  waypoints por `SET_POSITION_TARGET_GLOBAL_INT`, LAND; RTL solo en B).
- **Comprobado en simulación: no.** Ninguna de las versiones tiene una prueba registrada contra ArduPilot SITL.
- **Comprobado físicamente: no** hay evidencia en disco.
- **No acreditado:** armado, despegue, seguimiento de waypoints, aterrizaje, comportamiento ante rechazo o pérdida
  de enlace con un autopiloto real.
- **Bloqueos de comunicación probables:** IP actual del PC y ruta entre subredes, firewall de Windows (14560, 5004),
  un solo MAVProxy sobre `/dev/ttyACM0`.
- **Versión recomendada para las próximas pruebas: B (0.3.0, `SafeFlightDesktop-GitHub`)**: tiene timeouts,
  confirmaciones, autorización explícita por sesión, límite de altura de despegue, RTL y no manda órdenes por un
  enlace perdido. A/C sirven para recuperar el flujo de Joan, pero tienen bucles de armado y subida sin límite y no
  muestran batería. Con cualquiera: **no está validada para vuelo físico**.

**Qué comprobación falta:** (1) la prueba en tierra de la sección 6 con B; (2) la misma trayectoria completa en
ArduCopter SITL con B y el mismo enlace UDP (sin hardware); (3) solo entonces, una prueba controlada con hélices
retiradas que llegue a ARM/DISARM; (4) la decisión del piloto responsable para el primer vuelo.

## 6. Prueba en tierra (hélices retiradas, sin ARM ni TAKEOFF)

Preparación
1. Retirar hélices. Batería de vuelo conectada solo si hace falta para la telemetría; mando RC encendido.
2. En Windows: `ipconfig` → anotar la IP del adaptador que llega a la Pi; permitir UDP 14560 y 5004 en el firewall.
3. En la Pi: `ping -c 3 <IP_PC>`; `ls -l /dev/ttyACM0`; comprobar que no hay otro MAVProxy (`pgrep -a mavproxy`).
4. Arrancar **un** MAVProxy: `~/mavproxy-venv/bin/mavproxy.py --master=/dev/ttyACM0,57600 --out=udpout:<IP_PC>:14560 --target-system=1 --mav20`.
   En su consola: `status`, `mode` (solo lectura). Anotar los mensajes `PreArm:` que aparezcan.

En SafeFlight (B)
5. Seleccionar el perfil con `udpin:0.0.0.0:14560`; CONECTAR. Debe pasar a conectado en < 30 s.
6. Comprobar HEARTBEAT (edad < 2 s), SYSID 1, tipo de vehículo, modo actual, armado = no.
7. GPS: fix 3D y satélites (≥ 8 recomendado); posición en el mapa coherente con la real.
8. Batería: tensión/porcentaje coherente con el voltímetro.
9. Pre-arm: leer en MAVProxy los `PreArm:`; deben estar resueltos antes de cualquier armado futuro. No armar hoy.
10. Canal bidireccional **sin efectos**: pedir desde MAVProxy `param show SYSID_THISMAV` y comprobar que la app
    sigue recibiendo; en B, observar que sin sesión autorizada los botones de vuelo no envían nada (mensaje de
    bloqueo). No autorizar sesión hoy.
11. Pérdida de enlace: parar MAVProxy 20 s → la app debe marcar pérdida y **no** enviar órdenes (B). Volver a
    arrancar MAVProxy → reconexión.
12. Vídeo: en la Pi, `rpicam-vid ... | ffmpeg ... rtp://<IP_PC>:5004`; en la app, modo RTP puerto 5004: imagen, FPS
    y edad de fotograma; cortar y reanudar el emisor.
13. Dibujar una trayectoria de 2–3 puntos cerca, revisar altura por punto en el gráfico, guardarla en JSON.
    **No pulsar TAKEOFF.**
14. Cerrar la app y comprobar que se liberan los puertos; parar MAVProxy y el vídeo.

## 7. Antes de plantear un vuelo físico

1. Misma trayectoria completa con B contra **ArduCopter SITL** (conexión `udpin:0.0.0.0:14560` desde un MAVProxy
   del SITL): sesión, GUIDED, ARM, TAKEOFF 3 m, waypoints, LAND/RTL, DISARM; con rechazo de ARM y con pérdida de
   enlace simulada. Guardar el tlog.
2. Revisar en el Cube: failsafes (`FS_GCS_ENABLE`, `FS_THR_ENABLE`, `BATT_FS_*`), geovalla (`FENCE_*`),
   `WPNAV_SPEED` (la app no fija la velocidad), `RTL_ALT`, `DISARM_DELAY`.
3. Prueba en tierra con hélices retiradas hasta ARM/DISARM (sin TAKEOFF), con el piloto con el mando en mano.
4. Decidir y fijar la versión exacta (commit) que vuela; no usar código sin commit.
5. Zona, permisos y piloto responsable; el piloto puede recuperar el control con el RC en todo momento.
