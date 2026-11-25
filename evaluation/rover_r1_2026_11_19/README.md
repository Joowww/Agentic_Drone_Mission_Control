# Evidencia R1: candidato aislado, sin adopción ni operación

Las fuentes activas del rover permanecen intactas. `candidate/` contiene los 12
archivos propuestos; `original/` conserva los siete archivos sustituidos y
`candidate.patch` incorpora también los cinco archivos nuevos. El parche no se
ha aplicado al árbol activo. `git apply --check` se ha ejecutado sin efectos.

Revisión completa y diagramas: [informe R1](../../docs/architecture/rover-r1-protected-review-2026-11-19.md).
Decisión: [ADR propuesto](../../docs/architecture/adr-rover-process-reader-transition-r1.md).

- `manifest.json`: hashes antes/después, 27 elementos históricos, cinco pruebas
  posteriores exigidas, alcance y autorizaciones pendientes.
- `process-reader-pairs.json`: los dos pares exactos propuestos; los archivos
  originales se archivan también dentro del candidato de compatibilidad.
- `input-manifest.json`: hashes de los 4.916 archivos previos a R1.
- `source-preservation-*.json`: comparación inicial y final del árbol activo.
- `policies-*.json`: las tres constantes en False, leídas mediante AST.
- `historical-current-precheck.json`: rechazo real por inventario UNKNOWN; no
  consume una disposición ni autoriza apertura o movimiento.
- `container-state-after.json`: contenedor detenido, ejecución sin cambiar.
- `copied-local-evidence.json`: fixtures locales copiadas al aislamiento y
  verificadas byte a byte; no se modificaron sus fuentes.
- `tests.json`: grupos finales, cobertura y resultados anteriores negativos.
- `tests/`: logs y JUnit XML, incluidos los fallos durante preparación/desarrollo.
- `baseline-probe/`: las 25 pruebas iniciales que reprodujeron 16 fallos sobre
  los lectores originales. No sustituye los tests finales nuevos del candidato.
- `reproduce-tests.json`: listas exactas por grupo; las repeticiones dirigidas
  se distinguen de los grupos finales y no aumentan su total.
- `previous-evidence-integrity.log`: comprobación de los dos hitos anteriores.
- `SHA256SUMS`: integridad de todos los archivos de este paquete salvo él mismo.

## Reproducción sin efectos reales

La copia utilizada está en `/tmp/rover-r1-20261119/candidate`, con los mismos
archivos iniciales y fixtures ignoradas que el repositorio. Usa el entorno Python
existente mediante un enlace `.venv`; no se instalaron paquetes. Para reconstruir
el aislamiento, copiar el árbol inicial conservado y las fixtures, verificar los
hashes `before_sha256` del manifiesto y superponer únicamente `candidate/` en esa
copia. No superponerlos sobre el repositorio activo sin la revisión pendiente.

Ejecutar los grupos enumerados en `reproduce-tests.json` con el Python existente,
`PYTHONPATH=/tmp/rover-r1-20261119/candidate` y el cwd indicado para cada grupo.
Los ocho módulos restantes del paquete requieren cwd dentro del candidato para
leer esquemas y consultar Git; el grupo histórico requiere un cwd fuera de `/tmp`.
Ejemplo dirigido:

```bash
cd /home/joelm
PYTHONPATH=/tmp/rover-r1-20261119/candidate \
 /home/joelm/TFG/Agentic_Drone_Mission_Control/.venv/bin/python -m pytest \
 /tmp/rover-r1-20261119/candidate/tests/test_rover_session_process_revision.py \
 /tmp/rover-r1-20261119/candidate/tests/test_rover_passive_backend_identity.py -q
```

El cwd externo a `/tmp` es necesario para el test histórico que comprueba que
`OfflineDisposition(Path('missions/generated/dispositions'))` se rechaza fuera de
su sandbox; su aserción no cambia. Los fixtures de tests redirigen locks y estado
a directorios temporales. La frontera shell usa un Docker simulado y un verificador
simulado exclusivamente en su fixture; los tests de lifecycle verifican por separado
las reservas y el lease. No acredita una ejecución pública real de START/STOP.

Para la batería y distribución se usaron exclusivamente las órdenes offline:

```bash
python -m multiagent.demo --battery
python -m tools.agri_scenario_distribution dockerignore --set app_image --check deploy/app/Dockerfile.dockerignore
python -m tools.agri_scenario_distribution dockerignore --set planner_image --check deploy/planner/Dockerfile.dockerignore
```

El resto del paquete protegido que no aparece en `candidate/` conserva los bytes
del repositorio inicial indicados por el manifiesto. Dos tests históricos tienen
variantes explícitas para el nuevo protocolo; el parche muestra sus aserciones
exactas y los tests negativos añadidos. No hay promoción, scope humano concedido,
arranque, comandos de vehículo, commits, pushes ni merges en esta entrega.
