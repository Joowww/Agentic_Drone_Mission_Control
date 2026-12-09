# ¿Sirven nuestros `.plan` para un enjambre real? (tarea 2)

Fecha: 7/12/2026 · comprobación **offline** de ficheros; no se ha volado nada.

## Pregunta

Los vuelos SITL (28/11 y 7/12) demuestran que los autopilotos ArduPilot ejecutan los `.plan` que genera el sistema.
No demuestran que esos mismos ficheros se puedan cargar en dos drones reales y volar juntos en el DroneLab de la
EETAC. Con vehículos reales cambian tres cosas: el lugar (coordenadas reales y recinto con red), el espacio
compartido (los dos drones a la vez) y la contención (geovalla).

## Herramienta

`mission-control plan-check A.plan B.plan [--site site.json] [--cage 33x72x15] [--json]`
(`src/mission_control/safety/swarm_plan_check.py`, 7 tests en `tests/test_swarm_plan_check.py`).

| Ámbito | Comprobaciones |
|---|---|
| Cada plan | formato QGroundControl; ArduPilot multirrotor; home declarado; empieza con TAKEOFF; termina con LAND/RTL; altitudes relativas al home; altitud ≥ 1 m (mínimo de SafeFlight); velocidad fijada con DO_CHANGE_SPEED; geovalla presente; georreferenciado fuera del emplazamiento por defecto de SITL |
| Emplazamiento medido (`tfg.site/1`) | home dentro de una zona de despegue; toda la ruta dentro del perímetro con margen; fuera de las exclusiones aéreas; bajo el techo con margen. Con la plantilla sin medir el resultado es `NOT_CHECKABLE` |
| Recinto (solo medidas) | la huella del enjambre cabe en L×A con margen en alguna orientación; altura bajo el techo. Es una comprobación de dimensiones, no de posición |
| Enjambre | homes separados; distancia horizontal mínima entre rutas (solo espacial: si es menor que el umbral, `REQUIRES_SEQUENCING`, no pueden volar a la vez); misma referencia de altura |

Cada comprobación da `PASS`, `FAIL`, `WARN`, `NOT_CHECKABLE` o `REQUIRES_SEQUENCING`. El veredicto es
`NOT_FIT_FOR_REAL_SWARM`, `REVIEW_REQUIRED` o `CHECKS_PASSED`, y ninguno es una autorización de vuelo.
Los umbrales por defecto son propuestas pendientes de confirmar con el DroneLab: margen 3 m, separación entre
homes 5 m y separación entre rutas 5 m.

## Resultado con los planes del vuelo SITL del 7/12

Planes `drone_1.plan` (sha256 `44210be1…`) y `drone_2.plan` (`5c605392…`) de la misión
SUP-20261127T190007Z-6ce40de7ee, contra las medidas del DroneLab (recinto con red de 33 × 72 × 15 m, dato
tomado del TFG «Control de múltiples drones en el DEE», 2024). Evidencia:
`evaluation/swarm_plan_check_2026-12-07/`.

| Comprobación | Resultado |
|---|---|
| Formato, autopiloto, TAKEOFF…LAND, altitudes relativas de 5 m, DO_CHANGE_SPEED (3,33 y 2,78 m/s) | PASS en los dos planes |
| SafeFlight de Juan (`parse_plan_bytes`, a5faa39, Python 3.14) | aceptados (`PENDING`) sin errores ni avisos, y también `rover.plan` |
| Geovalla en el `.plan` | **WARN**: no llevan geovalla |
| Ubicación | **FAIL**: home a 21 m de CMAC (Canberra), la ubicación por defecto de SITL |
| Huella del enjambre frente a 33 m de anchura | **FAIL**: 30 × 30 m; con 3 m de margen por lado hacen falta 36 m |
| Altura frente a 15 m | PASS (5 m) |
| Homes separados | PASS (30 m) |
| Rutas separadas | PASS (10 m como mínimo, en los puntos (−5, 15) y (5, 15)) |
| Referencia de altura común | PASS |

