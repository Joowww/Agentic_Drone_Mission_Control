# Auditoría e integración del MVP multiagente

## Base y conservación

Revisión del 19/11/2026 en `dev/simulation-recovery-week1`, HEAD
`0c0c54a309542016ba286315cc4556ca12ce4223`. El árbol estaba limpio al iniciar la inspección.
No se han realizado commits, pushes, merges, cambios de identidad Git ni cambios en
`main`. No se han modificado repositorios externos, hardware ni evidencias históricas.

Las referencias siguientes son **locales**; no se ha realizado fetch ni se afirma
que reflejen cambios remotos posteriores. La comparación se hizo sin cambiar de rama.

| Rama | HEAD | Commits solo en rama activa / solo en rama comparada | Decisión |
| --- | --- | --- | --- |
| `main` | `3cd8c9038` | 26 / 0 | Ancestro; la rama activa conserva correcciones J4 y recuperación posteriores |
| `feature/hermes-integration` | `83a147dda` | 27 / 40 | No integrar de forma global: exportador y rutas anteriores |
| `feature/multiagent-opik-evaluation` | `738037913` | 27 / 308 | Conserva desarrollos y nomenclatura previos a consolidación; portar solo diferencias justificadas |
| `feature/rover-sitl-first-motion` | `2e206f1fa` | 27 / 141 | Subsistema anterior a la consolidación actual; no recupera por sí solo una prueba de movimiento |
| `feature/natural-language-qgc-plan` | `da70f5f07` | 27 / 1 | Entrada/exportación histórica; no sustituir el exportador estricto actual |

Existe el tag `sim-v0.1-working` (`78d0d3c70`), que es una referencia histórica y no
una nueva ejecución. La rama multiagente contiene ficheros de configuración de herramientas de desarrollo; se
identifican como archivos preexistentes de otra referencia y no se importan ni se
borran. En el checkout actual no se han creado archivos equivalentes. La integración
Hermes existente bajo `.hermes/` pertenece a la tecnología del proyecto y no se altera.

## Recuperación de trabajo aislado

Se inspeccionaron las entregas conservadas fuera del checkout:

- `Offline_Integrated_Demo_20261113`: demo independiente y propuestas D1/D2/G1.
- `QGC_Plan_Validation_20261113`: entrega final D1/D2, pruebas y parche de home finito.
- `TFG_Integration_v3_20261114`: secuencia offline, capacidades, observación /2 y
  observabilidad adicionales. No se incorpora en bloque: depende de componentes
  ajenos al MVP actual y mantiene un contrato de observación alternativo.

Los parches recuperados proceden de `QGC_Plan_Validation_20261113/delivery_final/independent/`
y de `home_altitude/0004-proposed-home-position-finite-numbers.patch`. Sus rutas y
hashes quedan registrados en `evaluation/integration_2026_11_19/audit-context.json`.
Se aplican cambios de contenido y pruebas, sin importar commits, cabeceras de autoría
ni mensajes de los paquetes. Los originales permanecen intactos.

### Defectos reproducidos y correcciones

| Defecto | Antes | Corrección |
| --- | --- | --- |
| D1: altitud de entrada perdida | El brief no conservaba la altura; podía volver a la altura del contexto | Conservar altitud uniforme cuando el terreno está declarado plano; solicitar aclaración para perfil no representable o referencia no comparable |
| D1: semántica vertical ambigua | Frame omitido, `Altitude` contradictorio o TAKEOFF distinto podían cambiar el significado | Validar frame, modo vertical, concordancia de campos y altura de TAKEOFF |
| D2 final: versiones y secciones | Versiones no soportadas o no enteras y contenido de geovalla/rally podían leerse sin representarse | Exigir versiones enteras soportadas y rechazar contenido no importable |
| Home no numérico | `float(None)` escapaba como `TypeError`; algunos valores se coercionaban | Exigir tres números finitos, sin booleanos ni cadenas, con error `ValueError` |
| Admisión estructurada | `StructuredInterpreter` aceptaba un brief aunque la entrada solicitara aclaración o estuviera rechazada | Rechazar antes de interpretar cualquier entrada cuyo estado no sea `OK` |
| Demo sin resultado de ejecución | La planificación terminaba pendiente de autorización | Añadir ejecución mediante fixture y devolver los resultados al mismo supervisor |

