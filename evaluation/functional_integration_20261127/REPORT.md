# Informe de ejecución — integración funcional del TFG

Fecha: 27/11/2026. Rama: `feature/tfg-functional-integration`. Base verificada: `cc6cd73a01e8dfb92386e4e69876cc2fa377a058`.

Worktree: `/home/joelm/.codex/worktrees/tfg-functional-integration/Agentic_Drone_Mission_Control`.

## 1. Implementación y commits locales

Se incorporaron los seis commits del piloto mediante cherry-pick sin conflictos y se integró el componente con el supervisor real. Commits de código:

```text
27a04974e feat(experiment): add confined read-only QGC plan analysis pilot
48414dafc feat(experiment): add offline-tested OpenSandbox adapter and repeated baseline benchmark
b430e6d3f feat(experiment): export correlated decisions and telemetry with provenance
e3ec664f3 fix(experiment): validate MCP transport and bounded analysis contracts
f6fa9ada5 docs(experiment): record isolation trials, benchmarks and integration boundaries
a4f99b969 feat(experiment): preserve MAVLink signal units in telemetry exports
204a72556 feat(supervisor): integrate opt-in isolated analysis and correlated mission events
b1d693f9f feat(evaluation): add supervisor benchmarks, authentic telemetry exports and passive performance tools
a82eabcc2 fix(supervisor): contain failures in optional analysis evidence reporting
```

El commit posterior de documentación/evidencia contiene este informe, los logs finales y los resultados. No se ha hecho push ni merge. No se cambiaron los checkouts de producción, SafeFlight ni evidencias históricas. `inventory.json` y `final-worktree-status.json` registran las lecturas Git: los HEAD accesibles permanecen iguales; el checkout Android de Windows no estaba accesible desde este entorno y no se declara verificado.

## 2. Integración real con el supervisor

- `sandbox_analysis.py`: configuración explícita apagada por defecto, copia inmutable del plan, límites del registro/escenario, backend local y SDK remoto opcional, cinco estados diferenciados y evidencia con hashes.
- `Supervisor.plan`: análisis consultivo tras los validadores existentes; fallos de backend o de escritura de evidencia experimental no cambian el resultado principal. Ningún análisis aprueba ejecución.
- CLI `plan` y `run-sim`: `--experimental-analysis`; MCP anuncia `supervisor_analyze_plan` únicamente con `TFG_PLAN_ANALYSIS=1`. Se mantiene el conjunto de herramientas por defecto.
- Se reutilizan Tracer, exportador Opik, manifiestos, coordinador y visor. No se creó un segundo planificador ni se amplió la autorización física.

Prueba obligatoria: `recorded-plan-proof/`. La copia es idéntica byte a byte al plan versionado del rover. SHA-256 de entrada:

`691e907b0d97f2cb8550e59ec8d3f6e8e96b84169cd50ed441395a282fefa94a`.

`proof.json` enlaza misión, vehículo, run, hash de entrada, hash del archivo de respuesta y hash canónico de su cuerpo. Estado `VALIDATED`, `authorized_for_execution=false`. El hash de salida no debe ser igual al de entrada: representa contenido distinto. La auditoría verifica ambos ámbitos.

## 3. OpenSandbox: estado y límites reales

**Runtime real NO EJECUTADO.** El kernel admite el probe efímero de namespaces de usuario/red, pero no se encontró daemon o runtime independiente propio (`dockerd`, rootlesskit, slirp4netns y Podman ausentes). El daemon Docker compartido se consultó únicamente en lectura. No se crearon ni reiniciaron contenedores.

OpenSandbox SDK 1.2.1 instalado y probado con dobles/serialización HTTP simulada, sin contar eso como runtime real. El backend opcional devuelve `SANDBOX_UNAVAILABLE` sin despliegue acreditado y no cambia silenciosamente al worker local. Falta demostrar aislamiento de red/disco/recursos, imagen por digest, ausencia de montajes y acceso a hardware/ROS/DDS/MAVLink, timeout y limpieza reales. No existe una comparación de latencia local/OpenSandbox real.

El baseline probado es un proceso Linux con Landlock y seccomp; no es OpenSandbox ni una máquina virtual.

## 4. MCP y Opik

`mcp/demo.json`: handshake y tres llamadas stdio reales al servidor MCP principal. Planificación `PLANNED`, tres análisis `VALIDATED`, nuevo análisis del rover `VALIDATED`, manifiesto `INTACT`, movimiento no autorizado. Los registros y los artefactos se copiaron desde el directorio privado temporal sin reinterpretar sus rutas de procedencia.

