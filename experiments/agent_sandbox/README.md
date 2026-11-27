# Análisis experimental de planes, aislamiento y trazabilidad

Estado: **baseline Linux funcional + adaptador OpenSandbox probado offline**.
No integrado en producción. El runtime OpenSandbox real no se ejecutó porque el
Docker compartido contiene SITL activo; no se modificó ese daemon ni sus contenedores.
No se han usado hardware, Cube, Raspberry, MAVLink o ROS/DDS para ejecutar misiones.

Base: `da418beac0774371d20bae6fc719924821e641ff`, rama unificada
`integration/tfg-2026-11-25`. Rama experimental: `feature/agent-sandbox-evaluation`.
Todos los cambios están dentro de este directorio. El checkout base contiene unos
97 MB versionados; no se copiaron los 7,7 GB de artefactos históricos.

## Demostración reproducible

Desde la raíz del worktree, Linux con Python 3.12, Landlock ABI >=3 y libseccomp2:

```sh
P=experiments/agent_sandbox
python3 -m venv "$P/.venv"
"$P/.venv/bin/pip" install -r "$P/requirements-sdk.lock"
"$P/.venv/bin/python" -m pytest -q -c "$P/pytest.ini" "$P/tests"
"$P/.venv/bin/python" -m experiments.agent_sandbox.pilot.cli validate
"$P/.venv/bin/python" -m experiments.agent_sandbox.pilot.demo --repetitions 5
```

La demostración genera el análisis del plan copiado, 50 ensayos del baseline, un
exportador local de decisiones con estructura Opik, una decisión nueva realmente
medida y CSV de observaciones ROS ya versionadas. No inicia Docker ni servicios de
telemetría. Sin soporte de confinamiento, la ejecución falla de forma cerrada.

Opcional: exportar el registro externo del rover `f47a70d4` utilizando una ruta
explícita y el SHA-256 registrado en las evidencias versionadas:

```sh
"$P/.venv/bin/python" -m experiments.agent_sandbox.pilot.demo --repetitions 5 \
  --rover-trace /ruta/al/registro/f47a70d4/trace.jsonl
```

No se copia ese registro al módulo; se exportan señales observadas sin interpolar.
Una huella diferente impide exportarlo. Los CSV obtenidos en el sprint están en
`results/plotjuggler-recorded/`; las observaciones completamente reproducibles desde
Git, en `results/plotjuggler-versioned/`. No se instaló PlotJuggler ni una GUI.

## Arquitectura y contrato

```mermaid
flowchart LR
    A[Propuesta de plan copiada] --> B[Solicitud inmutable por bytes y SHA-256]
    B --> C[Herramienta MCP experimental única]
    C --> D[Ejecutor local Landlock + seccomp]
    C -. deshabilitado hasta verificar despliegue .-> E[SDK OpenSandbox]
    D --> F[Analizador QGC restringido]
    E --> F
    F --> G[JSON de análisis + métricas + huellas]
    G --> H[Revisión y políticas existentes del supervisor]
```

La operación única es `ANALYZE_QGC_PLAN`; no hay herramientas de shell, autorización,
armado o ejecución. El MCP experimental se inicia por stdio:

```sh
"$P/.venv/bin/python" -m experiments.agent_sandbox.pilot.cli mcp
```

Se ha probado una sesión MCP real independiente (inicialización, listado y llamada),
con `mcp==2.3.0`; se usa `MCPServer`, sin cambiar el servidor principal. Se incluye
JSON Schema de [solicitud](schemas/request.schema.json) y
[respuesta](schemas/response.schema.json). La validación completa de restricciones
se realiza además en el worker.

Solicitud: mission_id, plan_hash, operación, restricciones, timeout y copia base64.
Respuesta: `VALIDATED`, `REJECTED`, `TOOL_ERROR`, `TIMEOUT` o `SANDBOX_UNAVAILABLE`,
con métricas, errores, evidencias por hash, sandbox_id, duración y output_hash.
`authorized_for_execution` siempre es `false`. `output_hash` resume el JSON canónico
sin el propio campo; no autentica la veracidad de una misión ni sustituye una firma.

El perfil QGC acepta Plan v1, misión v2, geofence/rally vacíos y SimpleItem de
waypoint, despegue, aterrizaje o cambio de velocidad, con restricciones adicionales
para rover. Rechaza estructuras y órdenes no soportadas, incluido RTL, ComplexItem y
un contenedor de varios vehículos. Los comandos del plan se **analizan como datos**.
No se ejecutan. En multivehículo se propone una llamada por plan, no un plan agregado.
La distancia es horizontal Haversine; los límites espaciales comprueban waypoints y
una envolvente lat/lon de los segmentos, no certifican una geocerca operacional.

Límites: 256 KiB de plan, hasta 500 items (100 por defecto), máximo 10 s de timeout,
1 s CPU del worker, 128 MiB de espacio virtual y archivos de salida limitados.
Batería y viento son contexto opcional suministrado al análisis experimental; la
falta de medición queda explícita. Estos umbrales no reemplazan políticas de vuelo.

## Resultados y siguientes pasos

- [Informe de ensayos, evidencia real y límites](docs/results.md).
- [Inventario de archivos modificados con SHA-256](results/delivery-manifest.json).
- [Amenazas y método para la memoria](docs/method.md).
- [Despliegue OpenSandbox pendiente y smoke preparado](docs/deployment.md).
- [Comparación de seis repositorios y decisión de TypeFly](docs/repositories.md).
- [CSV y uso con PlotJuggler](docs/plotjuggler.md).

La propuesta de integración es añadir posteriormente un nodo de validación opcional
tras generar cada `.plan`, comparar su huella antes/después, registrar el JSON y
mantener intactas la validación, autorización y ejecución centrales. Una indisponibilidad
o un resultado inconsistente debe conservar la misión pendiente de revisión. El
piloto no añade herramientas a Hermes ni al MCP de producción durante este sprint.

## Integración con el supervisor (27/11/2026)

El piloto ya dispone de integración consultiva, apagada por defecto, con el supervisor, MCP, trazas Opik
existentes y coordinación determinista. Véase `docs/SUPERVISOR_EXPERIMENTAL_INTEGRATION.md` para instalación
con el lock integrado, demo stdio real, evaluación A/B/C/D y límites. Los resultados previos de este directorio
son históricos; la nueva evidencia está en `evaluation/functional_integration_20261127/`.
OpenSandbox real sigue sin ejecutarse y ningún resultado local se presenta como runtime OpenSandbox.
