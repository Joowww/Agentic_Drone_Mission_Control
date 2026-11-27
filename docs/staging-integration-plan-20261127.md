# Incorporación y rollback de la integración experimental

Estado: preparado localmente, sin merge ni push. La rama de staging ejecutable
es `staging/tfg-experimental-integration`, desde
`cc6cd73a01e8dfb92386e4e69876cc2fa377a058`. La rama fuente termina en
`1c3e619ac9640fbfd4c697e7124f96b93222c170`. Ambas siguen en sus referencias
originales. No se han actualizado ramas ajenas.

## Orden de incorporación

`evaluation/staging_sprint_20261127/incorporation.json` relaciona los 17 commits
fuente con los hashes realmente incorporados en staging y el comando/resultado
por incremento. Su orden exacto es:

```
11de28a6d 1bf2d93f3 41abe3ff8 0fb11e0e7 c89a08d7e e3387cb26
ffa32557f a4cd63c58 f99263a29 a9f9ba03d f56989e5e a33aa4788
b5fdc0a0a bbfd1972c 76bcab91b b8aa6690a 71da665eb
```

Después se incorporan, en este orden:

```
cbe3d1f36  # identidades, aprobaciones, lifecycle y contrato de lectura
3d4f79758  # CLI MCP, evaluación ampliada y visor experimental
05bc2e599  # integridad de informes antes de mostrarlos
92fdcaf25  # presentación neutral mutable y puerta de publicación
```

El commit final de documentación/evidencias se aplica al terminar la serie.
Su hash se obtiene del HEAD de staging: no se introduce una autorreferencia en
el propio archivo. Los hashes originales del feature no se mezclan con los
hashes nuevos de staging al seleccionar cherry-picks.

Dos cortes intermedios no fueron verdes: el incremento 3 mantenía el rechazo
pero discrepaba en la precedencia de causas (el siguiente chequeo del incremento
4 pasó); el test del incremento 15 necesita el módulo introducido en el 16.
Los incrementos 15 y 16 deben tratarse como unidad de prueba. Los logs originales
se conservan privadamente con SHA-256 en `private-evidence-manifest.json`.

## Dependencias y zonas de conflicto

MCP y LangGraph usan las dependencias normales del proyecto. Matplotlib se
instala solo para figuras. SDK y runtime OpenSandbox son opcionales; la rama
principal no arranca el runtime ni exige Opik remoto. El entorno opcional se
reproduce con `experiments/agent_sandbox/requirements-science.lock`; el de
regresión completa añade `requirements-dev.txt` y `constraints-verified.txt`.

Zonas a revisar si cambia la unificada: `multiagent/supervisor/plan_dispatch.py`,
`multi_vehicle.py`, `mcp_server.py`, `graph.py`, `sandbox_analysis.py`, `events.py`,
`webapp/data.py`, `server.py` y `static/index.html`. No resolver conflictos
aceptando globalmente una de las versiones. Conservar el mecanismo principal
de autorización, las observaciones auténticas y la separación de estados.
Los paquetes anteriores de evidencias son inmutables; conflictos en sus bytes
son un bloqueo, nunca una razón para recalcular los sellos.

## Pruebas mínimas

- Piloto y SDK: `experiments/agent_sandbox/tests`.
- Supervisor/MCP: `tests/test_supervisor_sandbox_integration.py` y `test_supervisor_evaluation_tools.py`.
- Contrato y finalización: `tests/test_validation_resolution.py` y `test_supervisor_multi_vehicle.py`.
- Evaluación y dossiers: `tests/test_consolidation_*.py`.
- Flota: `tests/test_fleet_exchange.py` y `test_coordinator_resilience.py`.
- CLI y visor: `tests/test_pipeline_demo.py` y `test_webapp_viewer.py`.
- Referencia ampliada: `tests/test_expanded_evaluation.py`.
- Publicación: `tests/test_publication_review.py` y regresiones de los tests renombrados.

Usar `.venv/bin/python -m pytest -q` antes de esos paths. Ejecutar también la
demo CLI desde un clon limpio. No repetir vuelos ni activar pruebas remotas
para completar estas comprobaciones. SafeFlight Desktop queda fuera de esta
verificación: su integración se declara pendiente.

La regresión completa y su contraste con la base están en
`evaluation/staging_sprint_20261127/regression-comparison.json`. La base reproduce
23 fallos y 42 errores de preparación que también aparecen en staging: faltan
fixtures ignorados y hay expectativas de fuentes/políticas sin reconciliar.
Destaca la discrepancia entre una prueba que exige política pasiva cerrada y
el valor habilitado que ya trae la base. **No se ha cambiado esa política ni
su test.** No presentar la integración global como verde ni promoverla a
producción hasta resolver esos bloqueos con sus responsables y revisión real.
El fallo adicional MCP de la primera corrida está corregido por regresión negativa.

## Integridad, publicación y rollback

Verificar los SHA-256 de `historical-integrity.json`: 1.204 + 440 + 576 archivos
de los tres paquetes anteriores y las fuentes de rover/incidente/vuelo automático.
Verificar también `artifacts.json` de cada demo y el sello del nuevo paquete.
El análisis posterior debe conservar su fecha y carácter retrospectivo.

La publicación del árbol completo sigue bloqueada por referencias heredadas.
El plan seguro está en `docs/publication/review-and-release-plan.md`. Los commits
actuales no deben enviarse a GitHub como si una limpieza del árbol hubiera
eliminado todos los blobs históricos. No se reescribe historia automáticamente.

Antes de una incorporación autorizada, conservar el HEAD destino y el mapa de
commits de esta serie en un registro separado. Ante un cherry-pick conflictivo,
abortar esa operación en el worktree de prueba. Para revisar un rollback sin
perder historia, crear otra rama desde el checkpoint anterior; no usar reset
sobre las ramas existentes ni borrar evidencias. Si una serie ya se hubiera
incorporado con autorización, preparar reverts en orden inverso en una rama
nueva, probar el conjunto y mantener los originales accesibles por sus hashes.
No ejecutar el rollback sobre la rama unificada desde este sprint.