La batería recuperada reprodujo **86 fallos y 31 aciertos** antes de las correcciones
QGC. Tres pruebas adicionales reprodujeron el paso incorrecto de entradas no
admitidas al supervisor. Las expectativas existentes no se han relajado.

## Ejecución reproducible

Desde la raíz del proyecto, con el entorno existente:

```bash
.venv/bin/python -m multiagent.integrated_mission --simulated --complete-offline --approve-fixture --attempt-id demo-1 --out /tmp/tfg-demo-1
```

La carpeta debe ser nueva. `--approve-fixture` solo admite tareas del ejecutor de
prueba y no constituye aprobación humana de un vehículo. Sin ese argumento se
produce `PENDING_AUTHORIZATION`, cero ejecuciones y código de salida 1. La ruta de
planificación anterior sigue disponible sin `--complete-offline`.

El resultado incluye plan, coordinación, observación sintética, trazas, estado de
cada tarea, resultados calculados y consolidación del supervisor. La misión de
prueba conserva dos drones y un rover, ejecutados secuencialmente. Los resultados
contienen misión, intento, vehículo, agente, fuente y evidencia. Los reintentos
implícitos están excluidos; repetir `run` sobre una instancia terminal devuelve el
resultado almacenado. No se acredita exclusión entre procesos independientes.

```bash
.venv/bin/python -m pytest -q tests/test_multiagent_offline_execution.py tests/test_multiagent_supervisor_mcp.py tests/test_multiagent_structured_gate.py
.venv/bin/python -m multiagent.integration_smoke
.venv/bin/python -m multiagent.integration_battery --out /tmp/tfg-battery-1
.venv/bin/python -m pytest -q -m 'not llm'
```

La herramienta MCP `plan_multiagent_mission(context, text)` del servidor de
planificación reutiliza el mismo supervisor, con vocabulario controlado y contextos
sintéticos permitidos. No configura una instalación Hermes ni llama a su proveedor
LLM. La conexión del cliente es un siguiente paso separado del test en proceso.

## Madurez y siguientes hitos

| Componente | Existe | Offline | SITL actual | Integración | Pendiente |
| --- | --- | --- | --- | --- | --- |
| Supervisor | Sí | `VERIFIED_OFFLINE` | `NOT_TESTED` | Planificación y consolidación de resultados fixture | Recibir resultados operativos atribuidos |
| Drone Agent | Sí | `VERIFIED_OFFLINE` | `NOT_TESTED` | Plan → validación Hermes → fixture | Sesión de vuelo y cierre acreditados |
| Rover Agent | Sí | `VERIFIED_OFFLINE` | `BLOCKED` | Plan → revalidación → fixture | Política revisada, binding y localización viva |
| Hermes/MCP | Sí | `VERIFIED_OFFLINE` | `NOT_TESTED` | Funciones deterministas y entrada MCP del supervisor | Conectar cliente/modelo configurado y probarlo |
| Ejecutor aéreo | Sí | `VERIFIED_OFFLINE` | `NOT_TESTED` en esta revisión | Puertas previas existentes; el nuevo fixture no las llama | Repetir vuelo de tres waypoints con J4 |
| Ejecutor rover | Sí | `VERIFIED_OFFLINE` | `BLOCKED` | Adaptadores y admisión existente | Primer desplazamiento medido y parada |
| Percepción | Sí | `VERIFIED_OFFLINE` sintética | `NOT_TESTED` | Geometría y puerta de observación | Fuente de cámara y atribución misión/intento |
| JetRacer Pro | Stub | `VERIFIED_OFFLINE` del stub | No aplicable | Contrato de hardware existente | Driver y localización física `DESIGNED`, hardware `NOT_TESTED` |
| Misión dron–rover | Sí en fixture | `VERIFIED_OFFLINE` | `BLOCKED` | Tres roles y resultados finales | Verificar rover y después unir ejecutores SITL |

