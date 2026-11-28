# Integración offline de agentes jerárquicos y ejecutor multivehículo

28/11/2026. Rama independiente: `feature/agent-executor-preparation`, basada en
`86b8cb6ae24fe1b379268837bd182eef6c061cd6`. Incremento funcional implementado:
**Supervisor → DroneAgent / RoverAgent → planes reconstruidos y revalidados →
puerta de aprobación de prueba → misión multivehículo preparada offline.**

No se ha realizado una ejecución SITL nueva, llamado a MAVLink ni modificado
hardware, SafeFlight o worktrees de otros desarrollos. Las evidencias históricas,
la implementación anterior de agentes y los resultados comparativos permanecen
intactos. No se ha hecho push, merge ni cherry-pick a ramas compartidas.

## Código y contratos comprobados

- `executor_preparation.py`: adaptador opt-in, sin hooks de ejecución. Lee inputs
  indexados, verifica identidades y correlación, reconstruye planes a partir de
  los modelos declarados y aplica los validadores reales, sin confiar en etiquetas
  positivas del productor. Conserva los bytes del manifiesto, .plan y misión JSON.
- `executor_preparation_demo.py`: usa el Supervisor y los especialistas stateful
  existentes. El generador de aprobaciones de prueba está fuera de los agentes.
  Prepara cinco resultados con expectativas explícitas y directorios separados.
- `executor_contract/plan_dispatch.py`: copia exacta del validador candidato;
  el runtime completo está solo en una fixture de tests. Ningún runtime nativo
  se ha importado o conectado desde el adaptador.
- `webapp/data.py` y `experiments.html/js`: muestran tareas del agente y del
  ejecutor, hashes, SYSID declarado de destino, dependencia, resultado de la
  puerta offline y los eventos de preparación separados del diario original.
- `experiments/agent_executor/capture_viewer.py`: abre el visor HTTP de lectura en
  un puerto efímero y captura Chrome con un perfil temporal propio.

La revisión fijada del candidato es
`3064b66bbb5f10683852cca74b756a9c71820bc3`. Durante el sprint avanzó por trabajo
externo a `3cd58f17c167a266505b5f07e5a82b85cd959756`. Los diez archivos de
contrato/datos inspeccionados siguen siendo idénticos en bytes, también contra
los blobs de ese nuevo HEAD; véase [candidate-compatibility.json](candidate-compatibility.json).
No se ha escrito en el candidato. Su política del rover en evolución no se ha
incorporado ni revertido en esta rama.

## Demostración conservada

El CLI terminó con `EXPECTED_RESULTS_OBSERVED` en código limpio
`747bae8aa0d5a568c0ec1fb02d02457e80a9ede4`. Las fixtures de batería, contexto y
consumo son declaradas sintéticas, no telemetría. El identificador previsto de
ejecución es `EXE-44d93ab97847`; **no llegó a iniciarse una ejecución con él**.

| Caso | Resultado observado | Comprobación |
|---|---|---|
| success | PREPARED_OFFLINE_ONLY | Tres planes revalidados, registros TEST_FIXTURE válidos en el instante de evaluación; 0 comandos. |
| without-approval | REVALIDATED_PENDING_TEST_APPROVAL | Validación positiva de los tres planes no crea autorizaciones. |
| failure | REJECTED_OFFLINE_PREPARATION | El tramo GP_N3→GP_N1 mide sqrt(50) m y excede 6 m. La alternativa se propone pero no se aplica en el control sin replanificación. |
| stale-approval | REVALIDATED_PENDING_TEST_APPROVAL | Tras replantear, todos los registros antiguos fallan por misión/manifiesto; el del rover también por hash .plan. |
| replanned | PREPARED_OFFLINE_ONLY | Revisión 1 de RoverAgent; nuevo orden N1,N2,N3, tres tramos de 5 m y nuevas fixtures explícitas. |