Eventos locales con misión, run, vehículo/hash cuando proceden, proveedor/modelo si existe, tiempos de inicio/final, decisiones, validaciones, aprobaciones, dependencias, ejecución, errores y resultados. Se reutiliza la redacción de Tracer. No se reconstruyeron eventos ausentes de las misiones históricas.

Auditoría offline: **135 evidencias de análisis, 61 diarios y 11 manifiestos; 0 errores** (`evidence-audit.json`). La cadena hash no es una firma ni protege frente a reescribir también el ancla.

Payloads Opik locales guardados mediante el exportador existente. Envío remoto **no realizado**. El comando de exportación exige envío, destino y workspace explícitos y mantiene las puertas de procedencia del exportador. No se ha validado almacenamiento en un servidor Opik.

## 5. Benchmark ejecutado

150 ensayos, cinco repeticiones por condición; 150 estados coinciden con la expectativa del dataset. Escenarios generados sintéticos; el plan semilla procede de evidencia auténtica. No se ejecutaron modelos, vehículos ni simuladores.

| Grupo | Ensayos | Estados observados | Resultado esperado |
|---|---:|---|---:|
| A | 15 | {"NEEDS_CLARIFICATION": 5, "PLANNED": 5, "REFUSED_UNSAFE": 5} | 15 |
| B | 15 | {"NEEDS_CLARIFICATION": 5, "PLANNED": 5, "REFUSED_UNSAFE": 5} | 15 |
| C_direct | 45 | {"REJECTED": 40, "VALIDATED": 5} | 45 |
| C_isolated | 50 | {"REJECTED": 40, "TIMEOUT": 5, "VALIDATED": 5} | 50 |
| D | 25 | {"COMPLETED_SIMULATED_ADAPTERS": 5, "FAILED": 10, "INCOMPLETE": 10} | 25 |

Caso de planificación válido, cinco repeticiones: A mediana **0.3078 s** (mín–máx 0.2714–0.3867); B con análisis de los tres planes, **0.5562 s** (0.5086–0.6033). Son mediciones de implementación con orden A→B fijo, cachés y carga compartida; no permiten inferencia causal o estadística fuerte.

C: 0 falsos positivos y 0 falsos negativos en 45 clasificaciones directas y 45 aisladas (5 válidas, 40 rechazos por backend). Los cinco timeouts inyectados se contabilizan aparte. Ambos backends comparten el mismo validador: esto verifica consistencia y casos explícitos, no una prueba independiente de seguridad.

Resultados: `benchmark/dataset.json`, `results.json`, `results.csv`, `stages.csv`, `multi_vehicle.json`, `SUMMARY.md`. C conserva solicitudes/respuestas con sus hashes. CPU y RSS del worker se miden donde están disponibles; RSS del padre es máximo acumulado del proceso. No se fabrican recursos, energía o costes de inferencia ausentes.

## 6. Telemetría y PlotJuggler

- Rover f47a70d4: hash externo verificado; 5.567 registros, incluidas 4.697 muestras originales de odometría y 347 posiciones MAVLink. CSV por señal sin interpolación; final observado desarmado. Batería ausente.
- Copter P1–P4: TLOG auténtico de 8,1 MB leído fuera de Git y hash contrastado con `container.SHA256SUMS`. Ventana explícita de 1.360–1.420 s: 1.083 registros, 240 posiciones y cuatro destinos GUIDED observados. Final armado, misión histórica NO completada. No se generó un plan QGC ficticio a partir de esos destinos.
- Tres vehículos deterministas: trazas de 1 Hz con etiqueta `SIMULATED_ADAPTER`, estados y métricas por vehículo, sin sensores de batería inventados.

El recorrido derivado de posiciones MAVLink del rover es 2,212 m; el controlador histórico registra 2,144 m. El índice mantiene ambas procedencias. Sus errores de llegada históricos (0,112/0,110/0,054 m) no se confunden con distancia al punto de posición observado más cercano. No se compararon métricas de control físico con rutas cinemáticas ideales.

Fuentes, relojes, unidades, frecuencias, filtros y limitaciones: `telemetry/index.json`, subdirectorios `plotjuggler/` y `metrics.json`. La batería del Copter es una observación de SITL, no validación de consumo físico. Los resultados estructurados son consumibles por la web; no se añadió una nueva pantalla científica.

