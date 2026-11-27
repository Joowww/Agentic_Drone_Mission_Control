# Demo: misión conjunta de 2 drones y 1 rover en ArduPilot SITL (guion para Toni y Juan)

≈ 25 min. Todo en simulación, en un contenedor sin red. Ningún paso toca hardware. Si algo falla en directo, se
enseña la ejecución ya registrada (`EXE-0c16b23d00c1`) en el visor.

```bash
W=/home/joelm/TFG/Agentic_Drone_Mission_Control_multivehicle; PY=/home/joelm/TFG/Agentic_Drone_Mission_Control/.venv/bin/python; OUT=$HOME/tfg-supervisor-runs/out
TEXT="Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el rover visita tres puntos terrestres a 0,5 m/s como máximo, con tramos de 6 m como máximo, sin volver al origen."
```

## Preparación (antes de empezar)
Docker Desktop abierto. Visor con las ejecuciones SITL:
```bash
cd $W && TFG_MULTI_VEHICLE_RUNS=$W/evaluation/multivehicle_sitl_runs/runs PYTHONPATH=$W $PY -m webapp.server --port 8765
```
Abrir http://127.0.0.1:8765

## Guion (15 puntos)

1. **Entrada de la misión.** El texto `$TEXT` es lo único que escribe el operador.
2. **Interpretación y planificación (LangGraph).**
   ```bash
   cd $W && PYTHONPATH=$W $PY -m multiagent.supervisor plan --scenario multiagent/fixtures/supervisor/sitl_joint_native.scenario.json --out $OUT --text "$TEXT"
   ```
   Sale un `mission_id` `SUP-…` y `PLANNED`. Decirlo claro: intención **determinista**. Con `--llm-intent` y VPN
   se pide a EETAC; hoy no respondió en 120 s y el registro lo dice (`NO_MODEL_INTENT`).
3. **Capacidades y asignación.** En el visor (o `manifest.json`): dos sectores aéreos → drone_01 y drone_02
   (ArduCopter), tres puntos terrestres → rover_01 (ArduRover).
4. **Planes por vehículo.** Tres `.plan` de QGroundControl con su SHA-256 (enlaces en el visor).
5. **Restricciones.** El rover: 0,5 m/s y tramos ≤ 6 m del texto. Pedir 1,5 m/s → el supervisor no planifica:
   `NEEDS_CLARIFICATION` («speed 1.5 > 0.5 (never widened)»): el límite del escenario nunca se amplía.
6. **Validación.** Los tres `VALIDATED` con el perfil `SITL_NATIVE` del rover. Con el perfil acreditado de Gazebo
   (tramos ≤ 1 m) el rover se rechaza: son perfiles distintos y no se mezclan.
7. **Dependencias.** `manifest.json` → `dependencies`: el rover va después de los drones (proximidad aire-tierra).
8. **Aislamiento.** Arrancar los tres autopilotos:
   ```bash
   M=$(ls -dt $OUT/SUP-* | head -1); cd $W && bash tools/multivehicle_sitl/start_sitl.sh $M
   ```
   Muestra `network: none; interfaces: lo` y las tres casas. Esperar 30 s.
9. **Identidad.** Cada autopiloto debe demostrar que es el SITL ligado (SYSID 1/2/3, tipo, placa = 0,
   `SIM_SPEEDUP`, `MAV_SYSID`) antes de recibir un comando; si no, `ADMISSION_REFUSED` y el rover queda bloqueado.
10. **Autorización.** El script pide la frase exacta `APPROVE SITL <misión>`; la aprobación está ligada a misión,
    vehículo, hash del plan y ejecución (un solo uso).
11. **Ejecución supervisada** (≈ 2,5 min):
    ```bash
    cd $W && bash tools/multivehicle_sitl/run_mission.sh $M joelm drone_01,drone_02,rover_01 --parallel-drones
    ```
    Los dos drones despegan a la vez. El rover espera.
12. **Liberación del rover.** Solo cuando ambos drones han aterrizado y desarmado (estados observados, no
    supuestos). Resultado esperado: `"global": "COMPLETED"`.
13. **Visor.** Recargar: la nueva fila `RUN SUP-… · EXE-…` con «SITL real». Rutas planificadas (discontinuas) y
    recorridas (posiciones del autopiloto), por vehículo: modo final, distancia, altitud y velocidad máximas,
    errores de llegada, hashes del `tlog`.
14. **Fallos y recuperación** (registrados, se enseñan en el visor):
    - `EXE-c1b508836e62`: dron congelado → `LINK_LOST`, rover bloqueado, el otro dron termina; al volver, su
      autopiloto hace RTL solo.
    - `EXE-f94c6caa37fc`: el supervisor deja de enviar heartbeat → failsafe GCS → RTL; el supervisor no lo anula.
    - `EXE-0bf9c9952ed7`: el supervisor se cae → ambos drones vuelven y aterrizan solos.
15. **Métricas de evaluación.** De `EXE-0c16b23d00c1`: errores de llegada 0,73–0,95 m (drones) y 0,55–0,60 m (rover),
    aterrizaje a 0,03 / 0,06 m del punto del plan, velocidades máximas 3,44 / 2,83 / 0,49 m/s frente a 3,33 / 2,78 /
    0,5, latencia de comandos 0–35 ms, RTF 1,000 frente a 0,24–0,41 de Gazebo.

## Parada
```bash
docker stop tfg-multivehicle-sitl
```
El visor se para con Ctrl+C en su terminal.

## Lo que NO se afirma
- No es Gazebo: es la física interna de ArduPilot. Los tres vehículos no han volado juntos en Gazebo.
- La intención de esta misión no la ha generado un modelo.
- Nada está validado en el Cube Orange ni en hardware.
