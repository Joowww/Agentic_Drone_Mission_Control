# DroneLab: emplazamiento provisional desde un mapa (8/12/2026)

**Provisional. No sirve para volar.** Son las esquinas de la valla «Drone Research Laboratory» de OpenStreetMap
(way 1116242296, `barrier=fence`, dibujada en 2022), no lecturas tomadas en el DroneLab.

| Dato | Valor | Origen |
|---|---|---|
| Valla | 89,8 × 47,5 m, eje largo a 73,2° del norte | OpenStreetMap |
| Centro | 41,2763924, 1,9886747 | calculado |
| Coordenada histórica de otro TFG | a 10 m del centro | prompt de Codex |
| Punto de Google Maps de Joel | 180 m al oeste, en el parque | enlace de Joel |
| Altura de la red | 15 m | TFG de 2024 y prensa; no medida |

La valla de OSM puede ser la valla exterior: la red puede ser más pequeña (las fuentes dan 33 × 72 m y
80 × 40 m). Los planes dejan 6 m hasta la valla, pero eso no garantiza que estén dentro de la red.

Ficheros:
- `readings.json`: lecturas de partida (`tfg.site-readings/1`), con el origen de cada esquina;
- `dronelab.site.json`: emplazamiento generado, en estado `MEASURED_UNVERIFIED`;
- `plans/`: planes de los dos drones;
- `plan_check.txt`: resultado de la comprobación, `REVIEW_REQUIRED`;
- `dronelab_provisional.geojson`: para verlo sobre el mapa por satélite.

ACCIÓN NECESARIA DE JOEL:
1. Abrir `dronelab_provisional.geojson` en https://geojson.io (o en Google Earth) y comprobar sobre el satélite
   si el rectángulo rojo coincide con la red.
2. Si no coincide, corregir las cuatro esquinas en `readings.json`, con clic derecho sobre cada esquina de la red
   en Google Maps, y regenerar:
   `mission-control dronelab site --readings evaluation/dronelab_desk_survey_2026-12-08/readings.json --out evaluation/dronelab_desk_survey_2026-12-08/dronelab.site.json`
3. No ejecutar `dronelab confirm` con estos datos: el emplazamiento verificado debe salir de las lecturas con el
   dron en el DroneLab.
