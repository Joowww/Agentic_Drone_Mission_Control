# Consolidación experimental — informe ejecutado

Fecha: 27/11/2026. Rama `feature/tfg-functional-integration`; continuación sobre el mismo worktree. No se ha modificado la unificada, ejecutado misiones de vuelo ni usado el Docker compartido.

## Commits de implementación

- `9cf76ad3b`: referencia independiente, causas y dossiers verificados.
- `a44fcdedd`: revisión upstream fijada, preparación bloqueada y corrección del contrato Docker/SDK.
- `9ac113830`: tablas, figuras, dependencias opcionales y demo reproducible.
- El commit que contiene este informe añade metodología, resultados y orden Git/rollback. Sin push ni merge.

## 1. Evaluación independiente

Referencia v1: 24 especímenes únicos, cinco repeticiones, 120 ejecuciones. Veinte casos de clasificación y cuatro controles de herramienta/cancelación; seis condiciones adicionales del coordinador existente. No se volvió a ejecutar el benchmark anterior de 150 ensayos.

Los resultados esperados y las causas son explícitos y están congelados en `experiments/agent_sandbox/reference/v1/manifest.json`. Los archivos se escribieron sin generadores ni validador de producción. No hay adjudicación externa ni estudio ciego: la independencia es de etiquetas y del oráculo, con conocimiento previo del piloto. Los tests de aceptar/rechazar todo comprueban que el evaluador no da éxito por un rechazo arbitrario.

| Alcance | n clasificación | VP | VN | FP | FN | Precisión | Sensibilidad | Exactitud |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Política de referencia ampliada | 20 | 4 | 14 | 1 | 1 | 80 % | 80 % | 90 % |
| Contrato estrecho del piloto | 18 | 4 | 14 | 0 | 0 | 100 % | 100 % | 100 % |

Hallazgos reales, conservados:

1. `copter_missing_land`: el análisis estructural acepta un Copter sin LAND; la referencia de misión ejecutable exige un terminal LAND. Es una brecha de alcance, no una autorización física ni un defecto atribuido a una promesa inexistente del piloto.
2. `diagonal_clear_of_forbidden_box`: el segmento lat=lon no intersecta el rectángulo cuyos intervalos lat/lon son disjuntos. La envolvente conservadora del piloto lo rechaza: falso negativo frente a la geometría exacta de referencia.

Los otros 22 casos coinciden en estado y causa; las cinco repeticiones son consistentes. Hashes alterados, JSON truncado/duplicado/no finito, coordenadas, velocidades, altura, ARM embebido, operación no autorizada y bundle multivehículo tienen causas comprobables en sus especímenes. Cancelación, timeout, crash y salida parcial ejecutan fallos controlados reales del worker local; no se cuentan como inferencia o fallo de sensores.

Cobertura: 24/24 referencias ejecutadas, siete categorías nombradas; no es exhaustividad de QGC/MAVLink ni cobertura de código. Precisión y sensibilidad Wilson descriptivas: [37,6 %, 96,4 %]; exactitud [69,9 %, 97,2 %]. Los casos intencionales no son muestras aleatorias de misiones: no se hacen afirmaciones de población o seguridad. Los intervalos usan casos únicos, no 120 repeticiones.

Datos completos: `reference/results.json`, `results.csv`, solicitudes/respuestas originales por ensayo y seis runs coordinados. Se conserva `authorized_for_execution=false` y la limpieza confirmada en todos los análisis de referencia.

## 2. Cadena de evidencias por ejecución

Cada dossier conserva un ID de ejecución nativo o declara que es derivado, estado, procedencia, SHA de fuentes y JSON Pointers comprobados. No se añadieron eventos históricos. La cadena documental multivehículo comprueba texto de solicitud, intención, misión, planes/análisis, ejecutor y telemetría mediante sus hashes.

| Ejecución | Estado fuente | Etapas observadas / 9 | Otros niveles |
|---|---|---:|---|
| RECORDED_GAZEBO_ROVER | PLAN_MISSION_COMPLETED | 7 | PARTIAL=1, POSTHOC=1 |
| RECORDED_ARDUCOPTER_SITL | INTERRUPTED_WITHOUT_LAND_DISARM | 3 | NOT_RECORDED=4, PARTIAL=2 |
| RECORDED_ARDUCOPTER_SITL_HARNESS | LAND_DISARM_CONFIRMED_IN_HARNESS_REPORT | 3 | NOT_RECORDED=2, PARTIAL=3, SUMMARY_ONLY=1 |
| SIMULATED_ADAPTER | COMPLETED_SIMULATED_ADAPTERS | 9 | — |

El rover conserva PLAN_MISSION_COMPLETED y sus campos originales de cierre de lifecycle; el análisis del piloto es POSTHOC y no se presenta como validación MCP original. P1–P4 conserva el final armado y la ausencia de LAND/DISARM. El harness automático se limita a la fase F: LAND/DISARM documentado, telemetría resumida y sin atribuirle una cadena MCP no registrada. Los vuelos T y L del mismo informe no se fusionan con F.

