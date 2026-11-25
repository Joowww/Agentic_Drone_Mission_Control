# R1: revisión candidata de propiedad y cierre del rover SITL

Fecha: 19/11/2026. Estado: `PREPARED_FOR_TECHNICAL_REVIEW_NOT_ADOPTED`.
Rama: `dev/simulation-recovery-week1`; base: `0c0c54a309542016ba286315cc4556ca12ce4223`.
Las correcciones están exclusivamente en una copia aislada y en las fuentes del paquete
de revisión. Los scripts y tests activos permanecen intactos. Este documento amplía,
sin sustituir sus registros, la [decisión anterior](rover-sitl-decision-2026-11-19.md)
y la [revisión del paquete](../rover-package-review-2026-11-09.md).

Paquete: [`evaluation/rover_r1_2026_11_19/`](../../evaluation/rover_r1_2026_11_19/README.md).
El [manifiesto](../../evaluation/rover_r1_2026_11_19/manifest.json) tiene SHA-256
`21e26348797e4c095f6763718885493761c35e51ed1ca1ce8e1410076f3f86f1`.
El [parche candidato](../../evaluation/rover_r1_2026_11_19/candidate.patch) tiene SHA-256
`de592304d85d2f74cb33e87f63614133a32e58b151d0530ce06022f057934530`.
Esos hashes identifican una propuesta revisable; no constituyen autorización.

## 1. Defectos existentes de START/STOP

| Hallazgo sobre los bytes activos | Consecuencia y alcance |
| --- | --- |
| `rover_only` alcanzaría la limpieza general del proyecto antes del launch | No ofrece la garantía pasiva de no detener una sesión preexistente. Actualmente la política desactivada impide alcanzar ese camino |
| START no propaga ni persiste propietario y arranque pasivos | El STOP no puede atribuir los procesos a su sesión; el rechazo preventivo vigente es correcto |
| `shutdown` con descriptor diagnóstico sin arranque selecciona con `select_owned` | Falta defensa en el lector. Shell y lifecycle actuales ya rechazan ese caso antes del lector |
| El catálogo de launches del lector omite `tfg_rover_only.launch.py` | El reconocimiento de un árbol pasivo no cubre ese launch |
| El lector puede borrar el estado si desaparecen los procesos aunque haya errores de señalización | Se pierde evidencia de un cierre incierto; la incertidumbre debe conservarse |
| Dos lectores están fijados por la recuperación histórica | Cambiarlos sin transición exacta bloquea los sucesores; el manifiesto antiguo no autoriza los bytes nuevos |

**No existe doble STOP en el START activo actual de otros perfiles:** hay una sola
llamada. El doble STOP pertenece a la propuesta histórica sin aplicar. La candidata
mantiene una llamada para esos perfiles y ninguna limpieza previa para `rover_only`.
La protección contra PID reciclados ya existía mediante `(pid, start_ticks)`;
se conserva y se añade la comprobación de owner, boot, perfil, argv y padre.

## 2. Correcciones en la copia candidata

La copia de trabajo reside en `/tmp/rover-r1-20261119/candidate`. Los bytes duraderos
están en `evaluation/rover_r1_2026_11_19/candidate/`, con sus originales y parche.

- **Lifecycle:** entrega el `environment_execution` exacto del lease, además de
  sesión y boot; verifica su igualdad y elimina contextos heredados. El STOP pasivo
  no se presenta como cierre diagnóstico con descriptor ausente.
- **START pasivo:** exige contenedor ya activo, ID completo y `StartedAt` exactos;
  nunca lo arranca. Una sonda de solo lectura, enviada en memoria, verifica el
  inventario antes de copiar archivos o lanzar procesos. No limpia procesos previos.
- **Generación:** liga el preflight al `start_ticks` de PID 1 del namespace y lo
  comprueba otra vez antes del lanzamiento o cierre. El boot del kernel por sí solo
  no distingue reinicios del contenedor.
- **Propiedad:** el launch hereda proyecto, sesión, boot y perfil. Se comprueba su
  identidad antes de guardar el estado. El encabezado persistido incluye la ejecución
  del contenedor y su generación. Descendientes sin marcas o contradictorios bloquean.
- **STOP pasivo:** exige el estado de esa misma sesión y una observación completa;
  no recurre a selección general si falta contexto. Otra sesión del proyecto o
  auxiliares sin atribuir bloquean antes de señales. Se vuelve a leer cada identidad
  antes de señalizar. Un cambio posterior conserva el estado y devuelve incertidumbre.
