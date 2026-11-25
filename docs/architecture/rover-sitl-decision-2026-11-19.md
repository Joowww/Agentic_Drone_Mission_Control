# Decisión operativa: primer movimiento ArduRover SITL

Estado: `BLOCKED_BEFORE_START`, revisión posterior al MVP offline del 19/11/2026.
Base Git: `dev/simulation-recovery-week1`, `0c0c54a30`, con los cambios del primer
hito conservados sin commit. No se arrancó ninguna simulación ni se emitieron mandos.

## Evidencia comprobada

El inventario reproducible está en `tools/rover_sitl_readiness.py`:

```bash
.venv/bin/python -m tools.rover_sitl_readiness --out /tmp/rover-readiness-new.json
```

El código de salida 1 corresponde al resultado `BLOCKED`, no a un fallo de colección.
El fichero debe ser nuevo. El inventario utiliza Docker inspect, listado de
contenedores/volúmenes y lectura de metadatos dpkg mediante `docker cp` del contenedor
**detenido**. En esta captura no se utilizó `docker exec`, START, STOP ni
publicadores ROS. El resolver de binding existente puede consultar inventarios de
procesos mediante lecturas dentro del contenedor si encuentra una sesión activa;
no arranca esa sesión ni emite mandos.

| Componente | Resultado | Alcance de la evidencia |
| --- | --- | --- |
| Docker | Contenedor TFG `exited`, código 255, `OOMKilled=false`; hay otros proyectos activos | No se cambió el estado de ningún contenedor ni volumen |
| Gazebo | Sim 8.15.0; metapaquete Harmonic instalado | Versión/paquetes, no una simulación funcionando |
| ROS 2 | `ros-humble-rclpy` 3.3.21 y `ros-humble-ros-environment` 3.2.2 instalados en el contenedor | Metadatos de instalación; `ros2` no está en PATH del host |
| ArduRover | Binario montado presente; SHA-256 `95f4b5a5efddbe2723496d0febebd4bb0b2b7019ce228b91da422fbcb19a76fb` | Binario no ejecutado; no acredita su readiness |
| Binding | `UNKNOWN`, `bound=false`, `METADATA_NOT_ACTIVE` | No hay sesión actual atribuida para el ensayo |
| START rover | `PASSIVE_SCOPE_POLICY_ENABLED=False` | La entrada pública rechaza `rover_only` antes del backend y de las reservas |
| Movimiento | `OPERATIONAL_ROVER_ENABLED=False`, `SITL_TRIAL_POLICY_ENABLED=False` | Las dos rutas de movimiento están cerradas |

El rechazo del START se ejercitó contra `run_lifecycle`, con las constantes reales
sin monkeypatch. Las fronteras de proceso y reserva tenían tripwires; ninguna fue
alcanzada. El resultado y la lista vacía de intentos constan en
`evaluation/rover_readiness_2026_11_19/public-start-gate.json`. No se intentó arrancar
otro perfil para sortear el rechazo.

## Por qué no puede autorizarse un movimiento con estos datos

El primer bloqueo alcanzable es la promoción de START, incluso antes de disponer
de una sesión. La ausencia de binding y las políticas de movimiento son bloqueos
adicionales independientes. Todavía no pueden observarse pose inicial, identidad
actual del publicador, cadencia, GUID_TIMEOUT efectivo, llegada ni parada.
El desplazamiento queda `null` y `stop_verified=false`.

La comprobación literal del manifiesto protegido del 07/11 da **20/27 coincidencias**,
no las 23/27 de la descripción del 09/11. Hay seis rutas con bytes diferentes y una
ruta histórica renombrada que ya no existe con ese nombre. Entre los cambios figuran
el esquema v2, el adaptador de payload, lifecycle, STOP y pruebas. Es una comparación
de procedencia, no un dictamen de corrección de cada cambio. El manifiesto histórico
no se ha reescrito ni se usa como aprobación de los bytes actuales.

`present_recovery.reader_hashes()` incluye `sim_processes.py` y
`start_sim_backend.sh`. La transición de lectores de `historical_disposition` no
admite sustituirlos arbitrariamente. Se conservan exactamente los scripts y sus pines.

## Procedimiento concreto de resolución

1. Preparar una revisión nueva del paquete sobre los bytes actuales. Incluir los 27
   elementos históricos, sus renombres y las pruebas posteriores de START/STOP,
   propiedad de procesos y vinculación J4. Registrar hashes y diferencias actuales.
2. Resolver el camino pasivo en `start_sim_backend.sh`, `sim_processes.py` y
   `stop_sim_backend.sh`: cada proceso debe estar ligado al owner y arranque;
   inventarios incompletos, PID reciclados y otro owner deben impedir señales.
   Probar también que START no detiene procesos de otra sesión y que un cierre
   fallido conserva restricciones. La propuesta antigua requiere correcciones
   descritas en `docs/rover-package-review-2026-11-09.md`.
3. Resolver la transición de lectores antes de cambiar scripts fijados: cerrar las
   disposiciones pendientes con el procedimiento existente, o preparar una transición
   verificada de hashes de origen/destino y su autorización exacta. Registrar una
   revisión nueva; conservar los manifiestos históricos.
4. Obtener el dictamen de esa revisión y la promoción de la ruta de sesión. En esta
   entrega no se modifican las tres constantes de política. La autorización general
   de trabajar en SITL no fabrica los identificadores ni las declaraciones exactas
   que exige cada contrato.
