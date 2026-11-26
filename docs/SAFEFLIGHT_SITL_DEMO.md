# Demostración: SafeFlight Desktop 0.3.0 controlando ArduCopter SITL (solo simulación)

Objetivo: comprobar con un autopiloto ArduPilot real (SITL) el flujo de SafeFlight Desktop GitHub 0.3.0 que se
usará después con el Cube Orange: conexión por MAVProxy, sesión de control, GUIDED, ARM, TAKEOFF, trayectoria
dibujada, LAND, pérdida de enlace y rechazos. Ningún paso toca hardware físico.

## Arquitectura (igual que con la Raspberry Pi)

```
ArduCopter SITL ──tcp 5760── MAVProxy ──udpout host.docker.internal:14560──► SafeFlight Desktop (GUI, Windows)
 (contenedor desechable                └─udpout host.docker.internal:14561──► harness (mismo código de SafeFlight)
  tfg-safeflight-sitl)
```
- Imagen: la del contenedor `tfg-ardupilot-gazebo`, sin usar ese contenedor ni el ciclo de vida protegido.
- Física interna de SITL (`--model +`), sin Gazebo; home = origen de `runway.sdf`.
- Parámetros de la demo: `FS_GCS_ENABLE=1` (RTL si se pierde la estación de tierra), `WPNAV_SPEED=300`.

## Requisitos (una vez)

- ACCIÓN NECESARIA DE JOEL: abrir **Docker Desktop** (tras el reinicio de hoy no está en marcha).
- Firewall de Windows: permitir entrada UDP 14560 y 14561 a
  `C:\Users\joelm\SafeFlightDesktop-GitHub\.venv\Scripts\python.exe` (Windows lo pedirá la primera vez).

## A. Prueba automática (sin interfaz, el mismo código)

```bash
cd /home/joelm/TFG/Agentic_Drone_Mission_Control && bash tools/safeflight_sitl/run_demo.sh full
```
Pasos que comprueba (`tools/safeflight_sitl/harness.py`, evidencia en `evaluation/safeflight_sitl_<fecha>_full/`):

| Paso | Qué se espera |
|---|---|
| C1–C3 | Conexión udpin, filtro de comandos instalado, el autopiloto es SITL (`SIM_SPEEDUP` existe), heartbeat, SYSID, GPS 3D |
| R1–R3 | Sin sesión: la app rechaza el despegue y un ARM directo de DroneKit se descarta en el transporte |
| R4–R5 | Sesión denegada con SYSID incorrecto o con una confirmación sin marcar |
| R6–R7 | Sesión autorizada; despegue a 15 m denegado (rango 1–10 m) |
| F1–F3 | GUIDED → ARM → TAKEOFF 5 m confirmados; trayectoria de 3 puntos (15 m N, 15 m NE, 15 m E) seguida con llegada a cada punto; LAND y desarmado por el autopiloto |
| L1–L6 | Segundo despegue; el orquestador congela MAVProxy 25 s; la sesión pasa a SUSPENDED, la app no envía nada, el failsafe del autopiloto actúa (RTL); vuelve la telemetría; los comandos normales siguen bloqueados; LAND pedido por el piloto y desarmado |

Rechazo sin GPS (SITL arrancado con `SIM_GPS_DISABLE=1`):
```bash
cd /home/joelm/TFG/Agentic_Drone_Mission_Control && bash tools/safeflight_sitl/run_demo.sh nogps
```
Espera: GUIDED/ARM rechazados y el vehículo sigue desarmado.

## B. Demostración con la interfaz (trayectoria dibujada a mano)

1. Arrancar SITL: `bash tools/safeflight_sitl/start_copter_sitl.sh`.
2. Abrir SafeFlight 0.3.0:
   ```powershell
   cd C:\Users\joelm\SafeFlightDesktop-GitHub
   .\.venv\Scripts\python.exe App_flet.py
   ```
3. Perfil «SITL / SIMULACIÓN» con `udpin:0.0.0.0:14560` → CONECTAR. Ver heartbeat, SYSID 1, modo, GPS, batería.
4. Comprobar que sin sesión los botones de vuelo no envían nada.
5. Autorizar la sesión: marcar la lista previa y escribir el SYSID `1`.
6. Activar «crear trayectoria», hacer 3–4 clics en el mapa cerca del dron (altura constante 5 m), revisar el
   gráfico de altura y guardar la trayectoria (JSON).
7. TAKEOFF (5 m): observar GUIDED → armado → subida; al llegar empieza la trayectoria.
8. Ver la llegada a cada punto en el mapa; al final el dron queda en GUIDED sobre el último punto.
9. RTL o LAND desde la app; comprobar que aterriza y se desarma.
10. Pérdida de enlace: con el dron en el aire,
    `docker exec tfg-safeflight-sitl pkill -STOP -f mavproxy.py`, esperar 25 s,
    `docker exec tfg-safeflight-sitl pkill -CONT -f mavproxy.py`. La app debe marcar la pérdida y suspender la
    sesión sin enviar nada; el autopiloto hace RTL por su failsafe.