- **Cierre incierto:** un error impide borrar el estado aunque la observación final
  no encuentre supervivientes. El lifecycle conserva reservas y restricciones.

La sonda requiere ver PID 1 y al observador, y propaga errores de lectura. La
completitud es una lectura de `/proc` con sus comprobaciones, no una instantánea
atómica del kernel. Las pruebas usan procesos y Docker simulados; falta validación
operativa de la cadena dentro del contenedor real.

## 3. Pruebas superadas y fallos registrados

El resumen computable está en [`tests.json`](../../evaluation/rover_r1_2026_11_19/tests.json),
con XML, logs y órdenes de reproducción en el mismo paquete.

| Grupo final | Resultado |
| --- | --- |
| START/STOP, procesos, lifecycle, frontera shell y alcance pasivo | 149 superadas |
| Locks, exclusión, cierre incierto, concurrencia, fases, puentes y tres agentes | 230 superadas |
| Integración vertical pasiva, QGC, entradas multiagente, readiness y presupuesto temporal | 178 superadas |
| Transporte exacto de identidad entre lease y backend | 5 superadas |
| Recuperación histórica, sucesores y transición exacta de lectores | 239 superadas |
| Ocho módulos restantes del paquete protegido | 218 superadas |
| Batería de traspaso multiagente | 18/18; cero comandos |
| Inventarios de distribución `app_image` y `planner_image` | `OK` en ambos |

1019 pruebas finales distintas del candidato superadas, sin fallos, errores ni omisiones en esas ejecuciones.
La repetición positiva no cierra los dos fallos temporales observados en una ejecución anterior del grupo adicional.
La suite histórica de las fuentes activas originales también pasa: **227/227**.
La prueba temporal conserva sus comprobaciones; una ejecución positiva en R1 no
resuelve la intermitencia registrada en [el análisis previo](rover-timing-race-2026-11-19.md).
No se ha repetido la suite general completa del repositorio.

Se conservan asimismo los resultados negativos:

- **Antes de corregir:** 16 fallos y 9 éxitos en las 25 pruebas iniciales nuevas,
  ejecutadas contra los lectores originales desde un módulo externo al candidato.
- **Desarrollo:** una primera valla intentaba leer el entorno de PID 1 y produjo
  10 fallos de permiso; se corrigió para leer únicamente `/proc/1/stat`. Después,
  las 149 pruebas del grupo pasan.
- **Aislamiento histórico:** faltaban fixtures locales ignoradas por Git; se copiaron
  completas, sin alterar sus bytes. Un test que exige rechazar rutas fuera de `/tmp`
  se ejecutó inicialmente con cwd dentro de `/tmp`, donde su ruta relativa sí era
  admisible. Se mantuvo su aserción y se ejecutó desde `/home/joelm` con imports del
  candidato. Una última fixture ausente causó 1 fallo y 238 éxitos; su restitución
  y la repetición integral dan **239/239**, sin modificar el código ni los tests de esa ejecución.
- **Comprobación adicional del paquete:** 6 fallos y 212 éxitos al faltar la
  preparación XRCE histórica y ejecutar tests de esquemas/Git fuera del repositorio.
  Se restituyó la preparación completa y se repitieron los ocho módulos desde el
  candidato, sin cambios de código o comprobaciones. El resultado final se registra
  por separado y conserva también ese log negativo.
- **Dos fallos temporales adicionales:** tras resolver las rutas, el grupo restante
  dio 216 éxitos y dos fallos: doble cero en el watchdog y cancelación ausente en una
  parametrización del servicio nativo. Las fuentes son idénticas en activo y candidato.
  El contraste dirigido sobre el árbol activo pasa 21/21; esto no resuelve los fallos.
  Se conservan el log y la traza del worker en
  [el análisis de seguimiento](../../evaluation/rover_r1_2026_11_19/timing-followup/README.md).
  Las causas y soluciones propuestas distinguen hechos de hipótesis. No se cambian
  esos módulos ni se relajan sus tests dentro del parche R1.
- **Contrato versionado:** dos tests antiguos exigían que solo existiera el protocolo
  previo de lectores. Sus variantes candidatas verifican ahora el nuevo campo exacto,
  los pares completos, los hashes reales y la exclusión de pines genéricos. Las
  fuentes activas de ambos tests no cambian. Se añadieron rechazos de prueba ausente,
  alterada, campos extra, pareja parcial, bytes cambiados y lectores ajenos.

Los fallos de preparación y las variantes de test se incluyen en el parche y los
logs. No se omiten tests, cambian presupuestos ni aceptan hashes arbitrarios.

## 4. Diferencias respecto al paquete protegido

