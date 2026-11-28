# Consolidación: incorporación propuesta y rollback

Preparación local, sin aplicar cambios sobre la rama unificada. El 28/11/2026 se
ha comprobado que `integration/tfg-2026-11-25` conserva
`cc6cd73a01e8dfb92386e4e69876cc2fa377a058`. La base inmediata del sprint es
`d4e3bdae562ac2c09ae706facb9fa7e8266a24e9`, en
`staging/tfg-experimental-integration`. La rama unificada es antecesora de staging;
esto permite revisar una incorporación lineal, pero no acredita resoluciones
futuras de conflictos ni compatibilidad con cambios todavía no incorporados.

## Orden y comprobaciones

Si el destino está en la base unificada, primero revisar los incrementos hasta
`d4e3bdae5` según `GIT_INTEGRATION_EXPERIMENTS.md`,
`GIT_VALIDATION_RESOLUTION.md` y el paquete `evaluation/staging_sprint_20261127`.
No aplicar solamente los commits siguientes sobre esa base: dependen de la
integración experimental anterior. Si ya están presentes con otros hashes,
comprobar equivalencia del patch antes de duplicarlos.

| Orden desde d4e3bdae5 | Commit | Archivos/superficie | Test mínimo |
|---:|---|---|---|
| 1 | ad8cea8e4 | tools/agri_scenario_flow.py, tools/agri_observation_task.py, tests de observación/flujo | test_agri_observation_task.py, test_demo_toni_offline.py, test_agri_scenario_flow.py |
| 2 | ec190623b | tests/test_simulation_profiles.py y test_agri_scenario.py | ambos archivos; cuatro omisiones por captura privada ausente |
| 3 | 2fdabf444 | deploy/app/Dockerfile.dockerignore | test_app_image_set_is_the_import_closure_and_matches_the_build_allowlist |
| 4 | 28bd3f602 | fleet_exchange.py, fleet_replay.py, evidence_bundle.py, contrato/schema v2 y tests | test_fleet_exchange.py, test_fleet_replay.py |
| 5 | 6508a9c66 | pipeline_demo.py, webapp/data.py, API y experiments.html/js | test_pipeline_demo.py, test_webapp_viewer.py |
| 6 | 214ba64af | fixtures/fleet, replay_study.py, test_coordinator_resilience.py | los tests anteriores y test_coordinator_resilience.py; verificar los 86 SHA de provenance.json |
| 7 | f13317fe1 | catálogo histórico opcional, presentación, clasificación/exportador y políticas de publicación | test_historical_catalog.py, test_publication_review.py, test_publication_classification.py, test_rover_bridge_contract.py |
| 8 | 18e58ca36 | orden/frescura/plan de v2, tabla de vehículos y diagnóstico de cierre | test_fleet_exchange.py, test_fleet_replay.py, test_webapp_viewer.py, test_rover_failed_close_classification.py |
| 9 | 169dfd26e | fixture del catálogo sin lectura implícita | test_historical_catalog.py en staging y en clon sin objeto privado |
| 10 | commit que incorpora el informe de este sprint | evaluation/consolidation_sprint_20261127 y esta guía | todos sus SHA256SUMS y los cuatro sellos anteriores |

Resolver el último hash sin inventar una autorreferencia:

```bash
git log -1 --format=%H -- evaluation/consolidation_sprint_20261127/REPORT.md
```

La integración debe realizarse posteriormente en otro worktree de revisión,
tras verificar el HEAD real del destino. No se ha hecho ningún cherry-pick sobre
la rama unificada, merge ni push. Los comandos de esta guía son un procedimiento
pendiente, no operaciones ya ejecutadas.

## Dependencias y conflictos

Python 3.12 y las constraints existentes; no se añade dependencia obligatoria al
runtime. Matplotlib es opcional para regenerar figuras (`requirements-science.lock`).
El núcleo del lector y replay es biblioteca estándar. La CLI integral sí requiere
LangGraph, MCP, Pydantic y las dependencias del proyecto. No requiere un proveedor
LLM ni Docker/SITL para el modo determinista. OpenSandbox real sigue sin acreditar.

Los puntos de conflicto son `pipeline_demo.py`, `fleet_exchange.py`,
`webapp/data.py`, servidor/JS del visor y la allowlist de despliegue. Los cambios
paralelos del ejecutor SITL deben conservar la separación entre plan válido,
contrato de misión, autorización independiente, resultado observado y final seguro.
El contrato v2 no sustituye un gate de SafeFlight ni certifica al emisor.
Los cambios de tests de lanzamiento no modifican los scripts del simulador.

No cambiar `PASSIVE_SCOPE_POLICY_ENABLED` ni las expectativas para ocultar las
dos contradicciones heredadas. Deben resolverse con el propietario de la política.
El fallo intermitente del clasificador de cierre continúa como bloqueo identificado;
la nueva aserción conserva el objeto de diagnóstico si vuelve a aparecer.

## Integridad y publicación separada

Comprobar los cuatro sellos históricos dentro de sus directorios antes y después
de incorporar cambios. Nunca regenerarlos para admitir diferencias. Comparar
los planes por SHA-256, no por nombre. Verificar `VerifiedBundle` antes de leer
informes, replay o visualizar trayectorias. Rechazar hashes/identidades alterados;
no reemplazar una muestra desconocida por una interpolada.

`publication/tfg-experimental-core` es una distribución independiente, de raíz
nueva, con un manifiesto de correspondencia al commit fuente y exclusiones por
unidades completas. No se incorpora a staging mediante merge/cherry-pick y no
es un sustituto del archivo histórico. Sus fuentes derivan de staging; solo su
README de alcance está declarado como presentación derivada. Los objetos y refs
originales permanecen intactos. No se ha publicado en remoto.

## Rollback

Durante una futura incorporación, abortar el cherry-pick si no se puede resolver
un conflicto con evidencia verificable. No hacer reset/clean sobre trabajos ajenos.
Si ya se incorporaron commits, crear reverts revisados en orden inverso; conservar
una copia del paquete sellado antes de retirar el commit de evidencias. Retirar
primero la superficie de presentación/demo, después replay/contrato si no tiene
consumidores, y por último los fixes aislados solo si se desea recuperar el defecto
anterior. Reejecutar los tests del componente que permanezca.

La distribución pública puede mantenerse local sin efecto sobre la rama original;
no requiere reescribir ni borrar su historial. Un rollback de esta entrega no
necesita parar contenedores compartidos: no se han arrancado ni utilizado.