5. Cuando START sea admisible, construir el alcance pasivo real y su autorización
   por la entrada protegida, conservar owner/lifecycle/boot/contenedor y comprobar
   también la posibilidad de cerrar esa misma sesión. No ejecutar scripts backend
   directamente.
6. Acreditar `rover_01/v3`, fuentes ROS, posición y marco, salud, inmovilidad y
   mecanismos de parada. Medir RTF/cadencia y leer los parámetros de failsafe por
   una fuente atribuida sin alterarlos. Los pasos y APIs están en
   `rover-sitl-readiness-2026-11-19.md`.
7. Construir `rover_first_navigation.build_trial` con esos datos contemporáneos,
   verificar `dry_run` y obtener las declaraciones exactas del scope resultante.
   La promoción del ensayo exige una revisión propia; la aprobación offline del MVP
   no es consumible por ese ejecutor.
8. Tras las admisiones, ejecutar un único ensayo corto. Registrar posiciones inicial
   y final, desplazamiento, error, velocidad, antigüedad de muestras, parada observada,
   desarmado y cierre. Ante efecto incierto, no repetir comandos y conservar reservas.

Los pasos 1–4 bloquean el inicio seguro actual. No se propone activar una constante
sin cerrar sus requisitos. La prueba de movimiento no puede declararse realizada.

## Integración del resultado en el Rover Agent

`multiagent.rover_agent.sitl_readiness_feedback` transforma el inventario en el
feedback existente `REFUSED`, con `physical_effect=false`. La función no cambia
`plan_ground`, no importa controladores y no concede autoridad. El puente existente
`rover_executor_bridge.feedback_event` produce `GROUND_TASK_REFUSED_BY_EXECUTOR`.
El ejemplo guardado es una inspección, sin despacho de misión.

Los estados de planificación permanecen separados del estado operativo. No se
inyecta una inspección real como evento `TEST_FIXTURE` en el coordinador, cuya
admisión actual solo reconoce fixtures. La integración de llegada y parada reales
permanece pendiente de un ensayo atribuible y una fuente de eventos revisada.

```mermaid
flowchart TD
  A[Inventario de solo lectura] --> B[START rover_only]
  B -->|Política de promoción deshabilitada| C[BLOCKED antes de reservas y backend]
  C --> D[Feedback REFUSED del Rover Agent]
  D --> E[Puente: GROUND_TASK_REFUSED_BY_EXECUTOR]
  C --> R[Revisión de propiedad, cierre y transición de lectores]
  R -. dictamen y alcance exacto pendientes .-> S[Sesión protegida]
  S -. binding, localización, failsafe y autorización .-> T[Ensayo corto]
  T -. telemetría y parada medidas .-> V[Resultado operativo verificable]
```

## Conexión Hermes alternativa comprobada

`tools/hermes_supervisor_probe.py` usa el cliente **real instalado** de Hermes,
su descubrimiento/registro y llamada MCP, contra `multiagent.mcp_planning_server`
por stdio. El runtime administrado reside bajo `~/.hermes/installs/.../environments/.../venv`;
no utiliza un supuesto `.venv` dentro del checkout Hermes. Se reutiliza sin instalar
ni actualizar paquetes y sin ejecutar el bootstrap de reparación/actualización.

La configuración vive en memoria; `HERMES_HOME` es temporal. No se leen credenciales
ni se modifica el perfil habitual. El filtro registra solo `plan_multiagent_mission`;
las utilidades de recursos/prompts y sampling están desactivados para esta prueba.

```bash
.venv/bin/python -m tools.hermes_supervisor_probe --hermes-root /home/joelm/.hermes/hermes-agent --hermes-python /home/joelm/.hermes/installs/9498c54f9c80956b/environments/c1e2bfd686f341a5926f0cd4fdd87b86/venv/bin/python --out /tmp/hermes-supervisor-new.json
```

Los paths corresponden a la instalación inspeccionada y deben comprobarse tras una
actualización de Hermes. La prueba falla si el registro contiene otras herramientas.

Resultados: petición válida → `PROPOSED_PENDING_AUTHORIZATION`; petición insegura →
`REFUSED_UNSAFE`; petición incompleta → `NEEDS_CLARIFICATION`. Cero llamadas LLM,
cero comandos, autorización operativa sin conceder y shutdown completo del cliente.
Esto acredita la integración del cliente MCP en un proceso aislado, no una sesión
conversacional del perfil habitual ni una elección de herramienta por un LLM.

## Validación y conservación

- 144 tests de diagnóstico, Rover Agent, hito offline y fronteras de cierre: superados.
- 160 tests de canal temporal, QGC y supervisor MCP: superados.
- Tres casos con el cliente Hermes real: resultados esperados y cierre completo.
- Cinco repeticiones del test temporal original: superadas; intermitencia no resuelta.
- Los hashes del código y tests del primer hito coinciden con su manifiesto, y el
  `SHA256SUMS` de sus evidencias verifica completo. Se amplía el Rover Agent con una
  función de feedback sin modificar el cuerpo previo de planificación.

No se repitió la suite general completa en esta entrega. Se conserva el fallo
anterior y no se afirma que todas las pruebas del proyecto estén libres de
intermitencias. Los resultados detallados figuran en
`evaluation/rover_readiness_2026_11_19/tests.json`. No hay commits, pushes, merges,
paquetes nuevos ni cambios de identidad Git. Las políticas, scripts protegidos y
el test temporal permanecen sin cambios.