El manifiesto histórico del 07/11 conserva sus bytes y SHA-256. La comparación
literal sigue dando **20/27** para las fuentes activas; la candidata da **18/27**,
por las dos revisiones adicionales de lectores. La diferencia de nombre de una
prueba se registra mediante su índice histórico y su ruta actual.

La revisión nueva contiene **12 archivos cambiados o nuevos**: cinco fuentes
(START, STOP, lector, lifecycle y consumidor histórico), dos archivos de compatibilidad
con los lectores originales, tres módulos de tests nuevos y dos variantes de tests
de protocolo. El manifiesto enumera también los 27 elementos históricos y las cinco
pruebas posteriores requeridas en la revisión del 11/11, incluidas las de concurrencia.
No se reaplica el parche antiguo ni se reescriben sus propuestas.

Los hashes de 4.916 archivos previos coinciden antes de añadir la documentación R1.
La comprobación final permite exclusivamente la ampliación de `docs/INDEX.md` entre
los archivos ya existentes. Los artefactos de integración y readiness anteriores
se verifican con sus propios `SHA256SUMS`.

## 5. Transición histórica que debe autorizarse

La consulta real del procedimiento existente devuelve **BLOCKED**:
`Current environment is UNKNOWN; no complete recovery inventory`. La disposición
continúa `DISPOSED_DIAGNOSTICALLY_INCOMPLETE`; no se consume y no permite apertura.
La evidencia está en `historical-current-precheck.json`. R1 prohíbe arrancar el
contenedor para obtener el inventario que falta, por lo que no puede cerrar esa vía.

Se propone `ROVER_PROCESS_READERS_SUCCESSOR_V1`, una transición conjunta y exacta:

| Lector | SHA-256 origen | SHA-256 destino |
| --- | --- | --- |
| `sim_processes.py` | `291e9a675e9a41b09e08a1163f27cd2ee59770c11c38434c4214af20c06d144a` | `396e15b6c65c13a7a794c1ade31371b21aa0da52bced459355266473b5b926d2` |
| `start_sim_backend.sh` | `a02843cb0bd280b230bb04919253701dab536bd0c91ec31028aef2141f7c2dc7` | `80240e17a28c98b8cbdbc3f1d9395e27a48218304c7a51fd84dba64dda69f28b` |

Los archivos anteriores están archivados en `reader_compat/process_readers_v1/`.
El consumidor verifica los bytes de ambos lados, exige los dos cambios completos,
incluye la prueba en el enlace sucesor y mantiene intacta `REVISABLE_PINS`.
La transición de recursos existente y las transiciones de boot siguen verificadas
por separado. Una declaración anterior no autoriza el nuevo alcance.

Faltan **dos decisiones distintas**: aprobar estos bytes y el protocolo candidato;
y, más adelante, autorizar un sucesor calculado con observaciones actuales completas:

```text
AUTHORIZE_DIAGNOSTIC_DISPOSITION 891dab60-75f4-4008-b63d-2623ca5221a4 <SHA256_DEL_NUEVO_SCOPE_REAL>
```

La línea es un formato pendiente, no una autorización ni un comando ejecutado.
No hay un digest real válido que pueda anticiparse mientras el inventario sea UNKNOWN.
La aplicación deberá usar el consumidor revisado existente, sus locks y lecturas
frescas. Nunca se editarán manualmente las auditorías originales o sus pines.

## 6. Requisitos pendientes para permitir `rover_only`

1. Dictamen sobre el manifiesto y adopción expresa de las fuentes candidatas;
   repetir las comprobaciones de hashes sobre el árbol que se vaya a ejecutar.
2. Resolver la disposición histórica con la transición revisada y una observación
   actual atribuible. El contenedor está detenido; su puesta en marcha futura necesita
   un paso de preparación autorizado y revisado que no lance vehículos ni use otro
   perfil como atajo. Esta revisión no implementa ni autoriza ese paso.
3. Revisar las dependencias pendientes del lector XRCE del 04/11 y sus pines
   incompatibles para `tools/rover_control.py`; su propuesta anterior no se adopta aquí.
4. Revisar y promover por separado únicamente la ruta pasiva cuando los requisitos
   anteriores estén satisfechos. Las políticas operativa y de ensayo siguen cerradas.
5. Generar un scope pasivo contemporáneo con `rover_passive_scope.build_scope`,
   operator y sesión reales, contenedor exacto, inventario sin conflictos, plazo
   máximo y STOP de esa misma sesión. Obtener su declaración exacta:
   `AUTHORIZE_PASSIVE_ROVER_SESSION <operator_id> <SHA256_DEL_SCOPE_PASIVO>`.
