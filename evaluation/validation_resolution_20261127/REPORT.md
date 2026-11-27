# Resolución de discrepancias — informe ejecutado

27/11/2026. Worktree propio, rama `feature/tfg-functional-integration`. Sin merge, push o modificación de la rama unificada.

## Implementación y commits

- `70868272a`: intersección exacta de zonas cerradas, política de fin de misión explícita, guardas de finalización del supervisor y regresiones.
- `2bd4653ed`: evaluación de los mismos casos por scope, tabla revisable y demo de resolución.
- El commit que contiene este informe conserva la nueva evidencia y la preparación de integración. Los bundles anteriores no se modifican.

## Caso 1: Copter sin LAND

Input exacto copiado en `root-causes/copter_missing_land/input.plan`, SHA `e09270a12095a56370fc16f9bce2f175cb61612bd8855dd3415360427798b88e`. Comandos [22,16], sin terminal LAND.

Causa raíz: el archivo cumple el perfil estructural y las restricciones numéricas, pero la etiqueta original REJECTED presuponía el contrato de misión `require_terminal_land_for_copter=true`. Ese requisito global de referencia no se transmitía en la petición al analizador. Se mezclaban una validación de archivo/restricciones y una expectativa de misión ejecutable.

Resolución: conservar la etiqueta y transmitir explícitamente `completion_policy={terminal_commands:[21],require_disarm:true}` cuando corresponde a ese contrato. Sin contrato, el mismo archivo permanece VALIDATED en el perfil de archivo; con contrato produce REJECTED/MISSING_LAND, estructura PASS y restricciones PASS. En ambos casos autorización false, ejecución NOT_OBSERVED y finalización NOT_CONFIRMED. No se pide al archivo observar desarmado o aterrizaje.

`root-causes/copter_missing_land/analysis.json` conserva petición/respuesta original, respuesta actual de archivo, petición con contrato, respuesta actual y hashes de cada fuente. El supervisor aplica ese contrato a sus misiones Copter completas; el módulo sigue experimental, apagado por defecto y consultivo.

## Caso 2: rechazo geométrico excesivo

Input exacto y SHA congelado en `root-causes/diagonal_clear_of_forbidden_box/`. Segmento (0,0)→(0,001;0,001), exclusión lat [0,00075;0,0009], lon [0,0001;0,0002]. La envolvente solapa, el segmento no: lat=lon=0,001t exige t en [0,75;0,9] y [0,1;0,2] simultáneamente, imposible.

El rechazo original FORBIDDEN_SEGMENT_ENVELOPE provenía del filtro AABB conservador, diferente de la regla exacta declarada en la referencia. Se sustituyó por recorte racional de intervalos sobre segmentos y rectángulos cerrados. Tocar una arista/esquina o cruzar el interior sigue rechazándose con FORBIDDEN_SEGMENT_INTERSECTION. No se cambiaron zonas, velocidades, alturas, reservas o márgenes.

El modelo representa segmentos del plan en latitud/longitud, no curvas físicas del autopiloto. Con exclusiones se rechaza la ambigüedad del antimeridiano. La prueba geométrica interna está en `geometry-review.json`, con ocho controles y revisión externa todavía pendiente. Esa aceptación de modelo físico no se inventa.

## Separación de estados y finalización

| Capa | Evidencia necesaria | Resultado que nunca basta |
|---|---|---|
| Estructura del archivo | Perfil soportado revisado | No autoriza ni acredita vuelo. |
| Restricciones/contrato de misión | Límites y obligaciones explícitos | LAND escrito no acredita LAND observado. |
| Autorización | Aprobaciones existentes vinculadas a vehículo, plan y ejecución | VALIDATED no crea aprobación. |
| Ejecución observada | Informe/traza vinculados al run | Último waypoint o etiqueta REAL_SITL no completan por sí solos. |
| Finalización confirmada | Terminal requerido, aterrizaje, DISARM y final temporal coherente | No se infiere de un archivo ni de datos ausentes. |

El coordinador conserva el estado declarado por el adaptador por separado y deja INCOMPLETE si falta confirmación; el rover no se libera. El nuevo formato exige identidad, SHA del plan, execution ID, observaciones ordenadas y archivo acotado/hashado bajo una raíz nominada por el adaptador confiable. Lecturas relativas sin symlinks/escapes y hash alterado/replay se rechazan. Un REAL_SITL sin ese soporte ya no puede promocionar el run a COMPLETED.

Los criterios agregados de ruta/final deben estar presentes, ser únicos y PASS; la ausencia o contradicción no se acepta. Un informe preflight PASSED con aterrizaje/desarmado fallido no produce un resultado completado. `completion_confirmed` diferencia la finalización de `execution.confirmed` (intento observado). Los modelos solo pueden confirmar SIMULATED y conservan COMPLETED_SIMULATED_ADAPTERS.

La integridad de un informe no autentica por sí misma al observador: acreditar el adaptador/raíz sigue siendo responsabilidad del protected entry. Las pruebas positivas son fixtures de contrato; no hay un nuevo vuelo real ni un nuevo ejecutor acreditado.

## Métricas con etiquetas intactas

