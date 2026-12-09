# Cómo trabajar en el repositorio

## Entorno

```bash
python3.14 -m venv .venv     # Python 3.14 (p. ej. uv python install 3.14)
.venv/bin/python -m pip install -r requirements-dev.txt -c constraints-verified.txt
.venv/bin/python -m pip install -e . --no-deps      # instala el paquete mission_control y la orden mission-control
```

Sin la instalación editable, basta con `PYTHONPATH=.:src`.

## Dónde va el código nuevo

- Dentro de `src/mission_control/`, en la capa que le corresponde (ver [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)).
- Un módulo solo importa capas de rango menor o igual. `tests/test_layers.py` falla con cualquier dependencia nueva hacia arriba.
- Rutas del proyecto: `mission_control.paths.PROJECT_ROOT`, nunca `Path(__file__).parents[n]`.
- Un subproceso que necesite el paquete sin instalarlo usa `PYTHONPATH=mission_control.paths.pythonpath()`.
- Una herramienta nueva para el operador se añade como subcomando en `mission_control/interfaces/cli/main.py`.

## Pruebas

```bash
.venv/bin/python -m pytest -q
```

Algunas pruebas leen evidencias locales que git ignora (`tests/local_artifact_tests.txt`). En un clon limpio se
saltan con un motivo explícito; no indican una regresión.

## Evidencias

Nada de `evaluation/`, `results/` ni de los conjuntos de datos sellados se reescribe para que pase una prueba. Si una
evidencia nombra un fichero por una ruta anterior a la 2.0, se resuelve con `mission_control.paths.source_path()`.

## Commits

Conventional Commits (`feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `build:`), en inglés y en imperativo.
