# v2.0.0 — notas de la versión

Etiqueta `v2.0.0`, puesta el 9/12/2026 después del vuelo SITL de la demo integrada. Cambios desde `v1.1.0`
(30/11/2026) hasta `main` del 9/12/2026.

## Qué cambia para quien lo usa

- **Un solo paquete y una sola orden.** Todo el código vive en `src/mission_control/` (149 módulos movidos) y se
  instala con `pyproject.toml`. Todas las herramientas cuelgan de `mission-control <subcomando>`.
- **Aprobación del operador para REAL_SITL (D7-4a).** `mission-control supervisor approve` escribe el registro de
  aprobación que exige el coordinador, ligado a la misión, al `.plan`, al vehículo y a una única ejecución.
  Sustituye la firma Ed25519, que en este equipo estaba desactivada.
- **Demo integrada.** Cubre de la petición en lenguaje natural al vuelo SITL: modelo, supervisor, validación,
  comprobación de enjambre, aprobaciones y reverificación.
- **`plan-check`.** Comprueba sin conexión si un conjunto de `.plan` sirve para drones reales: formato, home,
  altitudes, geovalla, emplazamiento y separación.
- **`dronelab`.** Genera el emplazamiento del DroneLab a partir de las esquinas medidas, con las lecturas como
  evidencia y la confirmación explícita de Joel. A partir de él genera los planes de dos drones y el escenario
  del supervisor. Incluye un emplazamiento provisional sacado de la imagen de satélite.
- **Visor rediseñado.** Estilo de estación de tierra con una ficha de vuelo por vehículo, registro ordenado por
  fecha, títulos legibles, interfaz en castellano, catalán e inglés y tema claro u oscuro. Sigue siendo de solo
  lectura.
- **Comparación de modelos en Opik.** `opik_model_calls` exporta las llamadas de planificación. Se comparan Qwen3-4B
  local, el modelo de la EETAC y el de AIDA: 10 repeticiones de cada uno, verificadas en Opik.

## Qué cambia por dentro

- Prueba de capas con trinquete: hay 20 excepciones conocidas y falla si aparece una nueva.
- Las fijaciones por bytes se sustituyen por contratos y por el commit revisado (D7).
- Se retiran 51 módulos sin uso de las líneas históricas.

## Verificación

- Suite completa: unas 7.300 pruebas.
  - 3 fallos que dependen de la carga de la máquina, y pasan al relanzarlos solos.
  - 36 pruebas omitidas.
- Vuelo SITL de regresión `EXE-56f75ae9a6e9` (7/12): 3/3 `COMPLETED`, reverificación 22/22.
- Vuelo SITL de la demo integrada `EXE-6a1dc260ad12` (9/12, 10:58–11:00 UTC): misión
  `SUP-20261207T152340Z-b25db4de8c`, planificada a partir de la intención que interpretó el modelo local. Las tres
  aprobaciones del operador las escribió Joel. Resultado: 3/3 `COMPLETED`, reverificación 22/22, velocidades dentro
  de los límites del plan. Los detalles están en `docs/DEMO_INTEGRADA.md`.

## Después de esta versión

- Migración a Python 3.14 (entorno, dependencias e imágenes `deploy/app` y `deploy/planner`), autorizada por Joel el
  9/12 para después del vuelo. Hecha en `v2.1.0` (`docs/RELEASE_NOTES_v2.1.0.md`).
