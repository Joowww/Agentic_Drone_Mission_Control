# Correcciones y ejecuciones del 28/11/2026

`README.md`, `ANNOTATIONS.json` y `SHA256SUMS` del 27/11 no se modifican. Este archivo y
`ANNOTATIONS.2026-11-28.json` (que el visor lee primero) los corrigen y amplían; `SHA256SUMS.2026-11-28` fija los
archivos nuevos.

- **Corrección:** `EXE-0c16b23d00c1` no respetó los límites absolutos de velocidad de los drones (3,44 > 3,33 y
  2,83 > 2,78 m/s); solo la tolerancia de 1,2 × límite + 0,2 m/s. La tabla de `README.md` dice «límites de velocidad
  respetados»: es incorrecto.
- `EXE-d068372b60b9`: ejecución conjunta válida con el coordinador endurecido de staging (backend REAL_SITL acreditado,
  contrato de finalización `CONFIRMED_OBSERVATIONS` para ambos drones), consigna al 90 % del límite (3,12 / 2,55 /
  0,44 m/s, `WITHIN_LIMIT`) y pre-admisión de solo lectura del rover mientras vuelan los drones.
- `EXE-b92190fd22b7`: caída del supervisor con persistencia incremental: `run.partial.json` y `run.recovered.json`
  (drones INTERRUPTED, rover NOT_STARTED), con los registros de los observadores pasivos en `observe/`.