11. Parar: `docker stop tfg-safeflight-sitl`.

## Autorización SITL desde la interfaz (rama `feature/desktop-sitl-authorization`, `270841e`)

El checklist normal exige comprobaciones físicas (mando RC, hélices) que no existen en SITL. La rama
`feature/desktop-sitl-authorization` del repositorio SafeFlight (worktree `C:\Users\joelm\SafeFlightDesktop-sitl-auth`)
añade una sesión SITL que solo se ofrece cuando el propio enlace prueba que es un simulador:

- `AUTOPILOT_VERSION` con board/vendor/product/uid = 0 (un Cube Orange da su id de placa, CubePilot y su serie);
- parámetro `SIM_SPEEDUP` (solo existe en firmware SITL);
- **todos** los emisores UDP del puerto son locales (DroneKit en `udpin` envía los comandos a todos los emisores
  que ha visto y no los olvida: si la Raspberry también enviara al puerto, recibiría los comandos);
- un solo autopiloto en el enlace;
- y el autopiloto simulado desarmado, con su pre-arm correcto (SYS_STATUS) y `FS_GCS_ENABLE` activo.

Solo cambian los dos ítems físicos por ítems explícitos de simulación; la sesión queda marcada «SIMULACIÓN SITL»
y se revoca en cuanto la procedencia deja de cumplirse (p. ej. aparece un emisor no local). El checklist y los
bloqueos de hardware no cambian. Comprobado en vivo contra este SITL: `SITL_VERIFIED`, sin enviar ningún comando.
Pruebas: 28 nuevas (rechazos con identidad de Cube, origen de red, emisores mixtos, dos autopilotos, sin
SIM_SPEEDUP, armado, pre-arm, failsafe, SYSID, revocación) + las 298 existentes = 326 en verde.

Abrir esa versión (con SITL arrancado):
```powershell
cd C:\Users\joelm\SafeFlightDesktop-sitl-auth
C:\Users\joelm\SafeFlightDesktop-GitHub\.venv\Scripts\python.exe App_flet.py
```

Hallazgo del repositorio SafeFlight: `.gitignore` excluye `*.log`, así que `tests/desktop/fixtures/sitl/**/evidence/executor.log`
no está versionado y 19 pruebas fallan en cualquier clon limpio de `bdaec12`.

## Hallazgo que hay que comprobar antes del dron físico

Con MAVProxy en medio, MAVProxy envía sus propios HEARTBEAT al autopiloto. Si se corta solo el tramo
MAVProxy → Windows (p. ej. cae la red del PC), el Cube sigue recibiendo heartbeats de MAVProxy y su failsafe de
estación de tierra **no salta**. La prueba L de arriba congela MAVProxy entero (corte en ambos sentidos). Para el
caso real hay que decidir y probar: MAVProxy sin heartbeat propio (`set heartbeat 0` en su consola) o confiar en
el failsafe de RC del piloto.

## Resultado (26/11/2026, 19:04–19:08 UTC) — SOLO SIMULACIÓN

SafeFlight Desktop GitHub `bdaec12` (código de vuelo real, sin interfaz) contra ArduCopter SITL 4.8.0-dev por
MAVProxy y UDP 14561:

| Prueba | Resultado |
|---|---|
| C1–C3 conexión, SITL verificado, telemetría (GPS fix 6, 10 satélites) | PASS |
| R1–R7 rechazos (sin sesión; ARM directo descartado en el transporte; SYSID incorrecto; confirmación ausente; despegue 15 m) | PASS (7/7) |
| F1 GUIDED → ARM → TAKEOFF 5 m | PASS (4,88 m) |
| F2 trayectoria dibujada de 3 puntos | PASS: llegadas a 52,2 s, 56,7 s y 61,4 s; 31 órdenes de posición autorizadas |
| F3 LAND y desarmado por el autopiloto | PASS |
| L1–L6 pérdida de enlace (MAVProxy congelado 25 s) | PASS: sesión SUSPENDED, 0 órdenes de la app durante el corte, el autopiloto pasó solo a RTL (failsafe GCS), órdenes normales bloqueadas, LAND del piloto y desarmado |
| N1–N3 sin GPS (`SIM_GPS1_ENABLE=0`) | PASS: espera de 60 s, rechazo «no está listo para armar», sigue desarmado |

Evidencia: `evaluation/safeflight_sitl_20261126T190416Z_full/` y `evaluation/safeflight_sitl_20261126T190749Z_nogps/`
(`results.json` con la auditoría del guard, `harness.log`, `sitl.log`, `mavproxy.log`). El intento
`…190622Z_nogps_INVALID_param` usó un parámetro inexistente y queda marcado como inválido.

Limitaciones: la interfaz gráfica no se ha ejercitado (la parte B del procedimiento es manual); la física es la
interna de SITL, no Gazebo; nada de esto valida el Cube Orange ni el vuelo físico.
