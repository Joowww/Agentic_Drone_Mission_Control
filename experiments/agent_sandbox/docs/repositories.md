# Matriz de repositorios y decisiones

Instantánea consultada el 26 de noviembre de 2026; revisiones completas, fecha del
commit y licencia reportada por GitHub en `results/external-repositories.json`.
No se clonaron ni incorporaron estas pilas al flujo de producción. Las licencias
indicadas corresponden al repositorio principal, no a todas sus dependencias.

| Repositorio y revisión | Arquitectura / dependencias relevantes | Licencia | Relación con el TFG y decisión |
| --- | --- | --- | --- |
| [OpenSandbox](https://github.com/opensandbox-group/OpenSandbox/tree/48347c8789202b611d2b8a184e6be260160f030f), `48347c8` | Servidor de ciclo de vida, execd, SDKs y backends Docker/Kubernetes; red mediante políticas del runtime. SDK Python 1.2.1 probado offline. | Apache-2.0 | Implementado adaptador experimental para la misma herramienta del baseline. Runtime no ejecutado por coexistencia con SITL; smoke y condiciones de despliegue preparados. |
| [Opik](https://github.com/comet-ml/opik/tree/8903ca6499ddd95de5d5d60655cd2ef542bbd6fb), `8903ca6` | Traces/spans, SDKs y plataforma de evaluación/observación. Un servicio añade dependencias de almacenamiento y operación; no es requisito del exportador local. | Apache-2.0 | El TFG ya contiene exportadores Opik. Se añade otro adaptador experimental de eventos y correlación con la misión/plan/sandbox, sin modificarlos ni enviar datos. SDK/servicio remoto no probados aquí. |
| [TypeFly](https://github.com/typefly/TypeFly/tree/ef1f5cc2555c8d2d2f9035516152baab66b924c4), `ef1f5cc` | Planificador LLM con habilidades registradas; programa Python dentro de un plan JSON; visión YOLO, servicios Flask/Quart/gRPC, OpenAI, PyTorch/OpenCV, adaptadores Tello/ROS2. | Apache-2.0 | Solo estudio. Interesa el catálogo acotado de habilidades y la separación de percepción/planificación. Se descarta integrar otra pila LLM o ejecutar Python generado. |
| [ardupilot_gazebo](https://github.com/ArduPilot/ardupilot_gazebo/tree/f116b03552d05c8d0b0bed5ed67033a1183121d1), `f116b03` | Plugin C++ que conecta Gazebo Sim y SITL mediante JSON; modelos y mundos; dependencias Gazebo y toolchain de compilación. | LGPL-3.0 | Ya utilizado por la arquitectura del TFG. No se recompila, despliega ni modifica; la integración experimental consume evidencias registradas. |
| [ArduPilot](https://github.com/ArduPilot/ardupilot/tree/6034266b5abffd36fb4b89f0bf61fb6db8aed85d), `6034266` | Autopilotos C++ ArduRover/ArduCopter y otros, SITL y protocolos de vehículo; toolchain y submódulos relevantes. | GPL-3.0 | Ya utilizado. El tip consultado no acredita la versión ejecutada en el registro histórico. No se inicia otra simulación ni se sustituyen binarios. |
| [PlotJuggler](https://github.com/PlotJuggler/PlotJuggler/tree/f300b96b2e7541dc8daaea572dfdfc645cf33bdc), `f300b96` | Aplicación C++/Qt de series temporales, importadores CSV y plugins para otros formatos/streaming. | MPL-2.0 | Implementado exportador CSV independiente, sin instalar GUI ni plugins ROS. Apertura interactiva no probada en el sprint. |

## TypeFly frente a Hermes/MCP/LangGraph

TypeFly combina percepción, contexto de escena y un catálogo de habilidades en un
planificador que puede emitir un programa Python. Hermes aporta la interfaz de
petición; MCP delimita las herramientas; LangGraph conserva estados y validaciones;
el artefacto del TFG es un plan declarativo acompañado de restricciones y evidencias.
La idea reutilizable es describir capacidades con argumentos y precondiciones
explícitos, y validar referencias antes de despachar tareas. No se reutiliza un
intérprete de programas LLM ni se delega autorización en una habilidad.

Una aplicación posterior podría exponer únicamente habilidades como analizar un plan,
resumir métricas observadas o comparar propuestas. La propuesta presente ya aplica
ese principio con una sola herramienta MCP. Percepción y asignación de tareas siguen
en los componentes existentes; no se instala el conjunto YOLO/PyTorch/Tello de TypeFly.

Fuentes: [TypeFly README](https://github.com/typefly/TypeFly/blob/ef1f5cc2555c8d2d2f9035516152baab66b924c4/README.md)
y [dependencias](https://github.com/typefly/TypeFly/blob/ef1f5cc2555c8d2d2f9035516152baab66b924c4/pyproject.toml),
[OpenSandbox arquitectura](https://open-sandbox.ai/architecture/),
[Opik](https://github.com/comet-ml/opik),
[PlotJuggler](https://github.com/PlotJuggler/PlotJuggler).
