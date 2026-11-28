# Evaluación reproducible de estrategias agénticas

Este incremento vive en `feature/agent-strategy-evaluation`, separado de la integración operativa. Solo añade experimentos, tests y evidencias; conserva los planificadores heurísticos, validadores y contratos de autorización. La híbrida es una opción del experimento, sin activación en el supervisor operativo ni en el visor.

El informe académico y los datos están en `evaluation/agent_strategy_20261128/REPORT.md`. El protocolo y las expectativas se comprometieron antes de las inferencias nuevas: `9c0c35b18`. Código de ejecución del bloque principal: `cf4c77192`. El análisis posterior y el suplemento de fallo de rover tienen versiones posteriores explícitas.

## Reproducir el análisis sin llamadas de red

Desde la raíz del repositorio, usando Python 3.12 y el entorno de desarrollo verificado:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt -c constraints-verified.txt
.venv/bin/python -m pip install matplotlib==3.10.7 numpy==2.5.5
RESULTS_ROOT=$(mktemp -d /tmp/agent-strategy.XXXXXX)
mkdir -p "$RESULTS_ROOT/historical"
tar -xzf evaluation/agent_strategy_20261128/sources/historical-trials.tar.gz -C "$RESULTS_ROOT/historical"
tar -xzf evaluation/agent_strategy_20261128/sources/new-run.tar.gz -C "$RESULTS_ROOT"
.venv/bin/python -m experiments.agent_strategy.analyze \
  --run "$RESULTS_ROOT/run" --existing "$RESULTS_ROOT/historical" \
  --out "$RESULTS_ROOT/analysis"
```

`environment-freeze.txt` conserva las versiones efectivamente usadas. Las tablas JSON/CSV y los valores dibujados se regeneran de las trazas; los PNG/PDF pueden diferir en metadatos o renderizado entre entornos. `case-review.csv` ofrece entrada, criterio, expectativa, resultado y discrepancia por caso y estrategia. La referencia completa incluye escenarios y contratos.

Comprobar los sellos, sin reescribir archivos:

```bash
(cd evaluation/agent_strategy_20261128 && sha256sum -c SHA256SUMS)
(cd evaluation/generative_planning_20261128 && sha256sum -c SHA256SUMS)
```

Los archivos tar suministrados son datos del experimento, no paquetes ejecutables. `historical-review` verifica los índices de los 72 bundles originales y vincula las propuestas a sus llamadas mediante identificadores y hashes. Los controles sintéticos nunca se cuentan como respuestas reales. La reproducción por lectura no vuelve a inferir respuestas ni genera telemetría.

## Ejecutar otro bloque offline

Sin proveedor, C/D quedan NOT_RUN para las misiones; los controles sintéticos siguen disponibles:

```bash
.venv/bin/python -m experiments.agent_strategy.evaluate \
  --out "$RESULTS_ROOT/new-offline" --existing "$RESULTS_ROOT/historical" --live-cap 0
.venv/bin/python -m experiments.agent_strategy.fault_controls \
  --out "$RESULTS_ROOT/partial-rover-fault"
```

La falta de proveedor y el límite de llamadas no se puntúan como fallos de calidad del modelo. La híbrida conserva el plan heurístico incompleto si no puede consultar; el comprobador externo lo marca INCOMPLETE_PLAN. No se presenta como misión preparada correctamente.

Para un nuevo experimento de inferencia auténtica, optativo, el servidor local debe estar ya disponible y servir el modelo documentado. No se arranca ni instala ningún servidor:

```bash
.venv/bin/python -m experiments.agent_strategy.evaluate \
  --out "$RESULTS_ROOT/new-real-inference" --existing "$RESULTS_ROOT/historical" \
  --provider ollama --model qwen3-4b-instruct-64k:latest --live-cap 96
```

El comando realiza planificación sobre escenarios sintéticos, sin ejecución, concesiones ni MAVLink. El ledger de presupuesto es de un solo escritor; no lanzar procesos concurrentes contra el mismo directorio. Se guarda el código, configuración, orden, misiones, respuestas completas y métricas. La reutilización exige coincidencia de solicitud, escenario y código de planificación; un cambio de esos módulos invalida la reutilización y requiere revisar el diseño. Un tag mutable del modelo no garantiza el mismo digest: comprobarlo antes de repetir y registrar cualquier diferencia.

## Revocación persistente y controles

La evidencia `revocation-proof/proof.json` usa el mecanismo existente, una concesión TEST_FIXTURE y un ledger nuevo aislado. Revalida la negativa en un proceso nuevo. No acredita autorización REAL_SITL. Para repetirla sin red:

```bash
.venv/bin/python -m experiments.generative_planning.revocation_demo \
  --previous "$RESULTS_ROOT/historical/trials/nominal-D-0" \
  --revised evaluation/agent_strategy_20261128/revocation-source \
  --out "$RESULTS_ROOT/revocation-check"
.venv/bin/python -m pytest tests/test_agent_strategy.py -q
```

Las pruebas de integración ejecutadas constan en `tests-summary.json`; los comandos completos están en `test-commands.txt`. No habilitar los flags de inferencia remota o sesiones completas para reproducir esta evaluación offline.

## Incorporación y rollback

Incorporar en orden el protocolo, el ejecutor experimental, el análisis y controles, y finalmente el paquete de resultados. No hay dependencia de cambios del visor o del ejecutor SITL. Revisar posibles colisiones si otra rama añade `experiments/agent_strategy`, `tests/test_agent_strategy.py` o los documentos homónimos. Tras cada incremento: tests focalizados; tras el conjunto: tests de supervisor, preparación, autorización y pruebas offline del adaptador. Verificar ambos SHA256SUMS y comparar los hashes de `preservation.json` con la base.

El rollback consiste en revertir los commits del incremento en orden inverso, preservando o archivando antes el paquete de evidencia y sus hashes. No necesita revertir políticas, autorizaciones o cambios de runtime, porque no existen en este incremento. La rama se entrega con commits locales, sin incorporación a otras ramas.
