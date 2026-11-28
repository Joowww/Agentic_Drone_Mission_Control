# Adaptación de misión a eventos de ejecución

Incremento offline desde `0ba44ba5e0e9025bd65f3f0c6e12451925801055`, en `feature/mission-event-adaptation`. Reutiliza `Supervisor.plan`, `DroneAgent`, `RoverAgent`, `check_dependencies`, los validadores de dominio/archivo, el contrato de finalización y la supersesión del ejecutor. No ofrece ninguna función de ejecución ni aprobación operativa.

## Flujo

1. Recibir un archivo `ExecutionEvent`: misión, manifiesto, ejecución, secuencia y observaciones por vehículo con tarea, hash de plan y tiempo.
2. Verificar identidad, versión, integridad, secuencia, tipos, claves JSON únicas y antigüedad máxima de 30 s en el reloj correspondiente.
3. Clasificar únicamente campos presentes: indisponibilidad explícita, enlace desconectado explícito, batería en/bajo reserva, fallo de tarea y error de waypoint cuando existe tolerancia explícita.
4. Comprobar finalización con el contrato existente; un estado COMPLETED aislado no retira objetivos. Las dependencias del rover se evalúan por tarea y evidencia, sin convertir el último waypoint en finalización.
5. Si hay pérdida de comunicación o estado activo inseguro, solicitar intervención. Si falta batería/observación actual de un receptor, detener preparación. Para generar planes desde el inicio declarado se exige posición de inicio declarada observada, vehículo en tierra y desarmado, y tarea no iniciada o finalizada con evidencia. No se calcula una ruta desde la posición supuesta de un vehículo en vuelo.
6. Extraer objetivos pendientes. El supervisor genera tareas para los especialistas existentes con disponibilidad y batería observadas. Las restricciones previas se conservan o estrechan. Las rutas candidatas se pasan por separado de la telemetría.
7. Comprobar cobertura residual y dependencias entre las tareas reasignadas, además de las validaciones existentes. Generar misión, archivos y manifiesto nuevos, sin aprobaciones.
8. Persistir CANDIDATE_READY, aplicar `multi_vehicle.supersede` en `session/offline-runs` y registrar versión y linaje. Tras una interrupción, recuperar sin repetir la inferencia. Si la interrupción ocurrió antes de la candidata validada, requerir intervención.

`NEW_VERSION_PENDING_REVIEW` expresa una preparación que necesita revisión y nuevas aprobaciones. No equivale a READY_TO_EXECUTE, COMPLETED ni autorización REAL_SITL.

## Procedencia y límites

- SYNTHETIC identifica observaciones declaradas para estos casos, incluidos los pasos de contrato simulado.
- REPLAY necesita `replay_at` explícito; conserva `origin_kind` y el hash del archivo original. Nunca se presenta como observación actual. El test de replay usa origen sintético, sin atribuirle un vuelo histórico.
- REAL requiere origen REAL_SITL coherente. La etiqueta y el hash no acreditan al observador. Este módulo offline responde con intervención y no admite una preparación operativa a partir de esa etiqueta.

La finalización real de Copter exige el lector de evidencia confiable existente y LAND/RTL, aterrizaje y DISARM según contrato. Este incremento no acredita un nuevo lector vivo ni confirma finalización real de rover. Si no dispone de ese contrato verificable, exige intervención. Las comprobaciones nuevas no modifican las políticas operativas.

SQLite con sincronización FULL conserva estado, intentos y diario encadenado. Un bloqueo POSIX evita escritores simultáneos; requiere Linux/WSL. La recuperación se prueba entre procesos, incluso tras persistir una candidata y terminar abruptamente un worker propio con `os._exit` sin cerrar SQLite. No es una certificación frente a pérdida de alimentación, borrado del ledger o un propietario malicioso que reescriba todos los archivos. El escenario y candidata quedan vinculados mediante hashes en las sesiones actuales.

El ledger del ejecutor está aislado en cada sesión offline. No se revocan autorizaciones operativas reales ni se ofrece un segundo mecanismo de autorización. Para integrar este ciclo con un ejecutor vivo harían falta un observador acreditado, un handoff seguro verificado, integración explícita con su runs root y revisión/nuevas aprobaciones con el contrato vigente. Nada de ello se activa aquí.

## API mínima

```python
from multiagent.supervisor.mission_adaptation import MissionAdaptation

cycle = MissionAdaptation.create(
    '/tmp/new-adaptation-session', mission_dir, scenario_path,
    execution_id=execution_id, strategy='HIERARCHICAL',
)
result = cycle.process(observation_json)
cycle.close()

cycle = MissionAdaptation('/tmp/new-adaptation-session')
recovery = cycle.recover()  # no repite planificación, inferencia ni ejecución
cycle.close()
```