Los vuelos y las llamadas Qwen de registros históricos permanecen diferenciados de
las ejecuciones nuevas. La revisión no acredita hardware físico ni rendimiento
operativo. No se han enviado datos a Opik.

La arquitectura detallada, los diagramas y la interfaz propuesta para SafeFlight
figuran en [la arquitectura de integración](architecture/mission-integration-2026-11-19.md).
Los bloqueos y pasos del rover están en [el procedimiento SITL](architecture/rover-sitl-readiness-2026-11-19.md).
La preparación física está en [el manual JetRacer](architecture/jetracer-integration.md).

## Resultados de validación

Los recuentos se solapan y no deben sumarse como tests distintos.

| Ejecución | Superados | Fallidos | Omitidos | Observación |
| --- | ---: | ---: | ---: | --- |
| Suite general de referencia, antes de aplicar cambios QGC | 5551 | 1 | 6 | 5558 seleccionados, 1133,13 s; un aviso del SDK LangSmith |
| Rutas afectadas sobre el código final | 206 | 0 | 0 | QGC, semántica, puerta estructurada, ejecución offline y MCP |
| Smoke final, 14 áreas | 1456 | 0 | 2 | Incluye 4 comandos CLI con salida 0 y replay histórico |
| Nuevas comprobaciones de ejecución y supervisor MCP | 33 | 0 | 0 | Incluidas también en las 206 anteriores |
| Contratos rover, JetRacer stub y preparación de navegación | 36 | 0 | 0 | Solo offline |
| Registro MCP y supervisor | 6 | 0 | 0 | Solo en proceso |
| Repetición aislada del fallo temporal | 1 | 0 | 0 | No demuestra que el defecto esté corregido |
| Batería local de integración | 18 escenarios esperados | 0 | 0 | Cero comandos; los bloqueos previstos cuentan como resultado esperado |

El fallo de la suite general fue
`tests/test_rover_pipe_budget.py::test_old_budget_lets_the_real_alarm_break_the_session`:
se esperaba `response_received=False` y se observó `True`. El test fuerza el
presupuesto antiguo mediante monkeypatch y hace competir SIGALRM con el plazo del
worker. Pasó aislado después. La causa es compatible con el orden temporal de esa
carrera; no se ha aislado causalmente la carga del host. El historial documenta
**otras dos** intermitencias bajo carga, no este caso concreto. No se modifican el
test, los controladores ni los pines para ocultar el fallo.

Las seis omisiones corresponden a dos pruebas cuyo ledger solo existe en el snapshot
revisado y cuatro variantes de cierre cubiertas por otro contrato de arranque fallido.
No hubo errores de colección o importación en la suite general. La suite completa
no se repitió tras QGC; se verificaron las suites afectadas y las 14 áreas del smoke.

Además de los fallos históricos recuperados, 15 casos de campos verticales malformados
reprodujeron 13 fallos y 2 rechazos correctos. Se añadió validación de tipos enteros
para frame/modo y números finitos para las alturas. Ya no se truncan referencias
como `frame=3.5` ni se acepta una altura infinita en esa conversión. El test de perfil
no uniforme comprueba ahora el recorrido hasta `NEEDS_CLARIFICATION` dentro del grafo,
con cero tareas ejecutables.

## Tabla de entrega

