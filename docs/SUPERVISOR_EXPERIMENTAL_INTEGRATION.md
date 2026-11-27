# Integración experimental del supervisor

Implementada en `feature/tfg-functional-integration`, creada desde el HEAD verificado de la unificada
`cc6cd73a01e8dfb92386e4e69876cc2fa377a058`. Los seis commits del piloto se incorporaron por cherry-pick sin
conflictos. Esta rama no modifica los otros checkouts, SafeFlight ni las evidencias históricas. No se ha hecho
push ni merge. El informe ejecutado está en `evaluation/functional_integration_20261127/REPORT.md`.

## Componentes e interfaces

Se reutilizan `Supervisor`, sus grafos LangGraph y validadores, `Tracer`, el exportador
`observability.opik_export`, el servidor MCP principal, el coordinador `multi_vehicle` y el visor web existente.
El piloto `experiments/agent_sandbox/pilot` sigue siendo reutilizable y opcional.

```mermaid
flowchart LR
  MCP[Servidor MCP principal] --> S[Supervisor LangGraph]
  CLI[CLI plan] --> S
  S --> P[Planes y manifiesto verificados]
  P --> V[Validadores principales existentes]
  P --> F{Análisis experimental activado}
  F --> A[Adaptador consultivo]
  A --> L[Worker local Landlock y seccomp]
  A -. acreditación independiente pendiente .-> O[SDK OpenSandbox opcional]
  L --> E[Respuesta y hashes de evidencia]
  O --> E
  S --> T[Tracer existente]
  E --> T
  T --> J[Eventos locales correlacionados]
  T --> K[Payload Opik local]
  K -. envío explícito y puerta de exportación .-> R[Destino Opik]
  P --> M[Coordinador multivehículo existente]
  M --> D[Adaptadores deterministas]
  M --> T
  M --> W[Informe y visor web]
```

El análisis se realiza después de la planificación principal y tiene cinco resultados: `VALIDATED`,
`REJECTED`, `TOOL_ERROR`, `TIMEOUT`, `SANDBOX_UNAVAILABLE`. `DISABLED` indica únicamente que no se ha solicitado
el componente; no significa una validación. El adaptador comprueba el hash de entrada, el esquema/estado y el
hash canónico de la respuesta. Guarda una copia exacta del plan, `response.json` y una envoltura de correlación
`evidence.json`. El hash de la respuesta serializada y el hash canónico del cuerpo tienen ámbitos distintos.

Todos los resultados del análisis llevan `authorized_for_execution=false` y `advisory=true`. No crean
aprobaciones ni sustituyen las validaciones principales. Un fallo experimental deja el estado principal de
planificación intacto. El operador debe revisar los resultados contradictorios; esta primera integración no
impone una nueva política de ejecución. No se modifica el despacho físico protegido.

Los límites se traducen desde el registro declarado del supervisor y el escenario del rover; no se deducen
del plan que se pretende comprobar. El adaptador MCP y el coordinador reutilizan los límites aéreos del
registro persistido. El análisis de la planificación usa además los límites específicos del rover. La batería
del contexto es una declaración, no una lectura de telemetría. El piloto no verifica todos los criterios del
supervisor: por ejemplo, no sustituye las comprobaciones de separación entre vehículos o de longitud de cada
tramo terrestre. No se presenta como certificación de seguridad.

## Instalación limpia y dependencias opcionales

En la raíz de este checkout:

```bash
python3 -m venv .venv
.venv/bin/pip install -r experiments/agent_sandbox/requirements-integration.lock
.venv/bin/pip check
```

El lock integrado se generó desde una instalación nueva en Python 3.12/Linux y contiene las versiones
instaladas y probadas, incluido MCP 2.3.0, OpenSandbox SDK 1.2.1, pymavlink 2.4.49 y pytest 9.1.1. No añade SDK,
pymavlink ni servicios externos a `requirements.txt`. El lock anterior del piloto permanece como instalación
independiente: fija pytest 8.3.5 y no debe combinarse con las constraints de la unificada, que fijan 9.1.1.

