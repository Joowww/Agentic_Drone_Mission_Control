# Demostración reproducible de integración experimental

La rama `staging/tfg-experimental-integration` parte del HEAD real
`cc6cd73a01e8dfb92386e4e69876cc2fa377a058` de la unificada. Incorpora los 17 commits
experimentales hasta `1c3e619ac9640fbfd4c697e7124f96b93222c170` y los incrementos
funcionales del sprint. No se ha modificado la rama unificada ni la rama fuente.

## Instalación y demo desde un checkout limpio

Entorno verificado: Linux, Python 3.12. El entorno científico es opcional para
el proyecto principal; no arranca servicios externos.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r experiments/agent_sandbox/requirements-science.lock
.venv/bin/python -m multiagent.supervisor.pipeline_demo --out /tmp/tfg-demo-nuevo --evaluate
TFG_PIPELINE_ROOT=/tmp .venv/bin/python -m webapp.server --port 8876
```

Abrir `http://127.0.0.1:8876/experiments.html?run=tfg-demo-nuevo`. El directorio de
salida debe ser nuevo. El visor solo atiende lectura y verifica los hashes del
informe y de los artefactos servidos. No confirma autenticidad del emisor.

Resultado nominal: `COMPLETED_SIMULATED_ADAPTERS`, tres vehículos y cinco llamadas
MCP registradas (planificación, tres análisis y manifiesto). La planificación
utiliza el grafo real LangGraph con interpretación determinista declarada:
**no es una inferencia nueva de Hermes ni de un LLM remoto**. Los análisis ejecutan
workers locales restringidos reales. La autorización pasa por el mecanismo
existente con source TEST_FIXTURE y sesión ligada al run; nunca es autorización
operacional de SafeFlight. El backend es el coordinador existente con adaptadores
cinemáticos, sin conexión MAVLink. Opik se exporta localmente, sin envío remoto.

Los identificadores nativos de planificación y análisis se conservan en
`correlation`; el run raíz no reemplaza ni inventa esos identificadores.
`pipeline.json` conserva solicitud, etapas, estado, causa y snapshot SHA-256 del
código. `mission/` contiene planes y análisis; `runs/` conserva eventos y trazas;
`fleet/` contiene mensajes del contrato de lectura, bindings y auditoría;
`telemetry/` contiene CSV compatibles con PlotJuggler. No se fabrica batería.
`artifacts.json` vincula los archivos exportados por SHA-256. No es una firma.

## Rechazos y fallos controlados

```bash
.venv/bin/python -m multiagent.supervisor.pipeline_demo --out /tmp/tfg-error-mcp-nuevo --fault tool-error
.venv/bin/python -m multiagent.supervisor.pipeline_demo --out /tmp/tfg-plan-alterado-nuevo --fault tampered-plan
.venv/bin/python -m multiagent.supervisor.pipeline_demo --out /tmp/tfg-caducada-nuevo --fault expired-approval
.venv/bin/python -m multiagent.supervisor.pipeline_demo --out /tmp/tfg-enlace-nuevo --fault link-drone_01
.venv/bin/python -m multiagent.supervisor.pipeline_demo --out /tmp/tfg-cancelacion-nueva --fault partial-cancel
.venv/bin/python -m multiagent.supervisor.pipeline_demo --out /tmp/tfg-cierre-nuevo --fault close-leak
```

Los primeros tres devuelven BLOCKED y exit 2 en la etapa exacta, sin ejecutar.
La pérdida individual devuelve FAILED, identifica la causa y bloquea al rover
si falla un dron. La cancelación parcial devuelve INCOMPLETE. Un cierre sin
confirmar devuelve CLOSE_UNVERIFIED e identifica al vehículo, aunque se haya
completado su recorrido. El rover no se libera con esa dependencia pendiente.
También existen `link-drone_02`, `link-rover_01`, `timeout-open` y `reused-approval`.
Este último completa la primera ejecución válida y registra el rechazo del
segundo intento; por eso el resultado de la primera ejecución sigue siendo exitoso.

`--backend real-sitl` devuelve BLOCKED en backend_admission: esta CLI no tiene
una sesión SITL acreditada. No se debe sustituir la etiqueta del backend para
obtener un estado COMPLETED. Los timeouts son cooperativos para los adaptadores
admitidos; no constituyen aislamiento/preempción de plugins arbitrarios.

## Capas que deben explicarse en la demostración

1. Estructura del archivo: comandos, tipos, unidades y formato.
2. Restricciones y contrato: límites de la misión y terminal requerido.
3. Autorización: identidad, hash, sesión, vigencia y uso único; validación no concede autoridad.
4. Ejecución observada: eventos y muestras del backend identificado.
5. Finalización: evidencia ordenada LAND/RTL, aterrizaje y DISARM cuando el contrato lo exige; alcanzar el último waypoint no basta.

Las evidencias históricas son fuentes independientes: rover f47a70d4 completado,
P1–P4 interrumpido sin LAND/DISARM y vuelo automático terminado con LAND/DISARM.
Sus cuatro dossiers anteriores permanecen en `evaluation/consolidation_20261127/lineage`.
Las referencias de análisis posterior no se convierten en validaciones previas.
Las tablas y seis figuras históricas se conservan en `evaluation/consolidation_20261127/science`.
No se mezclan tiempos de modelo, ventana GPS y resumen de harness para inferir
mejoras de rendimiento o errores de seguimiento físicos.

## Evaluación ampliada

```bash
.venv/bin/python -m experiments.fleet_evaluation.evaluate --out /tmp/tfg-referencia-nueva --repetitions 3
```

56 casos únicos, 166 ensayos y cinco categorías separadas. Las etiquetas y sus
justificaciones se fijan antes de invocar al sistema evaluado. Hay 33 entradas
JSON selladas más escenarios explícitos de transporte y fallos reales acotados
de herramientas. `case-review.csv` permite revisar entrada por hash, expectativa,
causa, resultado y discrepancia. Todas las expectativas son objetivas **dada la
política declarada**; la selección de política y etiquetas sigue pendiente de
revisión humana/externa. No se presentan como revisión académica independiente.

Los FP/FN y las clases positivas se calculan por categoría y caso único. Los
reintentos no aumentan n. Los duplicados idempotentes y los resultados de fallo
de herramienta no se cuentan como negativos verdaderos. Los intervalos Wilson
al 95 % son descriptivos: el muestreo intencional impide extrapolar a una población
operacional. Las latencias de distintas categorías corresponden a operaciones
diferentes; su gráfico describe cargas y no establece un ranking comparable ni
un efecto causal del aislamiento. El baseline anterior permanece intacto.

## OpenSandbox y límites de integración

La preparación reproducible se conserva en
`evaluation/staging_sprint_20261127/runtime`. El runtime real está
BLOCKED_NOT_EXECUTED: faltan imágenes fijadas y pruebas independientes de VM,
daemon, rutas, límites, credenciales y limpieza. Las pruebas de SDK/protocolo
no acreditan un runtime real. No se han contactado contenedores ni simuladores.

El contrato SafeFlight v1 se documenta en `docs/contracts/fleet-exchange-v1.md`.
Solo se ha probado el consumidor local con fixtures y registros; la integración
Windows/SafeFlight y su autenticación quedan pendientes. No se ha modificado
SafeFlight, Android ni hardware. Las pruebas HTTP del visor no son una prueba
visual en navegador ni una validación en el mando físico.
