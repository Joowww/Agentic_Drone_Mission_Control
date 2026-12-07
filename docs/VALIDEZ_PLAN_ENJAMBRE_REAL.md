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

## Procedimiento en el DroneLab (añadido el 7/12)

Herramienta: `mission-control dronelab` (`src/mission_control/scenarios/dronelab.py`, tests en `tests/test_dronelab.py`).
Las medidas del recinto (33 × 72 × 15 m) son las del TFG de 2024. Lo que falta es **dónde está** el recinto. Hay
tres formas de averiguarlo; la A es la principal y la B y la C son de respaldo.

**A · Con el dron en el recinto (principal).**
1. Encender el dron en una esquina A, en un extremo de un lado largo. Esperar al pre-arm, que en el DroneLab el dron
   hace solo, y anotar la latitud, la longitud y la altitud que muestra SafeFlight o QGroundControl.
2. Repetir en la esquina B, en el otro extremo del **mismo** lado largo.
3. Generar el emplazamiento y los planes, y comprobarlos:

```bash
mission-control dronelab site --corner-a LAT,LON,ALT --corner-b LAT,LON,ALT --source drone --side right --out dronelab.site.json
mission-control dronelab plans --site dronelab.site.json --out dronelab_plans
mission-control plan-check dronelab_plans/drone_1.plan dronelab_plans/drone_2.plan --site dronelab.site.json --cage 33x72x15
```

El parámetro `--side` indica en qué lado queda el recinto mirando de A hacia B: `right` (derecha) o `left` (izquierda).
Si A–B no mide unos 72 m, la orden avisa: las lecturas o las esquinas están mal.

**B · Con un mapa por satélite (respaldo).** Se hace igual, pero las esquinas se marcan en un mapa y se usa
`--source satellite`. La incertidumbre queda registrada como 5 m frente a los 2 m de la opción A.

**C · Desde el punto de despegue real (respaldo, sin emplazamiento).** Se coloca cada dron donde va a despegar,
se lee su posición y se traslada el plan a ese punto. Si se conoce el ángulo del recinto, también se puede girar:

```bash
mission-control dronelab rehome --plan dronelab_plans/drone_1.plan --home LAT,LON,ALT [--rotate-deg D] --out drone_1.real.plan
```

**Distribución de la misión.**
- Cada dron tiene la mitad del recinto a lo largo de los 72 m y **su propia geovalla** de inclusión dentro del
  `.plan`.
- Despegues a 15 m el uno del otro.
- Rutas a 9 m de separación como mínimo y a 3 m de la red como mínimo.
- 5 m de altura y 2 m/s.

Con esquinas de prueba, en cuatro orientaciones, `plan-check` da PASS en todo menos en «emplazamiento medido»
(WARN, porque una lectura no es una verificación). El lector de SafeFlight acepta los planes y avisa de que aún no
valida las geovallas.