El supervisor con el flag apagado no importa el SDK OpenSandbox ni pymavlink. El backend local necesita Linux,
Landlock compatible y libseccomp; si no puede aplicar las restricciones devuelve `SANDBOX_UNAVAILABLE`.
No se ha validado este backend en Windows, Android o macOS.

## Activación y demo real por MCP

Apagado por defecto en `Supervisor`, CLI y MCP. Ejemplo de planificación consultiva:

```bash
.venv/bin/python -m multiagent.supervisor plan \
  --scenario multiagent/fixtures/supervisor/gazebo_joint_demo.scenario.json \
  --out /tmp/tfg-plan-analysis-demo \
  --text 'Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el rover visita tres puntos terrestres a 0,1 m/s como máximo, con tramos de 1 m como máximo, sin volver al origen.' \
  --experimental-analysis --analysis-backend local
```

Para MCP: `TFG_PLAN_ANALYSIS=1`, backend `TFG_PLAN_ANALYSIS_BACKEND=local|opensandbox` y timeout acotado
`TFG_PLAN_ANALYSIS_TIMEOUT_S` (0,05–10 s). Se mantiene el requisito del servidor de usar
`TFG_SUPERVISOR_OUT` privado (0700), absoluto y fuera del repositorio. Solo con el flag se anuncia
`supervisor_analyze_plan(mission_id, vehicle_id)`: lee exclusivamente un plan del manifiesto revalidado,
sin aceptar rutas o comandos arbitrarios. `hermes_profile_entry(..., experimental_analysis=True)` también
incluye esta herramienta en el filtro del perfil. No se cambió ningún perfil instalado.

Demo reproducible, usando un directorio de salida nuevo:

```bash
.venv/bin/python -m experiments.agent_sandbox.pilot.integration_demo --out /tmp/tfg-mcp-demo-new
```

El script establece stdio real con el servidor principal, llama a `supervisor_plan_mission`,
`supervisor_analyze_plan` y `supervisor_get_manifest`, comprueba los tres análisis y copia evidencia acotada.
No llama a modelos, vehículos o servicios remotos. La salida identifica expresamente el worker local y la
simulación. Las rutas temporales originales permanecen en la evidencia como procedencia de la llamada.

## Observabilidad

Cada span existente registra inicio, final UTC y duración medida con `perf_counter`. Se conservan el modelo y
proveedor declarados cuando existen. Las validaciones de planes y los análisis incluyen vehículo y hash. El
coordinador añade dependencias, aprobación aceptada/rechazada, ejecución, error, liberación y resultado. Los
MCP registran nombre, hash de argumentos, misión, run y latencia sin guardar los valores de los argumentos.
Las llamadas MCP tienen su propio run cuando no reciben el de planificación; `mission_id` las une a la misión.

`events.jsonl` deriva exclusivamente de spans ejecutados en esta sesión, ordenados por sus tiempos registrados.
No reconstruye decisiones históricas ausentes. La secuencia y la cadena SHA-256 permiten detectar cambios y
reordenaciones. `events-integrity.json` preserva número de eventos, hash final y hash del archivo. No es una
firma: quien pueda reescribir también el ancla puede rehacer la cadena; detectar truncado final requiere
conservar el ancla de forma independiente.

La redacción reutiliza `multiagent.tracing.redact`, elimina claves/valores con patrones de secretos y limita
profundidad y tamaño. No es un clasificador universal de información privada: revisar antes de exportar.
El exportador Opik existente conserva sus controles de procedencia y destino. Exportación local:

```bash
.venv/bin/python -m multiagent.supervisor.observability \
  --trace /ruta/mision/trace/trace.jsonl --out /tmp/tfg-opik-local-new
```

El envío exige `--send`, `--endpoint`, `--workspace`, la clave esperada por el exportador y, cuando proceda,
las autorizaciones explícitas de procedencia sintética/desconocida. No se ha realizado ningún envío a Opik ni
se ha probado su almacenamiento remoto. Un destino configurado sin `--send` no transmite datos.

