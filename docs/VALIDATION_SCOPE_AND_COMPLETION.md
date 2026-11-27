# Corrección de discrepancias y separación de alcances

Implementación sobre `feature/tfg-functional-integration`. Las entradas, etiquetas y evidencias anteriores
permanecen intactas. La nueva ejecución reproducible está en `evaluation/validation_resolution_20261127/`.

## Cinco preguntas diferentes

| Pregunta | Implementación / evidencia | Lo que no implica |
|---|---|---|
| ¿El archivo tiene una estructura soportada? | Perfil QGC SimpleItem del analizador; `assessments.structure`. PASS solo tras revisar la estructura soportada completa. | No cubre todos los comandos y perfiles de QGC. |
| ¿Cumple las restricciones y el contrato de misión declarado? | Límites/zonas y `completion_policy` explícita; `assessments.constraints` y `mission_contract`. | Un LAND escrito no demuestra un aterrizaje. |
| ¿Está autorizada su ejecución? | Puertas y aprobaciones del supervisor, por vehículo/plan/ejecución. El análisis siempre devuelve autorización false. | Ningún VALIDATED o contrato satisfecho crea una aprobación. |
| ¿Qué ejecución se observó? | Informe/traza del ejecutor con identidad y hash. Se conserva por separado la afirmación del adaptador. | El último waypoint o una etiqueta REAL_SITL no bastan para completar. |
| ¿Se confirmó el final exigido? | Evidencia de terminal LAND/RTL según contrato, aterrizaje y desarmado; final temporal coherente. | No certifica el estado actual de un vehículo fuera del intervalo observado. |

En resultados, `execution.confirmed` conserva el significado de intento observado. El nuevo campo
`completion_confirmed` distingue la confirmación de finalización. La afirmación de origen se conserva en
`observed_state`/`observed_adapter_status` cuando no queda acreditada. No se reescribe el informe original.

## Copter sin LAND: causa raíz y resolución

Input exacto: `experiments/agent_sandbox/reference/v1/copter_missing_land.plan`, SHA-256
`e09270a12095a56370fc16f9bce2f175cb61612bd8855dd3415360427798b88e`.
Contiene TAKEOFF (22) y WAYPOINT (16), sin comando terminal LAND. Es un archivo estructuralmente válido
para el subconjunto soportado y respeta los límites numéricos de la referencia.

La referencia congelada exigía LAND terminal para una misión ejecutable, pero el evaluador anterior no
transmitía ese requisito en la petición: comparaba una respuesta de archivo/restricciones con una etiqueta
de contrato de misión. La respuesta original VALIDATED no acreditaba vuelo ni finalización. El error de
alcance se conserva visible en los resultados, sin cambiar la etiqueta.

Se añadió una restricción explícita:

```json
{"completion_policy":{"terminal_commands":[21],"require_disarm":true}}
```

El supervisor la transmite para sus misiones Copter completas; el evaluador la toma de la política ya
congelada de la referencia. No se deduce del archivo inspeccionado. El mismo input ahora produce:

- sin contrato de finalización: estructura PASS, restricciones PASS, contrato NOT_REQUESTED, estado VALIDATED;
- con el contrato de referencia: estructura PASS, restricciones PASS, contrato FAIL, REJECTED/MISSING_LAND;
- en ambos: autorización NOT_GRANTED, ejecución NOT_OBSERVED y finalización NOT_CONFIRMED.

`require_disarm` declara una obligación futura; el archivo no puede confirmarla. El contrato del ejemplo
exige LAND; otras obligaciones del ejecutor pueden especificar RTL. El comprobador de ejecución admite
LAND o RTL según el terminal del plan. El piloto de archivos conserva su subconjunto de comandos: no se ha
ampliado silenciosamente su soporte estructural para todos los planes RTL.

Regresiones: archivo sin LAND, contrato explícito, LAND seguido de otro waypoint, política mal tipada,
archivo con LAND que nunca confirma desarmado, y adaptador que afirma COMPLETED con solo waypoints.

## Geometría: causa raíz y resolución

Input exacto: `experiments/agent_sandbox/reference/v1/diagonal_clear_of_forbidden_box.plan`; el hash congelado
se conserva en el manifiesto y en `root-causes/diagonal_clear_of_forbidden_box/`.
Home (0,0), waypoint (0,001, 0,001). Rectángulo prohibido:
latitud [0,00075, 0,0009], longitud [0,0001, 0,0002].

La envolvente rectangular de la diagonal sí solapa el rectángulo, pero el segmento no. Parametrizando
lat=lon=0,001t, la latitud exige t∈[0,75;0,9] y la longitud t∈[0,1;0,2]: intervalos disjuntos. El código
anterior rechazaba por FORBIDDEN_SEGMENT_ENVELOPE; confundía un filtro conservador con la regla exacta
segmento/rectángulo declarada por la referencia.

Se sustituye esa prueba por recorte de intervalos con racionales exactos sobre las coordenadas decimales
parseadas. La envolvente sirve solo para descartar pares claramente separados. El segmento y el
rectángulo son cerrados: tocar arista, esquina o punto sigue siendo prohibido. Un cruce real produce
FORBIDDEN_SEGMENT_INTERSECTION. No se cambiaron rectángulos, márgenes, velocidades, alturas ni reservas.