## 7. Multivehículo y visor

Análisis separado de los tres planes; eventos y hashes por vehículo; aprobaciones exactas por misión/vehículo/plan/execution ID; dependencias persistidas; informes individuales y conjunto. Casos verificados: fallo, hash incorrecto, error inesperado de adaptador, cierre no confirmado, cancelación previa, cancelación parcial y recuperación con otro ID/aprobaciones.

No se autoriza un vehículo con la aprobación de otro. Un fallo no libera el rover. Los estados deterministas conservan `COMPLETED_SIMULATED_ADAPTERS`. La protección de reutilización de ID es local al proceso; la durabilidad para un futuro ejecutor SITL sigue pendiente.

`web-api-smoke.json`: servidor HTTP propio y efímero, GET real con 200 y tres vehículos que exponen duración, distancia, latencia del adaptador y `analysis_status=VALIDATED`. Se modificó el visor existente para presentar esas métricas. No se hizo una validación visual en navegador ni validación física.

## 8. Calidad y regresiones

- Regresión amplia: **566 passed, 4 skipped, 0 failed**, 113,22 s; `tests.xml` y `tests.log`.
- Tras el último ajuste de contención de errores opcionales: **54 passed, 0 failed**, 25,96 s; `tests-final-guards.xml` y `tests-final-guards.log`. Se solapan con la batería anterior; no deben sumarse como pruebas distintas.
- Cuatro omisiones: una sesión Hermes con modelo local y tres casos de inferencia remota que requieren activación/credenciales explícitas. No se accedió a esas credenciales.
- Una advertencia del SDK OpenSandbox por parámetro de proxy deprecado; sin fallo de tests y sin conexión real al runtime.
- Instalación desde cero del lock en otro venv: PASS, `pip check` sin conflictos (`clean-install.json`). No se instalaron ni actualizaron dependencias en el entorno virtual de producción.
- `git diff --check` sin errores. No se reejecutó la suite global histórica de 3.624 tests; se ejecutaron las regresiones relevantes de esta integración.

Los tests cubren orden y anclas de eventos, redacción, correlación, integridad, estados de error, aislamiento del worker, MCP real por stdio, contratos SDK, baterías inválidas/monitores, exportación, dependencias y recuperación. Los errores detectados durante el desarrollo se corrigieron antes de las ejecuciones finales indicadas.

## 9. Pendiente para tres vehículos en Gazebo

`gazebo-matrix.json`: preparación offline 1→2→3 vehículos, identidades primarias sin duplicados, perfiles existentes headless/sin cámara/bridge reducido, tres repeticiones por perfil, 20 s de calentamiento y 60 s de medición. Las comprobaciones estáticas no certifican puertos ocupados ni aislamiento efectivo.

El smoke de `perf-tool-smoke/` solo midió el propio proceso de prueba; RTF=null. No se ejecutó Gazebo. Los SDF instalados no están en este checkout y no se inspeccionaron contenedores ajenos. No se afirma haber observado su configuración completa.

Faltan un contenedor propio y composición de un mundo con dos drones y rover, un único servidor Gazebo/agente DDS, identidades y puertos FDM/RC efectivos, medición auténtica de RTF y resolución de los pendientes GCS failsafe/control de velocidad. El RTF≈0,24 y el objetivo ≥0,5 son antecedentes, no medidas nuevas. Sin ARM/TAKEOFF ni cambios operativos.

## 10. Incorporación a la unificada

No hubo conflictos de cherry-pick. Se resolvió el conflicto de instalación pytest 8.3.5 del piloto frente a pytest 9.1.1 de las constraints mediante un lock integrado verificado; los locks independientes no deben mezclarse. Los SDK opcionales no se añadieron a las dependencias principales.

Antes de integrar, revisar `graph.py`, `mcp_server.py`, `multi_vehicle.py`, `tracing.py` y visor frente a cualquier cambio posterior de la unificada. Mantener el flag desactivado hasta aceptar el alcance consultivo, los límites y la política de privacidad. No cambia el esquema del manifiesto ni se actualizaron hashes de revisión históricos. El snapshot de fuentes es posterior a la ejecución y se declara como tal (`source-snapshot.json`).

La guía reproducible, arquitectura Mermaid y comandos están en `docs/SUPERVISOR_EXPERIMENTAL_INTEGRATION.md`. No hay validación de Cube Orange, hardware, SIYI MK32, runtime OpenSandbox real ni misión SITL conjunta de tres vehículos.