La sesión de éxito es `SUP-20261128T140300Z-9ac75d6ca2`; la sesión replanteada,
`SUP-20261128T140301Z-2f682e8959`. Cada llamada a `Supervisor.plan` generó su
propia identidad, sin sustituirla por un ID antiguo. [demo-result.json](demo/demo-result.json)
conserva esa relación. La revisión interna del especialista pertenece a la misma
misión y run en `replanned-source`.

Diarios reales: éxito 22 mensajes; fallo 17; replanteamiento 27, con propuesta,
petición de revisión y validación final. Cada preparación positiva registra
además tres revalidaciones y tres decisiones de la puerta de prueba. La
preparación rechazada registra su causa, sin mensajes de ejecución inventados.
Índices, conversaciones y cadenas de eventos se han verificado después de copiar
las evidencias; detalles en [bundle-verification.json](bundle-verification.json).

El hash del rover pasa de la ruta válida inversa al hash
`89415a0e1caceca99a55d2382ac57da72e674b7cc40e1c0174b88b687fb3d7f4`
de la ruta reparada. Que sus bytes coincidan con una ruta histórica no le da
identidad de ejecución ni nueva evidencia de vuelo: aquí se generan y validan
offline en su propia misión.

## Pruebas y resultados

**176 tests pasan y 3 se omiten**, en 81,66 s. Incluye los **45 tests nuevos**,
no se suman como ejecuciones independientes. Las tres omisiones corresponden
exclusivamente a inferencia remota que exige credenciales y activación explícita.
No se ha ejecutado toda la suite del repositorio ni se declara validación global.

La regresión focalizada cubre integración del Supervisor, jerarquía, dispatcher,
autorizaciones, coordinación multivehículo, proveedores locales, demo académica,
visor y pipeline anterior. El [comando reproducible](regression-command.txt),
[resumen](tests-summary.json), [export de casos del JUnit](test-cases.json) y
[salida final](integration-regression.log) están conservados.

El XML original incluye rutas del entorno de ejecución en los mensajes de
omisión. Se conserva sin modificar fuera de Git y se identifica por SHA-256;
el export publicado es explícitamente derivado, con nombres, tiempos, estados
y razones de omisión. No se han reescrito el XML original ni sus hashes.

Controles negativos nuevos: vehículo/clase/SITL binding y tarea distintos,
misión/run/hash alterados, fichero modificado sin y con resellado, ausencia de
LAND, coordenadas fuera de rango, manifiesto incoherente, paths externos,
symlinks, conversación alterada, input fingerprints diferentes, dependencias no
representables, start_delay no soportado, fuente bloqueada, booleano como
aprobación, sesión distinta, caducidad, origen incorrecto y registro manipulado.

La fixture exacta del ejecutor candidato comprueba realmente que las aprobaciones
detalladas de prueba coinciden con su checker y que, sin aprobación, no se alcanza
`open` ni `execute`, el rover queda BLOCKED_DEPENDENCY y se entregan 0 comandos.
No se invoca un backend vivo. Otra regresión bloquea las llamadas a sockets y
al runtime mientras se prepara la misión; los hashes de la fuente no cambian.

La invalidación no depende solo de cambiar mission_id: dos tests mantienen la
misión y cambian, por separado, plan y dependencias del manifiesto. Los registros
anteriores se rechazan. También se comprueba que OPERATIONAL rechaza TEST_FIXTURE
en la API de autorización detallada, sin confundirlo con el checker candidato.

Las primeras pruebas detectaron tres fallos de desarrollo: carga de la fixture
fuera de su paquete, acceso a metadatos de una aprobación booleana y orden del
diagnóstico de fingerprints respecto de la geometría. Se corrigieron sin
modificar expectativas de seguridad ni políticas. Los logs originales se
conservan fuera de Git y se indexan por SHA en [private-log-index.json](private-log-index.json).

## Visualización comprobada