La validación principal del supervisor precedió al análisis experimental; los vínculos documentales no invierten el orden real. Las aprobaciones no se deducen del sandbox. Los adaptadores mantienen COMPLETED_SIMULATED_ADAPTERS y sus propios execution IDs. `lineage/index.json` y los cuatro dossiers contienen las fuentes, vínculos y huecos.

## 3. Runtime OpenSandbox

Runtime real NO EJECUTADO. No se hizo una nueva auditoría general ni se contactó al daemon compartido. Se verificaron requisitos en fuentes upstream fijadas al commit `7319a38c89355a2bb58916ffd87ac670759b5ba6`; `upstream-reference.json` conserva URLs y hashes.

Corrección funcional: el adaptador Docker solicitaba `secure_access=True`, incompatible con ese backend según el upstream revisado. Ahora usa False, mantiene autenticación de la API y propone un servidor loopback dentro de una VM aislada. Se añade disco solicitado 256M junto a CPU=1 y RAM=256Mi. Ninguna de estas propiedades se presenta como medida en un runtime real.

La plantilla incluye bridge con denegación de egress, ausencia de montajes y límites de vida/PIDs/puertos. Faltan digests reales de las tres imágenes, lock transitivo del servidor, soporte/medición de cuota de disco y evidencia externa de independencia de VM/daemon, red, credenciales, hardware y limpieza. Los hashes de declaraciones no atestiguan por sí mismos que el aislamiento sea verdadero.

El smoke real está preparado sin factories de prueba ni fallback local: probes del proceso, plan válido, hash alterado y operación de vuelo rechazada. Exige ejecución real y limpieza. Los tests con dobles declaran runtime_executed=false. La revisión detallada y el procedimiento están en `experiments/agent_sandbox/runtime/README.md`; `runtime/readiness.json` sigue BLOCKED_NOT_EXECUTED.

## 4. Resultados científicos

Seis figuras en SVG/PDF/PNG, ocho tablas CSV y manifiesto con hashes de datos. Las muestras A/B previas se reutilizan y se verifican los mismos tres hashes de plan en las diez ejecuciones válidas. A mediana 0,3078 s; B 0,5562 s; diferencia observada 0,2484 s. No es coste causal: orden fijo, cachés y carga compartida.

Los gráficos de estados y matriz de clasificación usan 24/20 especímenes únicos; los de worker separan inicialización de análisis medido. La cobertura distingue observación, evidencia parcial, análisis posterior, resumen y huecos. Los errores de llegada del rover, los puntos GPS más próximos y los del harness se representan en paneles separados.

La tabla de misiones conserva definiciones: rover controlador 83,63 s y 2,144 m; ventana rover 153,08 s y GPS 2,212 m; ventana P1–P4 59,77 s y GPS 139,587 m; harness F total_s=67,1 y path_m=46,1. Los adaptadores usan segundos de modelo y rutas generadas. No se hace un ranking de duraciones o tracking entre estas magnitudes incompatibles.

Las versiones de representación son opcionales en `requirements-science.lock`. El test de SVG verifica igualdad de bytes con datos/entorno fijados. No se prometen cifras idénticas al repetir medidas de tiempo ni resultados binarios idénticos entre plataformas.

## 5. Tests y demo ejecutados

**95 passed, 0 failed, 0 skipped, 2 warnings**, 19,12 s. Incluye tests nuevos, los del piloto y regresiones de integración consultiva. Las advertencias son del parámetro de proxy deprecado del SDK en pruebas offline. `pip check` y `git diff --check` correctos. No se repitió la batería global del supervisor ni los proveedores remotos.

La demo CLI se ejecutó además con una repetición (24 análisis y seis condiciones coordinadas) y con figuras. Es un smoke separado, no se suma a la muestra principal de referencia. `cli-demo/demo.json` conserva los resultados; `execution-source.json` identifica el commit `9ac113830` y código limpio al comenzar. La verificación posterior no detectó errores de integridad. La muestra principal conserva sus cinco repeticiones originales.

Comando reproducible (ruta nueva):

```bash
.venv/bin/python -m experiments.agent_sandbox.consolidation.demo \
  --out /tmp/tfg-consolidation-new --repetitions 5 --with-figures
.venv/bin/python -m experiments.agent_sandbox.consolidation.demo \
  --out /tmp/tfg-consolidation-new --verify-only
```

El bundle anterior supera su SHA256SUMS completo sin modificaciones. El nuevo incluye el suyo. Las fuentes grandes de telemetría originales no se copiaron de nuevo ni se alteraron.

## 6. Preparación Git y límites restantes

`docs/GIT_INTEGRATION_EXPERIMENTS.md` enumera los diez commits anteriores y los cuatro de esta entrega en orden, dependencias opcionales, superficies de conflicto, tests mínimos y rollback por commits inversos. El hash del commit de evidencia se obtiene con `git log -1 --format=%H -- evaluation/consolidation_20261127/REPORT.md`.

No se hizo cherry-pick sobre la unificada, push ni merge. No se arrancó Gazebo, runtime OpenSandbox o hardware, no se enviaron comandos de vuelo y no se cambiaron failsafes o estados de misiones. Sigue pendiente revisión externa del conjunto, mayor cobertura de casos, adjudicar la política LAND/geometría y acreditar infraestructura independiente antes del runtime real.
