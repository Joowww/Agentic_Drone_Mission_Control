# Demo integrada (tarea 5)

## Qué es

La demo integrada enseña **la cadena completa en una sola sesión**, empezando por una frase en lenguaje natural y
terminando con vehículos que vuelan en simulación:

```
petición en lenguaje natural
  → el modelo de lenguaje local (qwen3-4b en Ollama) interpreta la intención
  → el supervisor reparte tareas y los agentes de dron y de rover proponen sus planes
  → validación determinista (por vehículo y global: cobertura, separación, dependencias)
  → comprobación de enjambre real (`plan-check`, informativa)
  → el operador aprueba cada vehículo (3 registros ligados a los hashes y a la ejecución)
  → ArduPilot SITL: 2 ArduCopter en paralelo y el ArduRover después (contenedor sin red)
  → re-verificación desde los ficheros registrados
  → visor web y, opcionalmente, reproducción para SafeFlight
```

Se distingue de lo que ya se había hecho por un motivo. El vuelo del 7/12 ejecutó una misión planificada el 27/11
sin modelo de lenguaje. La demo integrada planifica una misión **nueva** con el modelo y vuela esa misma misión.

## Estado a 9/12/2026

| Paso | Estado |
|---|---|
| 1-3. Petición → LLM → planes → validación → `plan-check` | **Hecho** (15:23 UTC). Misión `SUP-20261207T152340Z-b25db4de8c`, intención `MODEL_INTENT` de `qwen3-4b-instruct-64k` (ollama-local, 54,6 s, 142 + 47 tokens), 3/3 planes validados (PASS) |
| 4. Aprobaciones del operador | **Hecho** (9/12, 10:57 UTC). Joel escribió las tres (`OPERATOR_CLI`, D7-4a), ligadas a `EXE-6a1dc260ad12` y válidas 30 min |
| 5-6. Vuelo SITL y verificación | **Hecho** (9/12, 10:58–11:00 UTC). `EXE-6a1dc260ad12`: 3/3 `COMPLETED`, reverificación 22/22 |
| 7. Visor | Disponible; la ejecución aparece enlazada a su misión |

## Resultado del vuelo (9/12/2026)

Contenedor sin red (solo `lo`), 2 ArduCopter y 1 ArduRover en ArduPilot SITL. Antes de aprobar se comprobó que los
tres `.plan` de la copia de ejecución eran idénticos a los validados (`44210be1…`, `5c605392…`, `89415a0e…`, PASS).

| Vehículo | Resultado | Recorrido | En misión | v máx / límite (m/s) | Llegada a los puntos (m) | Aterrizaje (m) |
|---|---|---|---|---|---|---|
| Dron 1 | `COMPLETED` | 68,0 m | 47,6 s | 3,10 / 3,33 | 0,82 · 0,69 | 0,04 |
| Dron 2 | `COMPLETED` | 67,8 m | 51,5 s | 2,56 / 2,78 | 0,67 · 0,78 | 0,08 |
| Rover | `COMPLETED` | 15,2 m | 42,9 s | 0,44 / 0,50 | 0,51 · 0,57 · 0,57 | — (parada y desarmado) |

- Los dos drones arrancaron a la vez (10:59:05) y terminaron a las 10:59:49 y 10:59:53. El rover arrancó a las
  10:59:53, en cuanto acabó el dron 2, porque su zona queda a 4,11 m de la del dron 2 (menos de los 8,5 m exigidos
  entre aire y tierra). Terminó a las 11:00:34.
- Ejecución completa: 2 min 8 s, con 24 eventos encadenados y todos los vehículos desarmados al final.
- Carpeta de la ejecución, fuera del repositorio: `~/tfg-multivehicle-demo-runs/runs/SUP-20261207T152340Z-b25db4de8c__EXE-6a1dc260ad12`.
- Las declaraciones de texto de las tres aprobaciones se quedaron con el texto de ejemplo de la guía («ESCRIBE AQUÍ
  LO QUE HAS REVISADO…»). Las aprobaciones son válidas, porque D7-4a liga el registro a los hashes y a la
  ejecución y el texto es libre. Aun así, ese texto no se debe citar como una revisión escrita.
- Las cifras coinciden prácticamente con las del vuelo de regresión del 7/12 (`EXE-56f75ae9a6e9`). Es lo esperado:
  los planes son idénticos byte a byte. La diferencia entre las dos ejecuciones es de dónde salen los planes: aquí
  vienen de una petición nueva interpretada por el modelo.

**Resultado relevante:** los tres `.plan` generados a partir de la interpretación del modelo son idénticos byte a byte
a los de la misión del 27/11 (`44210be1…`, `5c605392…`, `89415a0e…`). El modelo solo aporta la intención. Si la
intención es la misma, el resto de la cadena es determinista y reproducible. Esto es lo que se busca: el modelo
no puede introducir coordenadas ni límites que no hayan pasado los validadores.

`plan-check` da `NOT_FIT_FOR_REAL_SWARM` por los mismos motivos que en `VALIDEZ_PLAN_ENJAMBRE_REAL.md`
(ubicación SITL y huella de 30 m). Es lo esperado en SITL. No bloquea el vuelo simulado.

## Cómo se ejecuta

Paso de planificación (sin vehículos; requiere Ollama en `127.0.0.1:11434`):

```bash
tools/demo_integrada.sh plan
```

Vuelo (necesita Docker y la imagen `tfg/safeflight-sitl-base:2026-11-26`):

```bash
export EXECUTION_ID=EXE-<12 hex>
```

```bash
tools/demo_integrada.sh fly /home/joelm/tfg-supervisor-runs/out/SUP-20261207T152340Z-b25db4de8c
```

La primera vez, `fly` no arranca nada: imprime las tres órdenes `supervisor approve` y termina con código 4. El
operador revisa los planes, ejecuta las tres aprobaciones y repite `fly` con el **mismo** `EXECUTION_ID`. Al
terminar se imprime `verify: COMPLETED verified N / N` y la ejecución aparece en el visor, enlazada a su misión.

## Qué demuestra y qué no

- Demuestra que una petición en lenguaje natural llega a autopilotos ArduPilot reales en simulación, pasando por
  validación determinista y aprobación humana, y que todo queda registrado y re-verificable.
- No es un vuelo físico. No demuestra que los planes sirvan en el DroneLab (véase la tarea 2). Tampoco evalúa la
  calidad del modelo con peticiones diferentes: eso corresponde a las repeticiones (tarea 7).