| Funcionalidad | Estado anterior | Cambios realizados | Estado actual | Pruebas | Evidencia | Bloqueos | Próximo paso |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Tres agentes offline | Propuesta pendiente, sin resultado de ejecutor | Fixture con aprobación acotada, dependencias, identidad e informe recibido por el supervisor | `COMPLETED_OFFLINE`: dos tareas aéreas y una terrestre | 33 checks nuevos; incluidos en 206 afectados | [Resultado final](../evaluation/integration_2026_11_19/mission-final/result.json) | Sin dinámica ni vehículos; idempotencia local | Conectar resultados operativos tras validar SITL |
| Hermes–LangGraph | Herramientas y supervisor separados a nivel de entrada MCP | `plan_multiagent_mission` delega al supervisor existente | `VERIFIED_OFFLINE` en proceso | 6 checks de registro y supervisor | [Respuesta MCP](../evaluation/integration_2026_11_19/mcp-supervisor.json) | Cliente Hermes no conectado en esta revisión | Revisar/configurar cliente y proveedor por separado |
| `.plan` y aclaraciones | Altitudes/versiones y entrada estructurada con defectos reproducibles | Recuperar D1/D2 final y home finito; bloquear entradas no admitidas; rechazar tipos verticales malformados | `VERIFIED_OFFLINE` | 206/206 afectados | [Pruebas](../evaluation/integration_2026_11_19/tests.json) | Perfil de varias alturas requiere aclaración por diseño | Ampliar muestras de terceros sin perder semántica |
| Rover SITL | Movimiento no acreditado, políticas desactivadas | Inventario actual y procedimiento con criterios de telemetría/parada | `BLOCKED` | 36 offline; ninguna maniobra SITL nueva | [Estado de simulación](../evaluation/integration_2026_11_19/simulation-binding.json), [procedimiento](architecture/rover-sitl-readiness-2026-11-19.md) | Sesión no activa; políticas de movimiento y revisión de control pendientes | Resolver revisión y acreditar sesión antes del ensayo |
| Dron–rover SITL | Sin misión conjunta acreditada | Preservar ejecutores/contratos y documentar dependencia de cierre aéreo | `BLOCKED` | Smoke y batería local, sin movimiento | [Batería local](../evaluation/integration_2026_11_19/local-battery/summary.json) | Depende del primer movimiento rover | Ensayo individual y después misión secuencial |
| JetRacer Pro | Contrato y stub ya existentes | Manual de acceso futuro, inventario y diseño de localización/parada | `DESIGNED` para hardware; stub `VERIFIED_OFFLINE` | Tests existentes del stub y contrato | [Preparación física](architecture/jetracer-integration.md) | Hardware no disponible; sin localización ni driver acreditados | Inventario del equipo recibido |
| Arquitectura | Documentación previa distribuida | Inventario real, diagramas, estados, interfaces SafeFlight, ADR y matriz de madurez | Documentada para el alcance verificado | Correspondencia con código y resultados | [Arquitectura](architecture/mission-integration-2026-11-19.md), [ADR](architecture/adr-offline-execution.md) | Sin validación física nueva | Actualizar estados cuando haya evidencia SITL |

## Revisión del árbol de trabajo

Los cambios de código afectan a `inputs/qgroundcontrol_adapter.py`,
`multiagent/mission_inputs.py`, `multiagent/integrated_mission.py`,
`multiagent/mcp_planning_server.py`, `multiagent/orchestrator.py` y el nuevo
`multiagent/offline_execution.py`. Se amplía una prueba existente y se añaden seis
módulos de pruebas. La documentación nueva está en `docs/architecture/` y este
informe; `docs/INDEX.md` incorpora los enlaces. No hay dependencias nuevas.

El inventario exacto y los hashes de los archivos de código, pruebas y documentación
están en `evaluation/integration_2026_11_19/source-manifest.json`. Los resultados se
sellan con `SHA256SUMS`. Las carpetas `mission` y `pending` conservan ejecuciones
preliminares de esta integración; `mission-final` es la demostración final. Se
conservan los logs de referencia y de regresiones fallidas antes de corregirlas.

`git diff --check` no detecta problemas. No se han introducido configuraciones,
memorias, firmas ni coautorías de herramientas de programación. No se ha cambiado
la identidad Git, y no se ha realizado commit, push ni merge. El árbol queda con
cambios sin añadir al índice, disponibles para revisión.
