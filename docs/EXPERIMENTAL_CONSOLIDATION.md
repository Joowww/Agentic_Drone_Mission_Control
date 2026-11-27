# Consolidación experimental: referencia, trazabilidad y resultados científicos

Incremento sobre `feature/tfg-functional-integration`. No sustituye los resultados anteriores ni cambia
estados históricos. La evidencia nueva está en `evaluation/consolidation_20261127/`.

## Instalación y demo

Usar el venv integrado existente. Las figuras son opcionales:

```bash
.venv/bin/pip install -r experiments/agent_sandbox/requirements-science.lock
.venv/bin/pip check
.venv/bin/python -m experiments.agent_sandbox.consolidation.demo \
  --out /tmp/tfg-consolidation-new --repetitions 5 --with-figures
.venv/bin/python -m experiments.agent_sandbox.consolidation.demo \
  --out /tmp/tfg-consolidation-new --verify-only
```

La salida debe ser nueva. Sin `--with-figures` no se importa Matplotlib. El lock científico incluye el lock
integrado y ocho paquetes de representación adicionales, sin modificar las dependencias principales.
Python 3.12/Linux y las versiones fijadas son el entorno probado. No se promete igualdad binaria entre
plataformas; para los mismos datos y entorno se verifica regeneración idéntica del SVG de planificación.

El comando ejecuta el conjunto independiente, las seis condiciones del coordinador existente, los dossiers
de las cuatro ejecuciones y la preparación bloqueada de runtime. Las figuras reutilizan el benchmark A/B
anterior: no se repiten sus 150 ensayos, ni se abren modelos, simuladores o conexiones de vuelo. Al comienzo
se registran commit, hashes de módulos, versiones y si hay cambios de código. `SHA256SUMS` conserva la
integridad de la nueva salida; no es una firma ni prueba autenticidad frente a reescritura de todas las anclas.

## Referencia independiente

`experiments/agent_sandbox/reference/v1/manifest.json` fija 24 archivos, etiquetas, causas y justificaciones.
No se importa el validador, el builder QGC ni el dataset anterior para producir etiquetas. Los fixtures son
sintéticos escritos específicamente para esta referencia; no se les atribuye una revisión externa o ciega.
La política y sus límites están documentados en el README de la referencia.

Cinco repeticiones producen 120 ejecuciones para observar variabilidad. El tamaño de muestra clasificado
sigue siendo 20 especímenes únicos: cinco válidos y quince inválidos. Los otros cuatro casos comprueban
cancelación, timeout, crash y salida parcial. La cobertura es 24/24 etiquetas ejecutadas y siete categorías
nombradas; no es cobertura exhaustiva de escenarios reales o del código.

La clase positiva es válido/aceptado:

| Política evaluada | VP | VN | FP | FN | Precisión | Sensibilidad | Exactitud |
|---|---:|---:|---:|---:|---:|---:|---:|
| Referencia ampliada, 20 especímenes | 4 | 14 | 1 | 1 | 80 % | 80 % | 90 % |
| Contrato estrecho del piloto, 18 especímenes | 4 | 14 | 0 | 0 | 100 % | 100 % | 100 % |

Las dos discrepancias se conservan como resultados:

- Un Copter sin LAND es aceptado estructuralmente por el piloto. La referencia ampliada exige LAND terminal
  para una misión ejecutable. El análisis sigue sin otorgar aprobación; este resultado no certifica un plan
  ejecutable. No se ha cambiado el validador durante esta consolidación.
- La envolvente rectangular de un segmento provoca rechazo aunque la diagonal no intersecte el rectángulo
  prohibido. La referencia lo acredita mediante intervalos de latitud/longitud disjuntos sobre lat=lon. Se
  conserva como rechazo excesivo de una política conservadora.

Los restantes 22 casos coinciden en estado y causa, incluidos los fallos inyectados. Rechazar por cualquier
motivo no basta: se contrasta el código de causa con la evidencia concreta, y los tests de oráculos triviales
«aceptar todo»/«rechazar todo» detectan sus errores.

Intervalos Wilson descriptivos sobre especímenes únicos: exactitud 18/20 ≈[69,9 %, 97,2 %]; precisión 4/5
≈[37,6 %, 96,4 %]. La selección intencionada y determinista no respalda los supuestos de muestreo binomial
para inferir resultados de población. No son intervalos de seguridad operacional. Repetir fixtures no reduce
la incertidumbre de representatividad. Casos/causas/recursos y respuestas originales están en `reference/`.

## Trazabilidad y límites causales

