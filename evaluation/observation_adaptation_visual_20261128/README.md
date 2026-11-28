# Capturas: observación → adaptación con el motor real (28/11/2026)

**Origen:** capturas reales del visor (`webapp/static/story.html`), tomadas con Chrome headless y el servidor local de
solo lectura. Muestran las líneas temporales de `evaluation/observation_adaptation_20261128`, cuyo sello verifica 236
ficheros. No se ha editado ninguna imagen.

| Captura | Vista | Muestra |
|---|---|---|
| `01-A-indisponibilidad-ciclo.png` | `obs-adapt-A-drone-unavailable` | el panel de 11 puntos y el ciclo completo hasta v2, pendiente de autorización |
| `02-B-sin-alternativa.png` | `obs-adapt-B-no-viable-option` | el DroneAgent responde `INFEASIBLE`; `REJECT_INFEASIBLE`, sin versión nueva |
| `03-comparacion-nominal-adaptada.png` | `adapt-compare` | la comparación entre nominal, A y B |
| `04-nominal.png` | `obs-adapt-nominal` | `CONTINUE_MONITORING`, sin plan nuevo |

**Procedencia:**
- La ejecución de `drone_01` es del adaptador determinista, no SITL, y se relee como `REPLAY_RECORDED_SIMULATED`.
- El resto de las entradas es `SYNTHETIC`.
- Las decisiones son del código real (`OFFLINE_REAL_CODE`).
- Ninguna vista envía comandos, y ninguna incluye telemetría ni razonamientos que el código no haya registrado.
