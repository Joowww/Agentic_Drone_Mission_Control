# Adopción controlada de R1 y diseño mínimo de preparación para R2

Fecha: 20/11/2026. Rama: `dev/simulation-recovery-week1`.
Estado: **R1 adoptado como código; R2 y simulación sin autorizar**.
Evidencia: [paquete de adopción](../../evaluation/rover_r1_adoption_2026_11_20/README.md).
Este registro complementa los informes anteriores, sin reescribir sus manifiestos.

## 1. Adopción aplicada

Se verificaron el repositorio, la rama, HEAD, el estado Git, todos los orígenes,
los archivos nuevos ausentes y los hashes del candidato expresamente autorizado:

- Parche: `4e799c0ac3143eba3871641f65f89dc665d3e1c696a35ed3be89b1fc8740ee9a`.
- Manifiesto: `e9c188a8abd7ae3173bdd576d179bb1a256c2d47b78fa26387ca845e1e2eb0c5`.

Los archivos previos coincidían con el manifiesto; la única diferencia conocida
respecto a su inventario inicial era el índice documental, cuyo hash final también
coincidía. Se comprobaron los sellos de las cuatro entregas anteriores. El parche
completo se aplicó una sola vez, sin aplicar el parche R1 antiguo ni su delta.
Las modificaciones previas de QGC y de integración offline se conservaron.

No se realizaron commits, pushes, merges ni cambios de identidad Git. La adopción
no ha aplicado sucesores históricos ni consumido declaraciones de sesión.

## 2. Archivos y destinos verificados

Los **13 destinos** coinciden exactamente con sus SHA-256 autorizados:

- START, STOP y lector de procesos de `simulation/ros2_gazebo/scripts/`.
- `tools/simulation_lifecycle.py` y `tools/rover_xrce_trace/historical_disposition.py`.
- Los dos originales de compatibilidad en `reader_compat/process_readers_v1/`.
- Cuatro módulos nuevos de pruebas de procesos, transporte, START y transición.
- Las dos variantes revisadas de tests históricos de versión y sucesores.

La lista exacta con cada hash está en
[`adoption.json`](../../evaluation/rover_r1_adoption_2026_11_20/adoption.json).
Las fuentes fijadas principales quedan en:

| Archivo | SHA-256 adoptado |
| --- | --- |
| `sim_processes.py` | `1eefbb427ddd7afd0345f4130c60d1837e29498836681120de7925beb19e9a92` |
| `start_sim_backend.sh` | `660e27bfcaa0d6f44874f59ba115b86db580814f5513d3a934356130057257e4` |
| `stop_sim_backend.sh` | `d1ca4bef781d6539ffd23c461fa52dc8c45072ededc59d1d226fc84c848a6d92` |

Los originales anteriores a la aplicación se conservan en el paquete nuevo.
Los manifiestos del 07/11, las auditorías y los dos paquetes R1 del 19/11 mantienen
sus bytes. Sus estados de «candidato no adoptado» describen aquella captura; el
estado actual se registra aquí y en la nueva evidencia de adopción.

## 3. Pruebas sobre el árbol activo

**645/645 pruebas superadas**, sin fallos, errores ni omisiones, ejecutadas desde
el repositorio activo con `PYTHONPATH` apuntando a ese mismo repositorio. Incluyen
los 22 casos específicos de la revisión adicional, START/STOP, lifecycle, propiedad,
locks, sesiones pasivas, cierres inciertos, recuperación, sucesores, puentes y agentes.
No se modificaron las aserciones autorizadas para conseguir este resultado.

La lista reproducible, JUnit y log están en el paquete nuevo. No se ha repetido la
suite general completa. Las pruebas usan Docker y procesos simulados o workers de
test; no ejecutan el backend real ni acreditan movimiento o parada en SITL.

## 4. Políticas y efectos

La lectura AST de las fuentes activas confirma:

```text
PASSIVE_SCOPE_POLICY_ENABLED=False
OPERATIONAL_ROVER_ENABLED=False
SITL_TRIAL_POLICY_ENABLED=False
```

No hubo START/STOP real, Gazebo, SITL, comandos de vehículo, preparación del
contenedor, modificación de parámetros ni aplicación de sucesores. Las consultas
reales de Docker se limitaron a `info`, `inspect`, `image inspect` y lectura de
archivos del contenedor detenido mediante `docker cp <id>:<ruta> -`.