Capturas reales de Chrome headless con perfil temporal, no imágenes recreadas:

- [Éxito](browser/success.png).
- [Fallo sin aplicar la alternativa](browser/failure.png).
- [Aprobaciones anteriores rechazadas](browser/stale-approval.png).
- [Replanificación preparada](browser/replanned.png).

El DOM renderizado coincide con los recuentos del backend verificado; se conservan
HTML, SHA de PNG, versión del código y hashes del visor en [browser/results.json](browser/results.json).
La captura final corresponde a `2fdf88de6724c4301af0c72caa4ff7dcea6c2b36`;
los bytes del visor y del adaptador son los probados en la regresión anterior.
No hay trayectorias ejecutadas ni canales de telemetría fabricados. Los estados
NOT_EXECUTED y la falta de autorización real permanecen visibles.

## Pendientes para SITL real y límites

1. **Separar autoridad de prueba y autoridad real en el candidato.** Su
   `multi_vehicle.check_approval` delega siempre al modo OFFLINE_TEST y no recibe
   el backend. El CLI sitl_run exige declaración humana y aislamiento, pero
   genera registros simplificados OFFLINE_FIXTURE_ONLY para REAL_SITL. Se
   reproduce la discrepancia mediante su código real congelado, sin usar SITL.
   Esta rama no modifica el runtime ajeno y no permite llamarlo desde agentes.
2. La invalidación actual impide aplicar una aprobación anterior al manifiesto
   revisado. No es revocación persistente global ni cancelación de una sesión ya
   abierta; hace falta una frontera operacional con revisión activa, revocación,
   exclusión y consumo único. Los checksums no autentican a operadores.
3. Falta admisión de una sesión SITL independiente con procedencia, enlaces e
   identidad verificados en vivo, observaciones y cierre. El rover permanece
   condicionado a resultados terminales confirmados de todos los drones y
   liberación de sesiones. Un último waypoint o un .plan válido no bastan.
4. La compatibilidad es deliberadamente 2 ArduCopter + 1 ArduRover, perfil nativo,
   sin retardos temporales ni DAG genérico. El adaptador rechaza otras
   configuraciones; no sustituye al dispatcher de producción ni relaja el rover.
5. La inferencia LLM no se ejecutó. La [guía de integración](../../docs/AGENT_EXECUTOR_PREPARATION.md)
   distingue `ProviderClient/model_intent/reconcile`, el AgentLoop opcional
   anterior y el trabajo necesario para propuestas generativas ligadas a las
   instancias stateful: esquemas, trazas, presupuestos y permisos restringidos.
6. Los experimentos comparativos previos quedan intactos. Este incremento prueba
   compatibilidad y rechazo/aprobación offline, no una mejora atribuible al
   número de agentes ni una nueva ventaja de rendimiento o calidad.

## Reproducción e integración local

```bash
.venv/bin/python -m multiagent.supervisor.executor_preparation_demo --out /tmp/preparacion-agentes-nueva
TFG_PIPELINE_ROOT=/tmp/preparacion-agentes-nueva .venv/bin/python -m webapp.server --port 8765
```

Guía completa, contratos, inferencia futura y rollback:
[AGENT_EXECUTOR_PREPARATION.md](../../docs/AGENT_EXECUTOR_PREPARATION.md).
[changed-source-files.json](changed-source-files.json) enumera los archivos
del código y fixtures nuevos o modificados antes de este paquete de entrega;
[source-commits.json](source-commits.json) conserva el orden de incorporación.
Cada uno es local. Los cambios del visor pueden entrar en conflicto si ese
componente avanza; el resto de la interfaz nueva es opt-in.

[preservation.json](preservation.json) comprueba identidad de los árboles
históricos, políticas y código anterior contra la base. `SHA256SUMS` sella este
paquete. El escaneo final se limita a la superficie nueva y a los commits de
este incremento; no se reescribe historia heredada ni evidencia referenciada.
