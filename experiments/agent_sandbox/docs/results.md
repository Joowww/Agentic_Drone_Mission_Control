# Resultado del sprint experimental — 26 de noviembre de 2026

## Estado real

OpenSandbox: **adaptador offline**, no runtime real. El SDK 1.2.1 se instaló en un
entorno privado y se probaron sus modelos y serialización HTTP. Los dobles usados
para probar el ciclo de vida no son sandboxes ni aportan resultados de aislamiento.
El baseline local sí ejecuta procesos con Landlock/seccomp y límites medidos.
El smoke está preparado, deshabilitado, y exige un despliegue independiente verificado.

Base fijada: `da418beac0774371d20bae6fc719924821e641ff` de la rama unificada.
Rama final: `feature/agent-sandbox-evaluation`. Los commits no cambian el supervisor,
launchers, políticas centrales, Docker compartido ni SafeFlight. No se ejecutó hardware.
El contenedor `tfg-safeflight-sitl` se observó activo al comenzar; no se realizaron
acciones de creación, reinicio, detención o reconfiguración sobre Docker durante
este trabajo. La ausencia de un runtime independiente auditado determina el alcance.

## Tests y experimentos ejecutados

| Prueba | Resultado |
| --- | --- |
| Suite privada pytest | **60 passed**, ninguna omitida; 1 warning de deprecación del SDK OpenSandbox |
| Validación de copia del plan registrado | VALIDATED solo para análisis; 3 waypoints; SHA-256 preservado |
| Pruebas negativas del kernel | 13 comprobaciones verdaderas, incluyendo dispositivo existente, TCP/UDP/UNIX, archivos externos y fork/exec |
| Muerte abrupta y cancelación | Hijo termina; limpieza normal y recuperación por journal comprobadas |
| MCP real independiente por stdio | initialize, list_tools y llamada real al proceso local correctos |
| JSON Schemas de solicitud/respuesta | Comprobados contra entrada y respuesta reales |
| SDK OpenSandbox | Modelos y HTTP con transporte de prueba; sin runtime o red real |
| Benchmark local | **50/50** resultados esperados; 0 fallos de limpieza |
| Runtime OpenSandbox, probes dentro de él y comparación A/B real | **NO EJECUTADOS** |
| Servicio o SDK Opik, envío remoto | **NO EJECUTADOS**; payload local y redacción/correlación probados |
| Apertura GUI PlotJuggler | **NO EJECUTADA**; CSV producidos y comprobados |
| Nuevo modelo LLM, misión física o SITL nueva | **NO EJECUTADOS** |

El warning corresponde a `use_server_proxy`, ruta del servidor que el SDK 1.2.1
mantiene pero marca como deprecada. Se conserva para mantener el camino de datos del
adaptador preparado a través del control plane local; antes del despliegue real debe
revisarse el ingress recomendado. No se oculta la advertencia.

La suite prueba entrada externa/traversal/symlinks, tamaño, JSON corrupto y duplicado,
no finitos, órdenes y cargas no permitidas, timeout, CPU, memoria, disco, cancelación,
muerte del proceso, resultado parcial y discrepancias de hashes. Incluye redacción,
correlación de eventos, frecuencias de telemetría y contrato MCP. La configuración de
producción no se altera para acomodar estos tests.

## Benchmark local

Diez casos de `fixtures/cases.json`, cinco repeticiones secuenciales por caso:
misión válida, batería insuficiente, viento excesivo, plan malformado, coordenadas
prohibidas, velocidad excesiva, rover fuera de límites, timeout inyectado, operación
de ejecución no autorizada y contenedor multivehículo no soportado. Son evaluaciones
sintéticas; el seed es una copia real del plan generado para un escenario sintético.
No hay diez misiones físicas ni cincuenta observaciones independientes.

Resultados: 5 aceptados como análisis, 40 rechazos y 5 timeouts
esperados. Las huellas semánticas son consistentes entre repeticiones de cada caso.
Los tiempos y recursos varían y no forman parte de la huella semántica.

| Medida local | n | Mediana | Mínimo | Máximo |
| --- | ---: | ---: | ---: | ---: |
| Inicialización hasta worker restringido listo | 45 | 48.334 ms | 47.039 ms | 62.742 ms |
| Análisis semántico dentro del worker | 45 | 0.223 ms | 0.103 ms | 0.492 ms |
| CPU del proceso hijo, incluido arranque | 50 | 63.882 ms | 48.578 ms | 78.671 ms |
| RSS máximo del proceso hijo | 50 | 23948 KiB | 23820 KiB | 24076 KiB |

