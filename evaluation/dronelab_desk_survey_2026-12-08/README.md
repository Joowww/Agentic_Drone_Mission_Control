# DroneLab: emplazamiento provisional desde un mapa (8–9/12/2026)

**Provisional. No sirve para volar.** No son lecturas tomadas en el DroneLab.

- **9/12 (versión actual):** Joel marcó a mano en Google Maps (vista de satélite) el poste de cada esquina de la
  red. Resultado: **75,0 × 34,4 m** (lados 77,0 / 33,6 / 72,8 / 35,1 m), eje largo a 73,5° del norte. Cuadra con
  los 33 × 72 m del TFG de 2024. Las esquinas quedan entre 8 y 11 m hacia dentro de la valla de OSM.
- **8/12 (primera versión):** esquinas de la valla «Drone Research Laboratory» de OpenStreetMap (way 1116242296,
  `barrier=fence`, 2022), de 89,8 × 47,5 m. Era la valla exterior; se conservan en las notas de cada esquina.

| Dato | Valor | Origen |
|---|---|---|
| Red (esquinas de Joel) | 75,0 × 34,4 m, eje largo a 73,5° del norte | Google Maps, satélite, a mano |
| Valla exterior | 89,8 × 47,5 m | OpenStreetMap |
| Centro | 41,2763924, 1,9886747 | calculado |
| Coordenada histórica de otro TFG | a 10 m del centro | prompt de Codex |
| Punto de Google Maps de Joel | 180 m al oeste, en el parque | enlace de Joel |
| Altura de la red | 15 m | TFG de 2024 y prensa; no medida |

Las esquinas marcadas sobre una foto aérea tienen error de unos pocos metros (inclinación de la imagen, postes
altos). Los planes dejan al menos 6 m hasta la red y 8 m entre rutas; `plan-check` solo avisa de que el
emplazamiento no está verificado.

Ficheros:
- `readings.json`: lecturas de partida (`tfg.site-readings/1`), con el origen de cada esquina;
- `dronelab.site.json`: emplazamiento generado, en estado `MEASURED_UNVERIFIED`;
- `plans/`: planes de los dos drones;
- `plan_check.txt`: resultado de la comprobación, `REVIEW_REQUIRED`;
- `supervisor/`: escenario del supervisor sobre este emplazamiento (`mission-control dronelab scenario`): el
  emplazamiento con 8 puntos de inspección (las esquinas de la ruta de cada dron), el contexto (dos drones, sin
  rover, perfiles de SITL) y el escenario. `mission-control supervisor plan --scenario
  evaluation/dronelab_desk_survey_2026-12-08/supervisor/dronelab.scenario.json --out DIR --text "Planifica una
  inspección de la zona con dos drones. Divide la zona en dos sectores aéreos."` da `PLANNED`, una mitad por dron;
  `plan-check` de esos planes avisa del emplazamiento no verificado y de que el `.plan` del supervisor aún no lleva
  geovalla (los de `plans/` sí);
- AMSL del suelo: la «Elevación del terreno» de Google Maps en cada esquina (0,87–2,21 m), marcada como
  elevación de mapa; las altitudes de los planes son relativas al despegue;
- `dronelab_provisional.geojson`: para verlo sobre el mapa por satélite (rojo: red; gris: valla de OSM).

ACCIÓN NECESARIA DE JOEL:
1. Hecho el 9/12: esquinas marcadas en Google Maps. Si se vuelven a retocar, corregir las cuatro esquinas en `readings.json`, con clic derecho sobre cada esquina de la red
   en Google Maps, y regenerar (el emplazamiento, los planes y la comprobación):
   `mission-control dronelab site --readings evaluation/dronelab_desk_survey_2026-12-08/readings.json --out evaluation/dronelab_desk_survey_2026-12-08/dronelab.site.json`
   `mission-control dronelab plans --site evaluation/dronelab_desk_survey_2026-12-08/dronelab.site.json --out evaluation/dronelab_desk_survey_2026-12-08/plans`
2. En el DroneLab, leer las cuatro esquinas con el dron (fix, satélites, HDOP) en un fichero de lecturas nuevo.
3. No ejecutar `dronelab confirm` con estos datos: el emplazamiento verificado debe salir de las lecturas con el
   dron en el DroneLab.