## 5. STOP y catálogo de perfiles

**Riesgo STOP confirmado.** El código R1 adoptado genera una sonda desde el lector
host y después vuelve a leer ese archivo para copiarlo al contenedor. Una edición
intermedia puede cambiar los bytes ejecutados. Las comprobaciones de PID, generación
y propietario existentes no sustituyen esa garantía de procedencia del código.

Se prepara una corrección separada, **sin adoptarla**:

- Capturar los fuentes mediante la infraestructura ya adoptada y generar la sonda
  desde el lector y catálogo capturados.
- Verificar fuentes e identidad completa antes/después de la sonda y antes del cierre.
- Ejecutar `shutdown` directamente desde el mismo código capturado, sin `docker cp`
  ni recarga del lector mutable. Pasar la generación de PID 1 adquirida en la sonda.
- Conservar la selección de la misma sesión, relectura antes de señalizar, bloqueo
  de propietarios ajenos y estado ante lecturas o cierres inciertos.
- Comprobar también cambios del propio script STOP antes de entregar el cierre.

La propuesta modifica **solo STOP y un módulo nuevo de tests**. No cambia ningún
lector fijado, el catálogo, lifecycle o el consumidor histórico; conserva los hashes
R1 y su prueba V1. STOP no pertenece a `present_recovery.reader_hashes()`. Por tanto,
esta propuesta concreta no necesita inventar otra transición de lectores. Cualquier
ampliación que sí los modifique requerirá una revisión nueva de hashes y compatibilidad.

La propuesta supera **182/182 pruebas**, incluidas 25 nuevas y las originales de
propiedad y fronteras STOP. Los casos negativos cubren reinicios, UNKNOWN, errores,
edición de cada fuente y del script, y ausencia de señales, copias y limpieza general.
Estos resultados corresponden a la copia aislada, no a otro cambio adoptado.

Parche propuesto: [`stop-proposal/candidate.patch`](../../evaluation/rover_r1_adoption_2026_11_20/stop-proposal/candidate.patch),
SHA-256 `3f0c91a8f0a506c11e6c0306a1e69233cec34b8e4e7bae41242e172ae31804a3`.

**Catálogo START verificado.** La ruta pública de backend ejecuta el generador en
un proceso nuevo, desde el directorio capturado y con `PYTHONPATH` limitado a él.
Su `get_profile` procede de ese catálogo. Una prueba invoca esa CLI y compara los
dos destinos del runner y sus bytes con el catálogo/launch capturados, incluso con
un enlace host distinto. No se cambia el lector fijado para esta comprobación.

## 6. Riesgos temporales abiertos

Se mantienen el doble cero del watchdog y la cancelación nativa ausente observados
en R1, además de la intermitencia anterior de `test_rover_pipe_budget.py`.
Sus módulos y presupuestos no se modifican. Los 645 éxitos no cierran esos hallazgos.
La evidencia y los límites causales siguen en el paquete R1 anterior; el dictamen
de R2 debe considerar expresamente su aplicabilidad al camino pasivo.

## 7. Configuración efectiva y viabilidad de preparación

Se inspeccionaron la configuración del contenedor y su imagen por ID, sin ejecutar
scripts del contenedor. El contenedor sigue `exited`, PID 0, salida 255, con inicio
del 13/11 y finalización del 15/11.

| Elemento efectivo | Observación |
| --- | --- |
| Contenedor | `0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f` |
| Imagen | `sha256:5d5de3c69e2af0a4d565e74e4637b26880f574c7db5d8f3f8b90f479983e3d66` |
| Entrypoint / Cmd | `/ros_entrypoint.sh` / `bash` |
| Reinicio / Healthcheck | `no` / ausente |
| Usuario / directorio | root / `/` |
| Terminal y entrada | TTY, OpenStdin y StdinOnce activados en la configuración existente |
| Montajes RW | workspace ArduPilot, repositorio TFG y socket X11 |
| Montaje RO | `/usr/lib/wsl` |

El entrypoint carga `/opt/ros/humble/setup.bash` y hace `exec "$@"`. El Bash
interactivo carga su rc; los archivos leídos no incluyen lanzamiento del workspace
ArduPilot ni de vehículos. Se leyeron el generador ament, sus índices de 230 paquetes
y las dependencias de hooks sin ejecutar el generador ni evaluar su salida.

