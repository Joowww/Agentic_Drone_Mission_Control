# SafeFlight Desktop (Windows) y Android — checklist para las pruebas del 26/11/2026

> Ampliado el 26/11 por `docs/SAFEFLIGHT_DESKTOP_FLIGHT_AUDIT_2026-11-26.md` (enlace Pi → MAVProxy → Desktop, flujo real y prueba en tierra detallada). Corrección: el ejecutable `dist_v0_2_rc` contiene exactamente la copia sin commit de `SafeFlightDesktop`.

Revisión **de solo lectura** del código (26/11, 07:xx). No se ha ejecutado ninguna aplicación ni se ha modificado
ningún repositorio de SafeFlight. «Compila / arranca» **no** significa «validada para controlar hardware real».

## Qué hay en cada copia

| Copia | Rama / versión | Estado del árbol | Qué hace realmente |
|---|---|---|---|
| `C:\Users\joelm\SafeFlightDesktop` | `main`, v0.0.18 (07/04) | **Cambios sin commit** en `App_flet.py` (≈ +400 líneas) y `models/HeartbeatMonitor.py` (17–18/11) + copias `.bak` | App «de Joan»: conexión MAVLink (DroneKit/pymavlink), GUIDED → ARM (espera `is_armable`, mensajes PreArm) → TAKEOFF, LAND/RTL, trayectoria por puntos en GUIDED, modo teclado. **Sin** importación de `.plan`. |
| `C:\Users\joelm\SafeFlightDesktop-GitHub` | `feature/mission-plan-import`, 0.3.0 (`bdaec12`, 24/11) | Limpio | Lo anterior + `CommandGuard` (cada comando necesita permiso), perfiles de conexión (SIYI local, 5G/VPN, SITL), mapa, vídeo, **importación de `.plan` solo lectura** (sin subida a la controladora), verificación de resultados SITL con recibo HMAC. La trayectoria que se vuela es la que se dibuja en el mapa, **no** el `.plan`. |
| `C:\Users\joelm\SafeFlightDesktop-android-java` | `feature/android-java-migration` (`97560c7`), APK `SafeFlight-Android-0.3.0-debug.apk` (24/11 11:31) | Limpio | Telemetría MAVLink (UDP), estado del enlace, mensajes de estado, lista de misiones de demostración. Botones ARM/TAKEOFF/LAND… **bloqueados por diseño** (`PHYSICAL_COMMANDS_ENABLED = false`). No importa `.plan` ni ejecuta misiones. |

Si mañana se vuela «con la app de Joan», se ejecuta la copia **sin commit** de `SafeFlightDesktop`. Decide antes
cuál de las dos copias de escritorio usarás y no la cambies durante la prueba.

## Checklist (marcar en tierra, hélices fuera)

### 1. Arranque
- [ ] La app arranca en Windows desde la copia elegida (anota cuál y su versión).
- [ ] Android: el APK 0.3.0-debug se instala y abre (el móvil puede pedir permitir orígenes desconocidos).

### 2. Conexión y telemetría
- [ ] Perfil correcto (SIYI local / 5G-VPN / SITL) y dirección/puerto anotados.
- [ ] Llega HEARTBEAT; actitud, GPS (fix, satélites), batería y modo se actualizan.
- [ ] Android muestra el mismo vehículo y telemetría coherente con Desktop.
- [ ] Pérdida de enlace: desconectar unos segundos → la app lo marca (HeartbeatMonitor) y se recupera.

### 3. Estado del vehículo
- [ ] Tipo de vehículo y firmware correctos (ArduCopter), modo actual visible.
- [ ] Batería con margen; GPS con fix 3D estable antes de cualquier armado.

### 4. Pre-arm y seguridad (Desktop)
- [ ] Los mensajes PreArm de la controladora se ven en la app; si hay, **no se arma**.
- [ ] Con hélices fuera: GUIDED → ARM se confirma y DISARM funciona.
- [ ] Mando RC del piloto conectado y con prioridad (cambio a STABILIZE/LOITER desde el mando probado).
- [ ] Failsafes de la controladora revisados (batería, pérdida de RC, pérdida de GCS, geovalla) en Mission Planner/QGC.
- [ ] Android: los botones de vuelo aparecen bloqueados y explican el motivo.

### 5. Importación y validación de `.plan` (solo `SafeFlightDesktop-GitHub`)
- [ ] Importar `drone_1.plan` / `rover.plan` del supervisor: se muestra en el mapa con estado «Pendiente de validación en simulación».
- [ ] Un `.plan` con resultado SITL y recibo HMAC válido pasa a «Validada en simulación»; uno alterado se rechaza.
- [ ] Confirmar que **no** hay botón de subir la misión a la controladora (es intencionado).

### 6. Funciones realmente presentes por rama
- Trayectoria por puntos en GUIDED: Desktop (ambas copias). Es la vía de vuelo prevista mañana.
- `.plan`: solo visualización y estado en `SafeFlightDesktop-GitHub`; ni Desktop ni Android vuelan un `.plan`.
- Android: monitorización; ningún comando de vuelo.

### 7. Pruebas exclusivamente en tierra
- [ ] Todo lo anterior con hélices desmontadas.
- [ ] Trayectoria por puntos: cargarla en la app y comprobar en pantalla los puntos, la altitud y la velocidad
      antes de armar; si es posible, ejecutarla primero contra SITL con el perfil «SITL / SIMULACIÓN».

### 8. Pendiente antes de autorizar un vuelo físico
- La matriz de validación del propio repositorio (`docs/evaluation/validation-matrix.md`) marca despegue y
  aterrizaje como **no validados en vuelo físico**.
- Lista de verificación de campo firmada por el responsable (zona, permisos, observador, condiciones, piloto con RC).
- Prueba completa en SITL de la misma trayectoria con la misma copia de la app.
- Decisión explícita sobre la copia sin commit de `SafeFlightDesktop` (commit o descarte) para saber qué código vuela.
- Nada del supervisor multiagente ni de Hermes controla el dron físico: solo planifica y valida.