La entrada debe pertenecer a la misión/ejecución registradas. Un duplicado idéntico devuelve la decisión persistida; un ID con contenido distinto se rechaza. No se permite procesar un evento nuevo mientras haya recuperación pendiente. Tras crear otra versión, una observación del manifiesto anterior queda obsoleta para el ciclo.

`LLM_REPAIR` requiere una `inference_factory` explícita. Reutiliza `PlanningInference` y sus límites, esquemas y validadores. `SELECTIVE_HYBRID` usa primero heurísticas y solo permite consulta ante una tarea terrestre solicitada que falte en un plan generado; no consulta para sortear una inviabilidad o rechazo. Los nuevos eventos estructurados de la referencia no necesitan esa consulta. No hay fallback de un proveedor averiado a otro proveedor oculto.

El único cambio al módulo de inferencia anterior es guardar una copia profunda del prompt por intento. Los mensajes de corrección posteriores no cambian el prompt ya registrado ni su hash. Los tests cubren fallos JSON y timeouts con cero y un reintento. No se reescriben respuestas o hashes históricos.

## Demo sin red ni simuladores

Desde la raíz del repositorio, con Python 3.12:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt -c constraints-verified.txt
.venv/bin/python -m experiments.mission_adaptation.demo --out /tmp/new-adaptation-demo
.venv/bin/python -m pytest tests/test_mission_adaptation.py tests/test_planning_inference.py -q
```

Sin `--provider`, los consumidores LLM usan fixtures sintéticos explícitos. Esto comprueba el protocolo y los fallos, no la calidad de un modelo real. La heurística y la híbrida no realizan inferencia en estos casos. Los eventos de ejecución también son sintéticos. El caso positivo ya incluye una tarea de dron terminada mediante el contrato simulado; se replanifican solo sus objetivos restantes después de esa ejecución simulada, y el rover conserva sus visitas.

El caso `supervisor_recovery` interrumpe después de CANDIDATE_READY y recupera en un intérprete nuevo. Las aprobaciones TEST_FIXTURE anteriores se rechazan por MANIFEST_SUPERSEDED, incluidas las de vehículos cuyo plan mantiene sus bytes. Todos los fixtures se rechazan como REAL_SITL. No se aprueba la versión nueva.

Inferencia auténtica optativa usando exclusivamente un servidor local ya disponible:

```bash
.venv/bin/python -m experiments.mission_adaptation.demo \
  --out /tmp/new-adaptation-real --provider ollama \
  --model qwen3-4b-instruct-64k:latest --timeout 30
```

No inicia servidores ni instala modelos. El límite del experimento es 24 intentos HTTP, sin reintentos; `--already-reserved` contabiliza intentos previos si se hace un seguimiento dentro del mismo experimento. Las llamadas solo proponen planes. Se preservan errores y resultados negativos.

## Evidencias y análisis sin inferencia

El informe está en `evaluation/mission_adaptation_20261128/REPORT.md`. Los archivos fuente comprimidos conservan cada cohorte y sus SQLite, observaciones, respuestas, planes, manifiestos, mensajes por agente y decisiones; el informe distingue los controles iniciales, timeouts reales, seguimiento, bloque de 30 s y controles finales.

```bash
(cd evaluation/mission_adaptation_20261128 && sha256sum -c SHA256SUMS)
RESULTS_ROOT=$(mktemp -d /tmp/adaptation-analysis.XXXXXX)
tar -xzf evaluation/mission_adaptation_20261128/sources/experiment.tar.gz -C "$RESULTS_ROOT"
.venv/bin/python -m pip install matplotlib==3.10.7 numpy==2.5.5
.venv/bin/python -m experiments.mission_adaptation.analyze \
  --root "$RESULTS_ROOT/experiment" --out "$RESULTS_ROOT/analysis"
```

El análisis lee las evidencias; no vuelve a consultar ni a ejecutar. Las sesiones archivadas tienen el código y hashes de su cohorte; no se migran ni actualizan retroactivamente para incorporar comprobaciones añadidas después. Para una nueva sesión usar el código actual y directorios nuevos. Las muestras reservadas de lenguaje de otros experimentos no se cargan ni se usan para ajustar decisiones.

## Incorporación y rollback

Incorporar en el orden de `increment-commits.json`, revisando el cambio acotado a `planning_inference.py` si esa zona también cambió en otra rama. El resto son archivos nuevos. Ejecutar los tests de adaptación/inferencia y después los de supervisor, preparación, autorización, compatibilidad y visor. Comprobar los SHA256SUMS anteriores y el nuevo; mantener el tag baseline y la política pasiva False.

No es necesaria una migración de autorizaciones operativas. Para rollback, guardar primero las evidencias y revertir los commits en orden inverso; las sesiones offline se conservan para análisis. No aplicar automáticamente estos cambios a otra rama ni a una sesión viva.