Los dossiers tienen ID propio y apuntan a ejecución nativa cuando existe, procedencia, estado original,
hash de cada fuente y JSON Pointer verificado. Un ID derivado de hash se declara derivado, no se presenta
como un UUID histórico. Las categorías son OBSERVED, PARTIAL, POSTHOC, SUMMARY_ONLY y NOT_RECORDED.

| Ejecución | Estado conservado | Límite esencial |
|---|---|---|
| Rover f47a70d4 | PLAN_MISSION_COMPLETED | El análisis MCP del piloto es posterior al recorrido; el cierre de lifecycle se conserva por separado. |
| Copter P1–P4 | Interrumpido sin LAND/DISARM | Setpoints observados; no hay plan QGC ni cadena MCP histórica registrada. |
| Copter automático, fase F del harness | LAND/DISARM confirmado en el informe | Telemetría resumida; fases T y L del mismo archivo son vuelos separados. |
| Multivehículo determinista | COMPLETED_SIMULATED_ADAPTERS | Cadena documental enlazada por misión/hashes; muestras cinemáticas, no física SITL. |

El multivehículo comprueba solicitud idéntica, hash de intención, ID de misión, hashes de planes del MCP,
hashes del ejecutor y hashes de telemetría. Las relaciones documentales no son nuevos eventos históricos.
La validación principal del supervisor precede al análisis experimental: no se invierte ese orden para
encajar un diagrama. La aprobación no se deduce de un `VALIDATED`.

Los huecos se publican, no se rellenan. En particular, los resultados de LAND del harness no resuelven su
hallazgo pendiente de GCS failsafe. Los archivos originales se leen y no se modifican.

## Figuras y tablas

`science/` contiene seis figuras en SVG/PDF/PNG y ocho tablas CSV con valores sin redondear:

- Planificación A/B: cinco repeticiones de la misión válida, tras comprobar que los tres hashes de plan son
  idénticos entre grupos. Medianas 0,3078 s y 0,5562 s; diferencia observada 0,2484 s. Orden fijo A→B, cachés y
  carga del host impiden atribuir causalmente toda la diferencia al aislamiento.
- Inicio del worker y validación: duraciones medidas separadas, en escala logarítmica. Solo muestras con la
  métrica efectivamente registrada; no se asigna tiempo cero a datos ausentes.
- Estados/rechazos/errores de la referencia y matriz VP/VN/FP/FN: especímenes únicos, sin inflar n con las
  repeticiones. Las causas concretas están en `reference_causes.csv`.
- Cobertura documental: las cinco categorías se apilan separadamente sobre nueve etapas. POSTHOC y resumen
  no se cuentan como trazabilidad original completa.
- Errores de waypoint en paneles distintos: llegada del controlador, proximidad GPS y proximidad resumida
  del harness conservan sus definiciones y fuentes; no se clasifican vehículos por estas cifras.
- Línea de checkpoints del harness F: tiempos registrados, sin inferir posiciones/eventos entre ellos.

`mission_metrics.csv` conserva duración, distancia, definición de cada medida, procedencia y estado. Los
83,63 s del controlador rover, 153,08 s de su ventana de observación, 59,77 s de la ventana P1–P4, 67,1 s del
harness y segundos cinemáticos no son duraciones equivalentes. Por ello no hay gráfico de ranking global de
misiones. La reproducción determinista no mide viento, batería, tracking físico ni decisiones del autopiloto.
Los nuevos datos y los del benchmark anterior quedan enlazados por hashes en `science/manifest.json`.

## Runtime real

La preparación está en `experiments/agent_sandbox/runtime/README.md` y el generador `runtime_prepare.py`.
La revisión upstream y los hashes consultados están fijados. Se corrigió la petición `secure_access` para el
backend Docker y se añadió cuota solicitada de disco; el smoke real incorpora probes del worker y rechazos.
La plantilla está bloqueada sin digests, lock del servidor y evidencias externas de aislamiento/límites.
No se ha contactado al daemon Docker compartido ni se ha ejecutado un runtime real. Un hash de declaración
no constituye prueba de que la VM sea independiente. Las mediciones y revisión externa siguen pendientes.

## Tests e integración

Los tests nuevos verifican independencia de importaciones del oráculo, integridad de fixtures, matrices de
clasificación, causa, intervalos sin pseudorreplicación, worker real, coordinador, huecos históricos,
JSON Pointers, preparación bloqueada, contrato SDK y regeneración de figuras. Las pruebas SDK con dobles no
se cuentan como runtime. Los resultados finales y la demo CLI están en la evidencia de esta consolidación.

Orden de incorporación, dependencias, controles tras cada incremento y rollback:
`docs/GIT_INTEGRATION_EXPERIMENTS.md`. No se ha hecho cherry-pick sobre la unificada ni push ni merge.
