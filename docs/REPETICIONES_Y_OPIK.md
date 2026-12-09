# Repeticiones y panel de Opik (tarea 7)

Fecha: 7/12/2026.

## 1. Repetibilidad con las ejecuciones que ya existen

Fuente: dataset `multivehicle_v1` (repositorio de datasets, commits `de23227` y `327d333`). Se toman las
ejecuciones de la misión `SUP-20261127T190007Z-6ce40de7ee` que terminaron `COMPLETED` y cumplen la regla de
velocidad actual (`within_absolute_limit`: velocidad máxima de cada tramo ≤ límite del plan, sin tolerancia).
Quedan **4 ejecuciones** en ArduPilot SITL, con los mismos planes (mismos SHA-256): `EXE-d068372b60b9`,
`EXE-fb3490c4e2f7` y `EXE-f7bc0846636c` del 28/11, y `EXE-56f75ae9a6e9` del 7/12.

`EXE-0c16b23d00c1` (27/11, anotada `VALID`) se deja fuera. Es anterior a esa regla: el dron 1 alcanzó 3,44 m/s
en la aproximación al aterrizaje, frente al límite de 3,33 m/s. Con la regla actual no cumpliría. La anotación
original no se modifica.

Media ± desviación típica muestral (n = 4) y rango:

| Vehículo | Recorrido (m) | Tiempo en misión (s) | Velocidad máx. (m/s) / límite | Mayor error de llegada (m) |
|---|---|---|---|---|
| Dron 1 | 67,95 ± 0,06 (67,9–68,0) | 47,55 ± 0,24 (47,2–47,7) | 3,11 ± 0,01 / 3,33 | 0,91 ± 0,07 (0,85–0,99) |
| Dron 2 | 67,78 ± 0,05 (67,7–67,8) | 51,42 ± 0,10 (51,3–51,5) | 2,56 ± 0,01 / 2,78 | 0,87 ± 0,12 (0,77–1,00) |
| Rover | 15,15 ± 0,06 (15,1–15,2) | 42,90 ± 0,00 | 0,44 ± 0,00 / 0,50 | 0,60 ± 0,01 (0,58–0,60) |

Lectura:
- El recorrido varía menos de 0,1 m y el tiempo en misión menos de 0,5 s.
- La velocidad máxima queda entre un 7 % y un 12 % por debajo del límite en los tres vehículos.
- Todos los errores de llegada quedan dentro de la tolerancia de 1 m. El dron 2 llegó a 0,998 m, muy cerca del
  límite: con más repeticiones podría quedar fuera, y conviene vigilarlo.
- Con n = 4 y una sola misión, es un indicio de repetibilidad del sistema en SITL. No es una evaluación
  estadística ni generaliza a otras misiones.

## 2. Repeticiones nuevas: protocolo

Objetivo: n ≥ 10 ejecuciones de la **demo integrada** (petición → LLM → planes → aprobaciones → SITL), para medir
dos cosas:
- la repetibilidad del vuelo (tabla anterior con más n);
- la estabilidad de la interpretación del modelo: ¿da la misma intención y los mismos planes en cada repetición?

Cada repetición:

```bash
tools/demo_integrada.sh plan            # nueva misión con el LLM; anota mission_dir y los hashes
```

```bash
export EXECUTION_ID=EXE-<12 hex>        # uno nuevo por repetición
```

```bash
tools/demo_integrada.sh fly <mission_dir>   # imprime las 3 aprobaciones; tras aprobar, repetir
```

Al terminar todas, reconstruir el dataset (`tools/build_multivehicle_v1.py`) y repetir la tabla.

Se registra en cada repetición: latencia del modelo, `intent_provenance`, hashes de los planes, `verify`
(N/N), estado por vehículo y métricas. Cada ejecución necesita las **tres aprobaciones de Joel**; el sistema
no se las puede dar a sí mismo.

### 2.1 Primer resultado: estabilidad de la interpretación (sin vuelo)

El 7/12 se repitió 10 veces solo el paso de planificación de la demo integrada, sin vehículos ni aprobaciones
(`supervisor plan --llm-intent`, escenario `sitl_joint_native`). Las 10 repeticiones usaron la misma petición en
castellano, el modelo `qwen3-4b-instruct-64k` en Ollama local y los adaptadores con temperatura 0, su valor por
defecto. Las misiones están en `~/tfg-llm-repetitions/out/` (SUP-20261207T160840Z-… a SUP-20261207T160945Z-…).
Están fuera del repositorio.

| Medida | Resultado (n = 10) |
|---|---|
| Llamadas al modelo correctas | 10/10 (`OK`, HTTP 200, sin reintentos ni respaldo) |
| Intención extraída | idéntica en las 10: 2 drones, 1 rover, 2 sectores aéreos, 3 puntos terrestres, sin volver al origen |
| Respuesta del modelo | mismo SHA-256 en las 10 (`d417cb3e…`) |
| Planes | mismos SHA-256 en las 10: `44210be1…`, `5c605392…`, `89415a0e…` (los del vuelo del 27/11) |
| Estado | `PLANNED_PENDING_APPROVAL` en las 10 |
| Tokens | 142 de entrada y 47 de salida en cada llamada |
| Latencia del modelo | primera 18,3 s (modelo cargándose); siguientes 5,36–5,70 s (media 5,55 s) |

Lectura:
- Con temperatura 0, una petición fija y un modelo ya cargado, la interpretación es reproducible: la misma
  respuesta byte a byte y los mismos planes.
- Esto mide la estabilidad en las condiciones de la demo, no la robustez del modelo. No responde a qué pasa con
  peticiones reformuladas, con otra temperatura o con otros modelos. Esas variaciones son la comparación prevista
  en Opik.