El modelo es de segmentos lineales latitud/longitud del plan, no de trayectoria física. No se certifican
curvas del autopiloto, error de seguimiento o clearance. Con exclusiones se rechazan saltos ambiguos del
antimeridiano, en lugar de elegir una ruta sin evidencia. La aceptación académica de ese modelo para una
misión física sigue pendiente; la demostración matemática del caso concreto es objetiva bajo ese modelo.

`geometry-review.json` publica la revisión técnica, ocho controles con resultados y la ausencia de revisión
externa. Los tests cubren inversión de extremos, interior, aristas, esquinas, segmento degenerado, paralelo
separado, antimeridiano y límites. Un smoke acotado adicional con 500 waypoints y 16 zonas conserva las
restricciones del worker y registra tiempo/CPU/RSS; no es una garantía de rendimiento para todo input.

## Finalización en el supervisor

El coordinador ya no promueve una etiqueta REAL_SITL a COMPLETED sin observaciones. Para Copter:

1. El plan debe especificar el terminal de la misión completa.
2. Los adaptadores deterministas solo pueden confirmar el contrato SIMULATED; se exige el paso terminal y
   el final desarmado del modelo. Nunca se traducen a confirmación real.
3. Un adaptador real debe configurar una raíz de evidencia confiable, aparte del contenido de su respuesta,
   y entregar una referencia relativa y SHA-256 a un informe de finalización.
4. El lector rechaza escapes de ruta, symlinks, archivos especiales, cambios durante lectura y reports
   excesivos. El informe se vincula a misión, vehículo, execution ID y bytes exactos del plan.
5. Deben existir observaciones ordenadas de ruta alcanzada, modo terminal requerido, aterrizaje y DISARM,
   con estado final coherente. Replays, final armado, rearmado posterior, final antiguo, etiquetas simuladas
   o ausencia de datos producen NOT_CONFIRMED.

Una falta de confirmación deja el vehículo INCOMPLETE y no libera al rover. Un fallo de cierre conserva
CLOSE_UNVERIFIED. Los adaptadores de pruebas mantienen COMPLETED_SIMULATED_ADAPTERS.

La importación de preflight no acepta un PASSED/COMPLETED si sus criterios de aterrizaje/desarmado o
recorrido fallan. Los resultados agregados y exportados requieren los criterios de ruta y finalización
presentes, únicos y aprobados; la ausencia no equivale a éxito.

El hash asegura integridad/vinculación, no autenticidad independiente del observador. Acreditar un adaptador
y su raíz de evidencia corresponde al protected entry. Las pruebas positivas del nuevo formato son fixtures
sintéticos de contrato; no se ejecutó un vuelo ni se acredita un nuevo adaptador REAL_SITL operativo.

## Referencia, métricas y revisión

No se modificó ningún archivo o etiqueta v1. La demo mide dos alcances por separado, cinco repeticiones
cada uno. Son 240 análisis, pero solo 20 especímenes binarios únicos; cuatro controles de herramientas se
informan aparte. Las repeticiones no aumentan la muestra independiente.

| Medición contra las etiquetas congeladas | VP | VN | FP | FN | Precisión | Recall | Exactitud |
|---|---:|---:|---:|---:|---:|---:|---:|
| Resultado anterior, alcances mezclados | 4 | 14 | 1 | 1 | 80 % | 80 % | 90 % |
| Archivo/restricciones corregidos, sin contrato de misión | 5 | 14 | 1 | 0 | 83,33 % | 100 % | 95 % |
| Contrato de referencia transmitido explícitamente | 5 | 15 | 0 | 0 | 100 % | 100 % | 100 % |

La segunda fila sigue mostrando la discrepancia de alcance del LAND; no se oculta excluyendo el caso.
El resultado 20/20 tiene intervalo Wilson descriptivo ≈[83,9 %,100 %]; precisión y recall 5/5
≈[56,6 %,100 %]. La selección de casos es intencionada, no una muestra aleatoria de vuelos. No se extrapola
seguridad operacional ni se afirma significación estadística.

`case-review.csv/json/md` permite revisar entrada/SHA, clase congelada, política, criterio, capas, resultados,
causa, discrepancia y justificación. Distingue comprobaciones objetivas bajo límites declarados de las
opciones que requieren aceptación de política/modelo. Todos los casos permanecen PENDING de revisión
externa; que una desigualdad sea objetiva no convierte el límite elegido en una política aprobada.

## Reproducción y conservación

```bash
.venv/bin/python -m experiments.agent_sandbox.consolidation.resolution \
  --out /tmp/tfg-validation-resolution-new --repetitions 5
.venv/bin/python -m experiments.agent_sandbox.consolidation.demo \
  --out /tmp/tfg-validation-resolution-new --verify-only
```

Instalar el lock científico opcional si se solicitan figuras. `--without-figures` omite los gráficos. La salida
nueva incluye solicitudes/respuestas por scope, inputs exactos, revisión, métricas y dossiers actualizados.
Se reutilizan datos de vuelo y A/B originales; no se arrancan simuladores o proveedores. El snapshot de
fuentes se toma al inicio de la nueva ejecución.

Los cuatro dossiers preservan rover completado, incidente P1–P4, harness automático completado y adaptadores.
El análisis posterior del rover sigue POSTHOC; no se recrean observaciones ausentes. Los bundles anteriores
permanecen intactos y se verifican contra sus manifests.

OpenSandbox real sigue sin probarse. No se alteraron hardware, failsafes, SafeFlight Desktop, la rama
multidrón o simuladores activos. Compatibilidad, cherry-picks y rollback: `docs/GIT_VALIDATION_RESOLUTION.md`.