Duración total mediana de la llamada local: **68.630 ms**, incluyendo staging,
arranque, IPC y limpieza. Los cinco timeouts no producen intervalos de análisis ni
inicialización completados: no se rellenan con ceros. El ensayo usa WSL2, Python 3.12,
Landlock ABI 7 y caché del sistema caliente; no mide cold boot o pull de imágenes.
La latencia total de planificación queda desconocida porque no se invocó al planificador.
En el adaptador remoto, preparación del sandbox y RPC del comando son intervalos
separados del análisis semántico. No se comparan nombres de métricas con alcances distintos.

Fuente íntegra: [benchmark.json](../results/benchmark.json),
[tests](../results/pytest-final.txt), [probe](../results/isolation-probe.json),
[entorno](../results/environment.json).

## Evidencias del rover y observabilidad

Se enlazan misión `SUP-20261125T174640Z-37dfa27b50`, lifecycle
`f47a70d4-4dba-4522-aba0-9549ac826958` y plan
`691e907b0d97f2cb8550e59ec8d3f6e8e96b84169cd50ed441395a282fefa94a`.
El plan de la copia tiene 3 waypoints y 2.397 m de distancia horizontal calculada.
El registro de ejecución informa 3/3 objetivos y 2.144 m recorridos: son magnitudes
respectivamente previstas y medidas, no una discrepancia que se deba corregir.
No se produjo una nueva ejecución del rover durante este sprint.

Se exportaron los 16 eventos registrados de LangGraph y sus intervalos, con IDs de
correlación y hashes de procedencia. La duración del root del grafo no se presenta
como tiempo total de interpretación EETAC/Hermes. Proveedor y modelo en el resumen
son los valores reportados por el artefacto; no se descubre un modelo subyacente a
partir de un alias. Los tokens/costes ausentes permanecen desconocidos.

El resumen de ejecución conserva tanto el veredicto `PLAN_MISSION_COMPLETED` y el
estado global `COMPLETED`, como el campo de lifecycle `CLOSED_INCOMPLETE` que también
figura en esa evidencia. No se reescribe la fuente ni se inventa una reconciliación.
El exportador identifica el origen como SITL registrado en escenario sintético.
Se añade además un evento experimental realmente medido de la nueva herramienta;
no se inserta retrospectivamente en el grafo histórico.

[Payload Opik local](../results/opik-recorded-payload.json),
[decisión local nueva](../results/opik-local-decision-payload.json),
[resumen correlacionado](../results/recorded-mission-summary.json).
Las solicitudes/prompt no se publican en claro por defecto. No se envió información
ni se buscaron credenciales para Opik, EETAC o AIDA.

## Telemetría y próximas demos

CSV completamente reproducibles desde Git: observador histórico con namespaces
ap_v1/ap_v2, 3 muestras por señal de armado, modo y altura AMSL.
Exportación adicional del registro f47a70d4, validado por hash: 4.697 muestras de
velocidad y altura local, 97 de armado/modo, 347 por señal global/NED y 69 STATUSTEXT. No se inventa batería ni
se remuestrean señales de frecuencia distinta. Las limitaciones y apertura en
PlotJuggler figuran en [plotjuggler.md](plotjuggler.md).

La próxima demo puede mostrar una llamada MCP que recibe la copia de un plan y
responde con métricas/razones/huellas, rechazo de una operación no autorizada, límites
reales del proceso, comparación reproducible entre diez casos, trazabilidad hacia
la misión histórica y CSV de telemetría. OpenSandbox real debe mostrarse como pendiente,
no como un runtime ya acreditado.

## Integración propuesta, sin merge

1. Revisar el diff limitado a `experiments/agent_sandbox`, tests, límites y licencias.
2. Aplicar los commits experimentales completos por cherry-pick en una rama de revisión;
   no aplicar únicamente el exportador aislado sin sus validadores y correcciones.
3. Incorporar en un cambio posterior un nodo opcional después de generar cada plan.
   El nodo recibe una copia y restricciones de una fuente confiable, no autoridad
   operacional aportada por el agente. Comprueba input/output hashes, registra el
   resultado y conserva la semántica de estados descrita en el contrato.
4. Mantener autorización y ejecución existentes fuera del sandbox. Ningún retorno
   VALIDATED debe disparar subida de misión, armado o vuelo. Fallos e indisponibilidad
   mantienen la propuesta pendiente de revisión.
5. Antes de habilitar el backend remoto, desplegarlo en infraestructura independiente,
   ejecutar probes y completar la tabla A/B con las mismas entradas. No modificar el
   MCP principal o las políticas centrales para adaptar este experimento.