6. Consumirlo una sola vez mediante `run_lifecycle('start', profile='rover_only', ...)`,
   con las reservas, exclusión y precheck actuales. STOP usa el owner guardado, sin
   scope nuevo. El cierre exige confirmación e inventario final vacío.

R2 debe obtener identidad, binding, lecturas pasivas y parada de procesos atribuida,
sin ARM, modos, velocidades, objetivos ni escritura de parámetros. Localización
medida, transformación sitio–odom, `GUID_TIMEOUT`, cadencia y mecanismos de parada
del movimiento siguen pendientes de una fase posterior según
[el procedimiento del primer movimiento](../rover-first-navigation-sitl.md).

## 7. Acciones que requieren autorización humana

La revisión/adopción de este manifiesto y del protocolo de transición; la preparación
del entorno activo fuera de R1; la declaración exacta del sucesor; la promoción
pasiva separada; y la declaración exacta de la sesión R2. El contenido de esta
revisión no concede ninguna de ellas. Commits, pushes y merges también continúan
sin autorizar. No se ha modificado la identidad Git.

## 8. Posibilidad de pasar a R2

**Todavía no.** La revisión técnica está preparada para evaluar la adopción de un
candidato concreto. Aprobarla es un requisito previo y no basta por sí solo:
faltan la recuperación actual autorizada, la revisión de las dependencias pendientes,
el dictamen sobre los hallazgos temporales abiertos, la promoción pasiva y el alcance
exacto de una sesión real. R2 deberá validar dentro
del contenedor el comportamiento que aquí se ha probado con dobles.

## 9. Bloqueo actual y decisión concreta

La primera barrera pública sigue siendo `PASSIVE_SCOPE_POLICY_ENABLED=False`.
Los tres flags permanecen False tanto en el árbol activo como en el candidato.
El contenedor sigue `exited`, código 255, con `StartedAt` del 13/11 y `FinishedAt`
del 15/11. La recuperación no dispone de ejecución actual y el nuevo protocolo
todavía no está adoptado. No se ha arrancado ningún contenedor, vehículo o sesión,
emitido comandos físicos ni ejecutado los backends reales.

La decisión inmediata es **revisar y aceptar o rechazar los bytes identificados por
el manifiesto R1**, incluidos los tests y el enlace verificado de lectores.
Tras esa decisión se puede preparar la autorización de recuperación y R2; no hay
autorización de movimiento implícita. No se declaran desplazamiento ni parada física
verificados. El feedback operativo previo del Rover Agent sigue expresando rechazo.

## Diagramas editables

```mermaid
flowchart TD
  A[Entrada pública rover_only] --> P{Promoción pasiva y scope exacto}
  P -->|False en R1| B[BLOCKED sin efectos]
  P -->|Revisión futura| L[Compuerta, v1.execution.lock, registry.lock]
  L --> R[Lease con owner, sesión y ejecución]
  R --> I[ID completo, StartedAt, boot, generación PID 1]
  I --> C{Inventario completo y sin conflictos}
  C -->|UNKNOWN o conflicto| U[Rechazo; conservar restricciones si hay incertidumbre]
  C -->|Sí| S[START con marcas heredadas; guardar identidad]
  S --> O[Observación pasiva atribuida]
  O --> T[STOP protegido de la misma sesión]
  T --> V{Relectura de identidad antes de cada señal}
  V -->|Cambio o error| U
  V -->|Coincide| F[Confirmar salida e inventario final]
  F -->|Completo| D[CLOSED y liberar según contrato]
  F -->|Incierto| U
```

```mermaid
sequenceDiagram
  participant H as Auditoría histórica inmutable
  participant R as Revisión R1
  participant C as Consumidor candidato
  participant O as Operador
  H->>R: Hashes originales y archivos sellados
  R->>C: Par exacto de lectores y archivos originales
  C->>C: Verificar ambos lados; rechazar cambios parciales o ajenos
  Note over C,O: R1 termina antes de adoptar o aplicar
  O-->>C: Revisión humana de bytes, pendiente
  C-->>O: Nuevo scope con observación real completa, pendiente
  O-->>C: Declaración exacta owner y nuevo digest, pendiente
  C-->>H: Consultar y conservar bytes anteriores
  C-->>C: Añadir sucesor mediante protocolo existente, pendiente
  Note over C: Un sucesor no concede apertura ni movimiento
```

Decisión arquitectónica: [ADR R1](adr-rover-process-reader-transition-r1.md).
