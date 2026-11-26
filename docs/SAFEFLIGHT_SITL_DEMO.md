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

## Hallazgo que hay que comprobar antes del dron físico

Con MAVProxy en medio, MAVProxy envía sus propios HEARTBEAT al autopiloto. Si se corta solo el tramo
MAVProxy → Windows (p. ej. cae la red del PC), el Cube sigue recibiendo heartbeats de MAVProxy y su failsafe de
estación de tierra **no salta**. La prueba L de arriba congela MAVProxy entero (corte en ambos sentidos). Para el
caso real hay que decidir y probar: MAVProxy sin heartbeat propio (`set heartbeat 0` en su consola) o confiar en
el failsafe de RC del piloto.

## Estado

Preparado y comprobado sin conexión: el harness carga el código real de SafeFlight 0.3.0 (`bdaec12`) con sus
parches, arranca en MONITOR y rechaza sesiones sin vehículo, sin escribir nada en ese repositorio. **No ejecutado
contra SITL** todavía: Docker Desktop no estaba en marcha.
