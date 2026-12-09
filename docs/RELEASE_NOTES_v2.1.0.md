# v2.1.0 — notas de la versión

Etiqueta `v2.1.0`, puesta el 9/12/2026. Cambio desde `v2.0.0`: el proyecto pasa a Python 3.14.

## Qué cambia para quien lo usa

- **Python 3.14.** `pyproject.toml` exige `>=3.14`. Verificado con CPython 3.14.7. Ubuntu 24.04 no lo incluye; se
  puede instalar con `uv python install 3.14` y crear el entorno con `python3.14 -m venv .venv`.
- **Mismas dependencias.** `constraints-verified.txt` no cambia: las mismas versiones se instalan sin cambios en 3.14.7.
- **Imágenes.** `tfg/app:2026.12.09` y `tfg/planner:2026.12.09` llevan CPython 3.14.7 de python-build-standalone
  20260901 (variante `install_only_stripped`, comprobada por sha256), extraído en una etapa aparte. La imagen de la
  aplicación ocupa 434 MB (la de 3.12, 344 MB; sin quitar los símbolos de depuración ocupaba 1,07 GB). Hermes, dentro
  del planificador, conserva el build que fija su propio lock.

## Verificación

- Batería completa en 12 particiones paralelas con 3.14.7: unas 6.900 pruebas pasan. Fallan entre 1 y 16 pruebas de
  temporización (rover, batería multiagente, agrícola) según la carga del equipo; todas pasan ejecutadas solas.
- Comparación con la misma carga: 12 copias paralelas de `tests/test_rover_pulse_integration.py` fallan igual en 3.12.3
  y en 3.14.7 (21 a 24 de 33 por copia). Es sensibilidad a la carga de esas pruebas, no un cambio de Python.
- Humo de las imágenes: `python3 -V` = 3.14.7, `mission-control --help` en `app` y `hermes_home.py status` en
  `planner`, sin red.

## Qué no cambia

- Las evidencias selladas (`evaluation/`, ejecuciones SITL, conjuntos de datos) siguen registrando Python 3.12.3, que
  es con lo que se produjeron. No se han reescrito.
- ROS 2 y Gazebo siguen con el Python 3.12 del sistema; el `.venv` del proyecto no los importa.
- El entorno anterior queda en `.venv-py312` (no versionado) por si hay que comparar.