**Veredicto: `NOT_FIT_FOR_REAL_SWARM`.** Los ficheros son correctos como misiones de ArduPilot, pero tal como
están no sirven para el DroneLab.

## Qué falta para que sirvan

1. **Medir el DroneLab** y rellenar `missions/sites/dronelab.template.site.json`: coordenadas WGS84 del
   origen, orientación del eje, AMSL del suelo, polígono del perímetro, zonas de despegue, obstáculos y techo.
   Sin estos datos el sistema no inventa coordenadas: la plantilla da `NOT_CHECKABLE`.
2. **Regenerar los planes sobre ese emplazamiento.** El planificador ya instancia escenarios sobre un
   `tfg.site/1` (`planning/scenario_instance.py`), así que no hace falta código nuevo. La huella debe caber en
   33 m con margen; por ejemplo, sectores de 30 m a lo largo de los 72 m, o reducir el lado a ≤ 27 m.
3. **Geovalla.** Hay dos opciones: añadir la geovalla del recinto en el `.plan` (QGC `geoFence.polygons`), o
   comprobar en cada dron los parámetros `FENCE_ENABLE`, `FENCE_TYPE`, `FENCE_ALT_MAX` y `FENCE_RADIUS` antes del
   vuelo. SafeFlight cuenta las geovallas, pero aún no las valida.
4. **Simultaneidad.** Los dos drones vuelan a la vez en SITL con 10 m de separación mínima entre rutas. Para un
   vuelo real conviene un umbral acordado con el DroneLab y, si no se cumple, volar en secuencia. El coordinador
   ya admite dependencias `after … COMPLETED`.
5. **Identidad.** `SYSID_THISMAV` distinto en cada dron. No está en el `.plan`; se comprueba en el autopiloto.

ACCIÓN NECESARIA DE JOEL: conseguir las medidas del DroneLab (punto 1) con Juan o con el responsable del
laboratorio, y confirmar los umbrales de margen y de separación.

**Estado a 9/12 (provisional).** `evaluation/dronelab_desk_survey_2026-12-08/` tiene un emplazamiento sacado de
un mapa: Joel marcó a mano en Google Maps (satélite) los postes de las cuatro esquinas de la red, que dan
75,0 × 34,4 m, coherente con los 33 × 72 m. El emplazamiento está en `MEASURED_UNVERIFIED`, los planes de los dos
drones dejan ≥ 6 m hasta la red y 8 m entre rutas, y `plan-check` da `REVIEW_REQUIRED`, con el único aviso de
emplazamiento no verificado. `mission-control dronelab scenario` genera además el escenario del supervisor sobre
ese emplazamiento (dos drones, una mitad cada uno, sin rover); el supervisor planifica `PLANNED`, pero su `.plan`
aún no lleva geovalla. Sirve para preparar la visita, no para volar: las esquinas se vuelven a leer con el
dron siguiendo el procedimiento de abajo.

## Procedimiento en el DroneLab (revisado el 7/12 por la noche)

Herramienta: `mission-control dronelab` (`src/mission_control/scenarios/dronelab.py`, tests en `tests/test_dronelab.py`).

**Una sola fuente.** La posición y el tamaño del recinto solo están en el emplazamiento `tfg.site/1`
(`missions/sites/dronelab.site.json` cuando exista). Los planes, sus geovallas y `plan-check` salen de ahí. El
código ya no supone ningún tamaño, porque las fuentes no coinciden: 33 × 72 × 15 m según el TFG de 2024,
80 × 40 × 15 m según la prensa y 80 × 45 m según otra nota. Por eso se miden las cuatro esquinas.

**Decisiones de Joel (7/12):**
1. Se leen las cuatro esquinas. Con dos sigue funcionando, pero entonces la anchura es un valor declarado
   (`--width`) y el emplazamiento lo dice.
2. Las lecturas en bruto se guardan como evidencia y el emplazamiento se genera a partir de ellas.
3. El margen respecto a la red (3 m) y la separación entre drones (5 m) son parámetros de las comprobaciones,
   no del emplazamiento. Si el laboratorio tiene límites propios obligatorios, como una altura máxima, sí van en el
   emplazamiento, y se aplica el más restrictivo.