## Coordinación, visor y cancelaciones

`run-sim --experimental-analysis` analiza los tres planes individualmente. Las aprobaciones siguen vinculadas
a misión, vehículo, hash y execution ID. La evidencia de análisis nunca sustituye una aprobación. Se conservan
los drones independientes y la dependencia del rover respecto de todos ellos. Un error de un adaptador se
registra, se intenta cerrar su sesión y no libera dependencias. Un cierre no confirmado conserva
`CLOSE_UNVERIFIED`.

La cancelación es cooperativa: el coordinador consulta un `threading.Event` entre vehículos, y el adaptador
determinista lo comprueba entre pasos y muestras. Conserva trazas parciales, cierra sesiones y permite una
recuperación con un ID y aprobaciones nuevos. No se ha añadido un aborto físico remoto. La protección de
reutilización de execution ID del coordinador es local al proceso; para un adaptador real siguen pendientes
recibos persistentes y acreditación del ejecutor, además de las puertas existentes.

El informe conjunto incluye dependencias, estado individual, duración simulada, tiempo real del adaptador,
distancia, muestras y estado del análisis. El visor existente presenta duración/recorrido y análisis aislado.
`COMPLETED_SIMULATED_ADAPTERS` se conserva como máximo de los adaptadores deterministas; no hay una ejecución
conjunta real de tres vehículos.

## Evaluación reproducible

```bash
.venv/bin/python -m experiments.agent_sandbox.pilot.integration_eval \
  --out /tmp/tfg-evaluation-new --repetitions 5
.venv/bin/python -m experiments.agent_sandbox.pilot.verify_integration --root /tmp/tfg-evaluation-new
```

A/B invocan el supervisor real con tres peticiones versionadas: válida, insegura e insuficiente. B activa el
worker consultivo. C compara directamente el mismo validador con su ejecución aislada: ocho mutaciones
adversariales, un caso válido y un timeout inyectado solo en el proceso aislado. Las solicitudes y respuestas
se conservan con hashes. No es una comparación entre dos verificadores independientes. D usa el coordinador
existente en cinco condiciones: nominal, fallo, hash incorrecto, cancelación y excepción del adaptador.

Se generan `dataset.json`, `results.json`, `results.csv`, `stages.csv`, `multi_vehicle.json` y `SUMMARY.md`.
`by_case` separa latencias comparables: una mediana global que mezcla rechazos tempranos y misiones válidas no
mide por sí sola el coste del aislamiento. El orden fijo A antes de B, cachés, concurrencia del host y cinco
repeticiones limitan las conclusiones. CPU/RSS del worker provienen de wait4; el pico RSS del padre es una
marca máxima acumulada, no memoria atribuible a cada ensayo. No se ha medido energía o coste de inferencia.

## Telemetría científica y PlotJuggler

`pilot.flight_metrics` reutiliza `telemetry_csv`, admite JSONL y `.tlog` locales con hash esperado. El parser de
TLOG no admite endpoints. Guarda reloj/origen y filtros temporales explícitos, un CSV por señal sin
interpolación, intervalos/frecuencia observados, trayectoria y un `metrics.json` consumible por la web.
Los monitores de batería están separados por ID; corriente en A, voltaje en V y tiempo restante en s, sin
convertir valores inválidos en medidas. La telemetría del rover no contiene batería.

Ejemplo (sustituir ruta y hash por los de una evidencia verificada):

```bash
.venv/bin/python -m experiments.agent_sandbox.pilot.flight_metrics \
  --source /ruta/original/mav.tlog --tlog --expected-sha SHA256 \
  --out /tmp/copter-export-new --mission-id recorded-flight --vehicle-id copter_01 \
  --kind RECORDED_ARDUCOPTER_SITL --start-offset-s 1360 --end-offset-s 1420
```