24 casos v1, cinco repeticiones por scope, 240 análisis locales nuevos. La muestra sigue siendo 20 clasificaciones únicas y cuatro controles de herramienta/cancelación; no se suman repeticiones como casos independientes. Se reutilizó el benchmark A/B anterior sin repetir sus 150 ensayos.

| Medición | n | VP | VN | FP | FN | Precisión | Recall | Exactitud |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Original, mezcla de alcances | 20 | 4 | 14 | 1 | 1 | 80.00% | 80.00% | 90.00% |
| Archivo/restricciones corregidos | 20 | 5 | 14 | 1 | 0 | 83.33% | 100.00% | 95.00% |
| Contrato declarado transmitido | 20 | 5 | 15 | 0 | 0 | 100.00% | 100.00% | 100.00% |

El FP de la segunda fila conserva visible la comparación de un archivo sin contrato contra la etiqueta de misión con LAND. La tercera aplica el contrato ya declarado por la referencia, sin editar la etiqueta o el input. Los 24 estados y causas coinciden en el scope de contrato; no hay errores de integridad.

Wilson descriptivo para 20/20: [83,9%;100%]; precisión/recall 5/5: [56,6%;100%]. Casos sintéticos escogidos, sin muestreo aleatorio ni revisión externa: no se extrapola seguridad operacional. `scope-metrics.csv`, `reference/results.json` y `file-scope/results.json` conservan denominadores, intervalos y respuestas.

`case-review.csv/json/md` documenta caso por caso entrada/SHA, clase, política, criterio, capas, salida, discrepancia y justificación. Separa comprobaciones objetivas bajo contrato de aceptación académica de política/modelo; la revisión externa de todos los casos queda PENDING. No se relabelaron casos para mejorar métricas.

## Evidencias y resultados científicos

Dossiers nuevos para rover f47a70d4, Copter P1–P4 interrumpido, harness Copter F completado y coordinación determinista. Mantienen estados originales y clases de procedencia. POSTHOC del rover no pasa a preflight; SUMMARY_ONLY no se convierte en telemetría cruda. Los bytes históricos, los dos bundles anteriores y las trazas multivehículo archivadas se preservan.

Se regeneraron seis figuras y ocho tablas del pipeline científico con los resultados corregidos, más comparación de scopes en SVG/PDF/PNG. Métricas de vuelo se reutilizan conservando definición, marcos, fuentes y relojes; no se comparan duraciones de ventanas con tiempos de misión o de modelos. Los gráficos de resultado usan casos únicos y muestran por separado archivo y contrato.

Smoke de capacidad separado: 500 waypoints y 16 exclusiones, 56.181 bytes; VALIDATED, limpieza confirmada, análisis 0,431 s y CPU 0,511 s en esa medición. No se aumentaron los límites del worker. Un único smoke no garantiza rendimiento de todos los planes máximos.

La ejecución final conserva snapshot al inicio con código limpio, commit `2bd4653ed` y SHA de cada módulo. La demo reproduce los dos scopes con los mismos bytes; no hace ARM, TAKEOFF, conexiones MAVLink, inferencias remotas ni arranque de simuladores.

## Tests y compatibilidad

- Regresión amplia: **623 passed, 4 skipped, 0 failed**, 146,26 s, dos avisos deprecados del proxy SDK; `tests.log/xml`.
- Tras el último ajuste de reporte/demostración: **93 passed, 0 failed**, 7,24 s; `tests-extra.log/xml`. Se solapan y no se suman como tests distintos.
- Omisiones: una sesión Hermes/modelo local y tres pruebas de proveedor remoto, con activación explícita deshabilitada.
- No se ejecutaron los tests que acceden al checkout de SafeFlight Desktop. Compatibilidad externa no acreditada en este incremento.
- `pip check`, `git diff --check`, verificación de los manifests previos y `demo --verify-only` satisfactorios.

Compatibilidad dirigida: unificada local cc6cd73a01e8dfb92386e4e69876cc2fa377a058, ancestro de esta rama. Se aplicaron 16 parches de la serie de código en un índice privado temporal y el árbol coincide con 2bd4653ed5f3c9f29f573d01b889615907ad2dc8. La referencia unificada no cambió. Origin no anunció una referencia remota con el nombre consultado; no se inventa un HEAD remoto.

`git-compatibility.json` documenta la prueba sin checkout/merge/cherry-pick. El commit posterior de evidencia es adicional. Orden exacto en `cherry-pick-order.txt`; guía y rollback en `docs/GIT_VALIDATION_RESOLUTION.md`. El rollback operativo debe conservar guardas equivalentes de finalización, evitando reintroducir la promoción por etiqueta REAL_SITL.

## Límites pendientes

Revisión académica externa de etiquetas/contratos/modelo geométrico; mayor diversidad de referencias; autenticación/acreditación del productor de evidencia; validación con un ejecutor real autorizado. El perfil QGC sigue limitado, el modelo geométrico no certifica el vuelo físico y las pruebas de finalización son de contrato/fixtures. El vuelo/harness histórico no se reinterpreta como validación del nuevo código.

OpenSandbox real continúa NO PROBADO. No se modificaron hardware, failsafes, SafeFlight Desktop, rama multidrón ni simuladores activos. Sin push, merge o cherry-pick sobre la unificada.

Guía reproducible: `docs/VALIDATION_SCOPE_AND_COMPLETION.md`.