4. Quien declara el emplazamiento como verificado es Joel. El sistema nunca lo hace por su cuenta.

**En el DroneLab (método A, principal).**
1. Copiar `missions/sites/dronelab.readings.template.json` a `evaluation/dronelab_survey_<fecha>/readings.json`.
2. Con el dron **desarmado**, ir a cada esquina, al pie de la red: A y B en un **lado largo**, y después C y D
   siguiendo la red. En cada esquina, esperar al fix 3D y anotar lo que muestra SafeFlight o QGroundControl:
   latitud, longitud, altitud, tipo de fix, satélites y HDOP. Hacer dos lecturas y una foto.
3. Anotar también:
   - la altura de la red y el límite de altura del laboratorio, si lo hay;
   - si se permiten vuelos simultáneos y con qué separación;
   - los obstáculos interiores y dónde se despega.
4. Generar el emplazamiento, los planes, y comprobarlos:

```bash
mission-control dronelab site --readings evaluation/dronelab_survey_<fecha>/readings.json --out missions/sites/dronelab.site.json
mission-control dronelab plans --site missions/sites/dronelab.site.json --out dronelab_plans
mission-control plan-check dronelab_plans/drone_1.plan dronelab_plans/drone_2.plan --site missions/sites/dronelab.site.json
```

`site` avisa (código 3) si las lecturas no cuadran:
- lados opuestos o diagonales que difieren más de lo esperable;
- A–B no es el lado largo;
- falta la altura;
- alguna lectura es débil: fix no 3D, menos de 8 satélites o HDOP mayor que 1,5.

El emplazamiento queda `MEASURED_UNVERIFIED`, y `plan-check` lo marca como WARN.

**Confirmación (solo Joel).** Revisar las esquinas en un mapa y, si son correctas:

```bash
mission-control dronelab confirm --site missions/sites/dronelab.site.json --by "Joel Moreno" --i-confirm-the-measurements --out missions/sites/dronelab.site.json
```

- Pasa a `VERIFIED_DECLARED` y registra quién, cuándo y el SHA-256 del fichero revisado (`provenance.declared_*`).
- Un emplazamiento `VERIFIED_DECLARED` sin `declared_by` se rechaza: `validate_site` da error y `plan-check` da FAIL.
- `confirm` no autoriza ningún vuelo. Las aprobaciones del operador siguen siendo un paso aparte.

**Métodos de respaldo.**
- **B:** las esquinas se marcan en un mapa por satélite, con `--source satellite` (incertidumbre de 5 m).
- **C:** `dronelab rehome --plan … --home LAT,LON,ALT [--rotate-deg D]` traslada un plan al punto de despegue real,
  sin emplazamiento.

**Distribución de la misión (calculada a partir del emplazamiento).**
- Se toma el rectángulo interior a las cuatro esquinas, a 3 m de la red, y se divide en dos mitades a lo largo
  del lado largo, separadas 2 m.
- Cada dron tiene su mitad y su geovalla de inclusión en el `.plan`.
- Cada ruta es un rectángulo a 3 m dentro de su mitad, a 5 m de altura y 2 m/s.
- Cada dron despega a 3 m del borde de su mitad.

Con esquinas de prueba de 33 × 72 y de 40 × 80 m, en cuatro orientaciones, `plan-check` da PASS en todo menos en
«emplazamiento medido» (WARN). Después de `confirm`, el veredicto es `CHECKS_PASSED`, que tampoco es una
autorización de vuelo.

**Pendiente: misión en lenguaje natural sobre el DroneLab.** El supervisor ya lee un emplazamiento a través del
contexto de su escenario (`site_path`). Falta crear el escenario del DroneLab: qué puntos de interés,
qué flota (drones reales, rover en simulación) y qué límites. Esto se hará cuando exista el emplazamiento medido,
para no inventar puntos.
