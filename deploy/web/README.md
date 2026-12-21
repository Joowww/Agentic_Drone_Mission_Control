# SafeFlight Planner en tu ordenador

El Planner es una página web para dibujar misiones de drones y rovers en cualquier sitio y exportar un `.plan` por
vehículo. Esos `.plan` se cargan después en SafeFlight Desktop (simulador o dron real) o en QGroundControl.

Hay dos formas de tenerlo: con Docker (lo más fácil) o instalando Python. En las dos se abre en
**http://127.0.0.1:8765**.

## Forma 1: con Docker

Necesitas [Docker Desktop](https://docs.docker.com/get-docker/) (Windows o Mac) o Docker Engine (Linux) y Git.

```bash
git clone https://github.com/Joowww/Agentic_Drone_Mission_Control.git
cd Agentic_Drone_Mission_Control
docker compose up -d
```

La primera vez construye la imagen (unos 300 MB, un par de minutos). Después abre http://127.0.0.1:8765.

- **Dónde quedan las misiones:** en la carpeta `planner_missions/planner/` del repositorio. Cada misión tiene una
  carpeta `PLN-…` con sus versiones (`v1.json`, `v2.json`…) y los `.plan` de cada versión (`v1_plans/`…). La página
  muestra la ruta de dentro del contenedor (`/data/planner/…`); en tu ordenador es la misma ruta dentro de
  `planner_missions/`.
- **Pararlo:** `docker compose down`. Las misiones no se borran.
- **Actualizarlo:** `git pull` y `docker compose up -d --build`.
- **Ver qué pasa si algo falla:** `docker compose logs`.
- **Linux:** si tu usuario no es el 1000, arráncalo con `UID=$(id -u) GID=$(id -g) docker compose up -d` para que
  las misiones se guarden con tu usuario.

## Forma 2: sin Docker

Necesitas Linux, Mac o Windows con WSL (no funciona en el Python de Windows), Python 3.14 y Git.

```bash
git clone https://github.com/Joowww/Agentic_Drone_Mission_Control.git
cd Agentic_Drone_Mission_Control
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip install -e . --no-deps
.venv/bin/mission-control viewer --console --port 8765
```

Las misiones se guardan en `~/tfg-supervisor-runs/planner/` (otra carpeta con la variable `TFG_PLANNER_OUT`). Para pararlo, Ctrl+C.

## Qué funciona en cada forma

| | Docker | Sin Docker |
|---|---|---|
| Dibujar tareas, comprobar tiempos y cruces, exportar `.plan` | sí | sí |
| Buscar lugares, terreno (ICGC) y espacio aéreo (ENAIRE) | sí, con internet | sí, con internet |
| «Pedirlo con texto» con un modelo de lenguaje | no | sí, con Ollama o una credencial |
| Probar en simulación, Gazebo, vuelos de la demo | no | sí, con ArduPilot SITL instalado |

## Avisos

- Abre siempre **127.0.0.1**, no `localhost`: la página solo acepta órdenes que llegan por esa dirección.
- El servidor solo se publica en tu propio ordenador; nadie de la red puede abrirlo.
- Que el Planner no avise de nada no autoriza un vuelo. Antes de volar hay que mirar el espacio aéreo en el mapa
  oficial de ENAIRE (https://drones.enaire.es) y cumplir las normas del sitio. En el DroneLab de la EETAC el techo es
  de 10 m.
- El botón «Instalar» del navegador (aplicación PWA) funciona en las dos formas, desde http://127.0.0.1:8765.
