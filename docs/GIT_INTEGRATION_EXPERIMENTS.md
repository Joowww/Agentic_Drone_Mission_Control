# Incorporación propuesta y rollback de los experimentos

Esta guía prepara una revisión; no se ha aplicado sobre `integration/tfg-2026-11-25`.
Base de la rama entregada: `cc6cd73a01e8dfb92386e4e69876cc2fa377a058`.
No se presupone que ese HEAD siga siendo el de destino en el momento de integrar: verificarlo entonces sin
actualizar hashes de revisión por inferencia. Trabajar sobre otra rama y worktree limpios de revisión.

## Orden exacto

Si el destino conserva la base sin los experimentos, incorporar en este orden, sin merges automáticos:

| Orden | Commit | Contenido/dependencia |
|---:|---|---|
| 1 | `27a04974e` | Piloto local confinado; origen `e86f6be5d`. |
| 2 | `48414dafc` | Adaptador SDK opcional y benchmark; origen `fbec7d5bc`. |
| 3 | `b430e6d3f` | Decisiones/telemetría; origen `34da0adff`. |
| 4 | `e3ec664f3` | Transporte MCP y contratos; origen `f22f51def`. |
| 5 | `f6fa9ada5` | Resultados y límites previos; origen `e4f98d35b`. |
| 6 | `a4f99b969` | Unidades MAVLink; origen `5a3020fac`. |
| 7 | `204a72556` | Integración consultiva con supervisor, eventos y visor. |
| 8 | `b1d693f9f` | Evaluación A/B/C/D, telemetría auténtica y herramientas pasivas. |
| 9 | `a82eabcc2` | Contención de errores al guardar evidencia opcional. |
| 10 | `d29c77a1e` | Bundle de integración previo: requerido por las nuevas referencias a evidencia. |
| 11 | `9cf76ad3b` | Referencia independiente y dossiers. |
| 12 | `a44fcdedd` | Preparación de runtime fijado y corrección Docker/SDK. |
| 13 | `9ac113830` | Ciencia, lock opcional y demo única. |
| 14 | commit que contiene esta guía y `evaluation/consolidation_20261127/REPORT.md` | Evidencia nueva, figuras y metodología. Resolver su hash con el comando siguiente. |

```bash
git log -1 --format=%H -- evaluation/consolidation_20261127/REPORT.md
```

Si ya se incorporaron los commits hasta `d29c77a1e`, aplicar únicamente 11–14. Comprobar equivalencia con
`git cherry`/`git log` si hay cherry-picks anteriores con otros hashes; no duplicar commits por comparar solo
el nombre de una rama. Conservar los hashes originales de planes/evidencia.

Ejemplo de preparación, a ejecutar cuando se decida revisar, nunca sobre el checkout de producción:

```bash
git worktree add -b feature/review-experimental-consolidation /ruta/nueva/revision BASE_VERIFICADA
# En /ruta/nueva/revision, tras comparar la historia:
git -c commit.gpgsign=false cherry-pick HASH_DEL_SIGUIENTE_INCREMENTO
```

Ante conflictos: conservar el estado, inspeccionar el diff y resolver por componente. Si la resolución no
es verificable, `git cherry-pick --abort`. No resetear ni limpiar cambios de otro trabajo. No hacer push,
merge a la unificada ni actualizar hashes protegidos como parte de esta preparación.

## Dependencias y archivos afectados

No se modifica `requirements.txt` principal. `requirements-integration.lock` fija el entorno integrado;
`requirements-science.lock` lo incluye y añade Matplotlib y siete dependencias de representación. No mezclar
el lock independiente del primer piloto (pytest 8.3.5) con constraints integradas (pytest 9.1.1).
SDK OpenSandbox y pymavlink son opcionales; Matplotlib solo se importa al solicitar figuras. Servidor,
daemon e imágenes OpenSandbox son dependencias externas distintas: el lock SDK no las acredita.

| Superficie | Riesgo de conflicto | Revisión necesaria |
|---|---|---|
| `multiagent/supervisor/{graph,mcp_server,__main__,multi_vehicle}.py` | Cambios paralelos en planificación, despacho o herramientas. | Conservar análisis apagado por defecto, permisos separados y estados simulados. |
| `multiagent/tracing.py` y `supervisor/{events,observability,sandbox_analysis}.py` | Esquema de spans, redacción, rutas de exportación. | Correlación, hashes, marcas UTC, sin envío automático. |
| `webapp/data.py`, `webapp/static/app.js` | Columnas/API del visor. | Datos ausentes visibles; sin cambiar estados históricos. |
| `experiments/agent_sandbox/pilot/opensandbox_executor.py` | Contratos SDK/backend. | Docker sin secureAccess; disco solicitado; probes exclusivos del smoke. |
| `experiments/agent_sandbox/{reference,consolidation,runtime}` | Archivos nuevos; pocas colisiones de texto. | Etiquetas congeladas, causas, fuentes y bloqueos de infraestructura. |
| `tests/test_consolidation_*.py`, tests previos del piloto | Dependencias opcionales y fixtures de evidencia. | No confundir dobles con runtime ni objetivos amplios con el contrato estrecho. |
| `evaluation/functional_integration_20261127`, `evaluation/consolidation_20261127` | Artefactos versionados; no resolver por regeneración oportunista. | Conservar bytes, hashes y procedencia; fuentes grandes siguen fuera de Git. |