- La primera llamada tarda unas 3 veces más porque Ollama carga el modelo en memoria. En la demo conviene una
  llamada de calentamiento antes.
- Ninguna de estas misiones se ha volado.

### 2.2 Comparación de modelos (sin vuelo), enviada a Opik

Se repitió lo mismo con el modelo de la EETAC (`eetac-llm`, que publica la identidad
`Qwen3-Coder-30B-A3B-Instruct-AWQ`), por UPCLink. Misiones en `~/tfg-llm-repetitions/eetac/`, fuera del
repositorio.

| Modelo | n | Llamadas correctas | Latencia media (mín.–máx.) | Respuestas distintas | Conjuntos de planes distintos |
|---|---|---|---|---|---|
| `qwen3-4b-instruct-64k` (Ollama local) | 10 | 10 | 6,82 s (5,36–18,30) | 1 | 1 |
| `eetac-llm` (servidor EETAC) | 10 | 10 | 0,95 s (0,71–1,82) | 1 | 1 |
| `qwen` (AIDA, HPC; 9/12) | 10 | 10 | 0,86 s (0,74–1,12) | 1 | 1 |

- Los dos modelos dan **la misma respuesta byte a byte** (`d417cb3e…`), con 142 tokens de entrada y 47 de salida,
  y por tanto los mismos planes. Para esta petición la elección de modelo no cambia el resultado.
- La diferencia está en la latencia: el servidor de la EETAC responde unas 6 veces más rápido que el portátil
  (media sin la primera llamada en frío: 5,55 s frente a 0,95 s).
- **AIDA** (`aida-qwen`, `https://aida-hpc.widening.eu`, modelo `qwen`; su `/v1/models` lo sirve desde la ruta
  `Qwen4-35B-A3B-FP8`, identidad declarada por el servidor, no comprobada) se probó el 9/12, cuando el servidor
  volvió a funcionar. Misiones en `~/tfg-llm-repetitions/aida_2026-12-09/` (el intento fallido del 7/12, con el
  servidor caído, queda aparte en `~/tfg-llm-repetitions/aida/` y no cuenta).
- AIDA da **otra respuesta textual** (`d31734e2…`, 157 tokens de entrada y 117 de salida: otra plantilla de chat
  y una salida más larga), siempre la misma en las 10 llamadas, pero **la misma intención interpretada y los mismos
  planes** (`drone_1` `44210be1…`, `drone_2` `5c605392…`, `rover` `89415a0e…`) que los otros dos modelos.
- Latencia de AIDA parecida a la de la EETAC (mediana sin la primera llamada 0,79 s frente a 0,74 s) y sin
  arranque en frío visible. Figura: `docs/figures/fig_latencia_models.svg`.

**Envío a Opik.** `python -m mission_control.tracing.export.opik_model_calls dry-run|send <misiones…>
--experiment intent-stability-2026-12-07`.
- Exporta una traza por misión, con un span LLM nativo que lleva modelo, proveedor y tokens, para que Opik agrupe y
  dibuje la latencia y los tokens por modelo.
- Reutiliza el puente `opik_bridge`: destino fijo, control de salida, registro que nunca reenvía y verificación
  por GET.
- Resultado del 7/12: 20 trazas, HTTP 204 en los dos lotes, **20/20 verificadas** en `joowww/tfg-multiagent-benchmarks`.
- Resultado del 9/12 (AIDA, mismo experimento): 10 trazas, HTTP 204 en los dos lotes, **10/10 verificadas**.
  Lotes: trazas `df1f60f8e7ef…`, spans `08a835f3cd11…` (sha256 completos en el registro del envío).
- Evidencia en `multiagent/benchmark/opik_imports/joowww__tfg-multiagent-benchmarks/model_calls_2026-12-07/` y
  `model_calls_2026-12-09_aida/` (simulacro con los cuerpos exactos y registro del envío).
- En Opik: filtrar por la etiqueta `experiment:intent-stability-2026-12-07` y agrupar por `model:`.

Las 20 trazas del 7/12 ya llevan la autorización de Joel (commit `5e01e6744`).

ACCIÓN NECESARIA DE JOEL: anotar tu autorización del envío de AIDA del 9/12 en `ledger.json`, en el campo
`authorization` de las 10 trazas `01a25a00-…`, igual que hiciste con las del 7/12. Hasta entonces falla `tests/test_multiagent_opik_phase2.py::test_e07_is_excluded_untouched_and_still_verified`,
que exige que toda traza enviada tenga autorización anotada. El sistema no puede escribirla por ti.

## 3. Panel de Opik

- Cada ejecución ya genera `observability/opik_dry_run.json` (estado `DRY_RUN_NOT_SENT`, proyecto
  `tfg-multiagent`): trazas del coordinador con `RUN_START`, aprobaciones, `EXECUTE` y `RESULT`, y spans por
  vehículo.
- Enviar a Opik significa publicar datos en un servicio externo. Hace falta la clave `OPIK_API_KEY` y la
  autorización explícita de Joel. El envío anterior (E07, 4/11) se hizo así.
- Propuesta de panel (proyecto `tfg-multiagent`):
  - una traza por ejecución;
  - filtros por `global_status` y por vehículo;
  - duración por vehículo;
  - latencia del modelo en la interpretación (span `supervisor_intent`);
  - recuento de rechazos por motivo.

ACCIÓN NECESARIA DE JOEL:
1. Decidir cuándo hacer las repeticiones. Cada una pide 3 aprobaciones y unos 3 minutos de SITL.
2. Autorizar el envío a Opik de las ejecuciones (qué ejecuciones y a qué workspace) y exportar `OPIK_API_KEY` en tu
   terminal.