Los tiempos del TLOG son los timestamps registrados por MAVProxy. El filtrado SYSID/component no puede
identificar emisores suplantados con el mismo ID; el incidente P1–P4 documenta emisores ajenos anteriores al
intervalo exportado. Los destinos GUIDED observados se exportan como setpoints, no como un plan QGC inventado.
El error calculado es distancia horizontal al punto observado más próximo, no certifica llegada ni orden.
Las posiciones de odometría mantienen su marco; no se inventa una transformación al marco geográfico.

El controlador histórico del rover ofrece métricas propias de llegada y distancia, preservadas con su hash
como contexto independiente. El tramo del Copter P1–P4 termina armado: trayectoria completada y misión no
completada. Los CSV multivehículo proceden de los adaptadores de 1 Hz y están etiquetados `SIMULATED_ADAPTER`.
No se comparan errores de seguimiento físico con una reproducción cinemática ideal.

## OpenSandbox real y Gazebo

La investigación local encontró namespaces de usuario/red disponibles, pero no `dockerd`, `rootlesskit`,
`slirp4netns` o Podman propios. El daemon Docker visible es compartido y se dejó intacto. No se lanzó un
runtime OpenSandbox. Las pruebas del SDK usan dobles/HTTP local simulado y no se cuentan como runtime real.

El backend `opensandbox` está preparado para inyectar programáticamente un `Deployment` explícitamente
habilitado después de acreditarlo. La referencia SHA de aislamiento es una referencia, no una atestación.
Faltan daemon independiente, imagen fijada por digest, denegación de red comprobada, límites de disco y
recursos comprobados, ausencia de montajes sensibles/hardware/sockets, y pruebas auténticas de timeout y
limpieza. No existe una comparación temporal válida local/OpenSandbox real.

Para Gazebo, `gazebo.preflight` genera una matriz offline de 1→2→3 vehículos y comprueba identidades primarias.
Reutiliza flags ya presentes: `gui:=false`, `rviz:=false`, `iris_variant:=iris_no_camera`,
`bridge_variant:=reduced`, `drone_count:=1|2`. El lanzamiento de dos drones no incorpora el rover; el
rover-only crea su propio mundo y agente. No se deben ejecutar ambos lanzamientos sin componer previamente
un único servidor Gazebo y un único agente DDS. Los mundos SDF instalados no están versionados aquí y no se
inspeccionó un contenedor ajeno para suplirlos.

`gazebo.perf_probe` solo lee `/proc` de PIDs explícitos del mismo usuario. No descubre ni detiene procesos.
Con JSONL de estadísticas Gazebo que contengan `real_time`, `sim_time` y `paused`, calcula RTF por intervalos;
sin esas estadísticas deja RTF en null. Ejemplo de medición pasiva, tras preparar un experimento propio:

```bash
.venv/bin/python -m experiments.agent_sandbox.gazebo.perf_probe \
  --pid PID_EXPLICITO --out /tmp/gazebo-perf-new --duration-s 60 --stats-jsonl /ruta/stats.jsonl
```

La captura de estadísticas del Gazebo instalado queda pendiente de verificar con su versión real. La matriz
propone 20 s de calentamiento, 60 s de medición y tres repeticiones por perfil, sin comandos de vuelo.
RTF≈0,24 y el objetivo ≥0,5 son antecedentes declarados, no medidas nuevas. Siguen pendientes rendimiento,
identidades/puertos FDM/RC/DDS efectivos, GCS failsafe, control de velocidad y ejecución conjunta real.

## Integración propuesta

Revisar los commits incrementales sobre la rama unificada, manteniendo el flag apagado. Las firmas previas
siguen siendo compatibles y el conjunto de herramientas MCP por defecto se conserva. Resolver por revisión
cualquier cambio posterior de la unificada en `graph.py`, `multi_vehicle.py`, `mcp_server.py`, `tracing.py` y el
visor. No se cambió el esquema del manifiesto ni los hashes de revisión históricos. Las evidencias del nuevo
sprint son artefactos acotados; las fuentes originales grandes permanecen fuera de Git.