El análisis estático selecciona 866 ficheros DSV con operaciones de entorno y tres
hooks shell: comprobación de distribución y registro de completado para ros2/rosidl.
El generador de completado leído imprime definiciones de funciones; no ejecuta esos
vehículos o CLIs como parte del registro. Se verificaron 98 ausencias de alternativas
de setup y no quedaron errores de transporte desconocidos. La selección y los
hashes están en `startup-selected-hooks.json`, `startup-hooks.json` y sus archivos.
La búsqueda de lanzamientos directos no encontró Gazebo, SITL ni vehículos.

**Viabilidad: compatible estáticamente con una preparación ociosa, todavía no
validada en ejecución ni autorizada.** No se puede convertir esa inspección en una
afirmación de inventario real vacío tras arrancar. El contrato futuro debe volver
a verificar configuración, hashes y procesos contemporáneos; también debe controlar
el acceso a stdin y los montajes mutables. No debe adjuntar una terminal ni escribir
comandos en el Bash existente.

## 8. Primera acción y entrada administrativa mínima

La primera decisión concreta es **revisar y autorizar, si procede, el parche STOP
separado identificado arriba**. R1 no queda pendiente de otra aplicación: ya está
adoptado. La corrección nueva no se incluye retroactivamente en su autorización.

Después, preparar la implementación y revisión de una operación pública
`PREPARE_RECOVERY_ENVIRONMENT_V1` en la capa de lifecycle. En esta entrega se diseña,
pero no se implementa ni ejecuta. Su contrato mínimo debe exigir:

1. Alcance canónico con operador, owner histórico, identidad completa del contenedor,
   imagen, configuración, hashes de arranque y grafo de hooks, montajes, digests de
   reservas/auditoría, plazo monotónico y una única activación permitida. La revisión
   humana y la declaración exacta deben pertenecer a ese alcance nuevo.
2. Lecturas completas y estado STOPPED conocido. Orden de locks del lifecycle:
   exclusión de ejecución y registro, sin bloquear ni reemplazar otro propietario.
   Cualquier relación administrativa con la disposición histórica pendiente requiere
   una regla expresa revisada; no se borran reservas, guards o registros para entrar.
   Los procesos host o estados incompatibles/UNKNOWN deben impedir la admisión.
3. Una sola activación del mismo contenedor, tras validar el alcance. Sin cambiar
   imagen/configuración, usar otro perfil, lanzar vehículos, publicar ROS, adjuntar
   stdin ni conceder una sesión. Sin autoreintentos ante un resultado incierto.
4. Inventario posterior mediante el lector protegido: ID, engine, `StartedAt`, boot,
   generación de PID 1, namespace y árbol de procesos. Atribuir PID 1 y los procesos
   auxiliares autorizados de inicialización. Rechazar procesos de Gazebo, SITL,
   agentes, launches o propietarios ajenos. Si el resultado es incierto, mantener
   la restricción y registrar `PREPARATION_UNCONFIRMED`; sin limpieza general.
5. Registrar preparación y observación como infraestructura, nunca como misión
   ejecutada, cierre de la disposición histórica o sesión pasiva.

No hay actualmente una declaración que pueda consumirse para esa entrada todavía
no implementada. La aprobación de código R1 no autoriza un `docker start` directo.
La recuperación histórica seguirá exigiendo después su revisión actual y declaración
`AUTHORIZE_DIAGNOSTIC_DISPOSITION <owner> <scope_sha256>`. La apertura pasiva requerirá
otra promoción y `AUTHORIZE_PASSIVE_ROVER_SESSION <operator_id> <scope_sha256>`.
Ninguna de esas tres autorizaciones se ha solicitado como si ya existiera un scope
real completo, aplicado o consumido en esta entrega.

```mermaid
flowchart TD
  A[R1 adoptado, 13 hashes y 645 tests] --> B[Revisar propuesta STOP, sin cambios de lectores]
  B --> C[Implementar y revisar entrada administrativa pública]
  C --> D[Autorizar preparación por su scope exacto]
  D -. no ejecutado .-> E[Contenedor ocioso e inventario atribuido]
  E -. declaración distinta .-> F[Recuperación histórica]
  F -. promoción y scope distintos .-> G[R2 pasivo, sin movimiento]
```