## Tests mínimos por incremento

1–6: ejecutar el subconjunto del piloto incorporado hasta ese punto. Desde el 6, todos
`experiments/agent_sandbox/tests`, incluido MCP stdio si está instalado. Confirmar kernel requerido o
`SANDBOX_UNAVAILABLE` real; no sustituirlo por un éxito simulado.

7–9:

```bash
.venv/bin/python -m pytest -q tests/test_supervisor_sandbox_integration.py \
  tests/test_supervisor_multi_vehicle.py tests/test_webapp_viewer.py
```

Verificar también MCP por stdio y que backend no disponible/escritura fallida no alteran la planificación.

10: `sha256sum --check --quiet SHA256SUMS` dentro del bundle anterior; usar además
`pilot.verify_integration --root evaluation/functional_integration_20261127` si se desea volver a comprobar
los contratos semánticos. No ejecutar de nuevo misiones ni proveedores remotos.

11:

```bash
.venv/bin/python -m pytest -q tests/test_consolidation_reference_lineage.py
```

Debe preservar las dos discrepancias documentadas de la referencia ampliada. No cambiar las etiquetas
para convertir todos los casos en éxitos.

12:

```bash
.venv/bin/python -m pytest -q tests/test_consolidation_runtime.py \
  experiments/agent_sandbox/tests/test_opensandbox.py
```

La plantilla sin acreditación debe seguir bloqueada. Estos tests no arrancan el daemon ni un runtime real.

13: instalar el lock científico opcional; ejecutar `test_single_command_demo_and_integrity` de
`tests/test_consolidation_science.py`. Los tests de figuras contra evidencia preservada requieren el bundle
14; antes de él, puede ejecutarse la demo en una ruta nueva con `--with-figures` para probar el generador.

14, conjunto focalizado final:

```bash
.venv/bin/python -m pytest -q tests/test_consolidation_*.py \
  experiments/agent_sandbox/tests tests/test_supervisor_sandbox_integration.py
.venv/bin/pip check
git diff --check
```

Asegurar SDK/dependencias opcionales para no presentar omisiones como pruebas ejecutadas. Una revisión
posterior del supervisor requeriría además las regresiones relevantes del supervisor/visor del incremento
anterior; no es necesario arrancar hardware ni Gazebo.

## Integridad y aceptación

- Verificar SHA256SUMS de ambos bundles desde sus directorios respectivos.
- Nueva demo: `consolidation.demo --out RUTA --verify-only`, que comprueba hashes de solicitud/respuesta,
  hash canónico de respuesta, ausencia de autoridad y referencias de dossiers. El bundle incluye su snapshot
  de fuentes y commit de invocación.
- Comprobar `reference/manifest.json` y cada archivo contra su hash. Mantener FP/FN, causas y alcance visible.
- Conservar el UUID rover f47a70d4, el Copter P1–P4 sin LAND, el harness F con LAND/DISARM y los IDs
  deterministas separados. POSTHOC no se convierte en validación original.
- Verificar que no se activaron `TFG_PLAN_ANALYSIS`, envío Opik o backend remoto en perfiles operativos.
  La incorporación de código no acredita OpenSandbox ni autoriza ARM/TAKEOFF.

## Rollback

Primer recurso funcional: apagar `TFG_PLAN_ANALYSIS` o retirar `--experimental-analysis` del entorno propio.
La ruta principal vuelve al comportamiento previo; no implica tocar planes o evidencias ya generadas.
No activar el backend real para comprobar el rollback.

Para revertir solo la consolidación, crear commits nuevos, en orden inverso al de incorporación: evidencia
14, ciencia `9ac113830`, runtime `a44fcdedd`, referencia `9cf76ad3b`. Si se incorporaron por cherry-pick, usar
los hashes resultantes en la rama de revisión, no los originales de esta tabla. Comprobar el diff antes de
cada `git revert` y ejecutar los tests del componente restante. No borrar la evidencia histórica; puede
conservarse fuera del checkout como archivo con su manifest antes de revertir su introducción.

Para revertir también la integración previa, continuar desde `d29c77a1e` hacia el 1 en orden inverso,
resolviendo dependencias y revisando el supervisor/visor. Evitar `reset --hard`, reescrituras de historia y
borrados generales. Ningún runtime real se inició en esta entrega: no hay contenedores compartidos que
parar. La limpieza de una futura VM acreditada sería un procedimiento separado limitado a sus propios
IDs/daemon.
