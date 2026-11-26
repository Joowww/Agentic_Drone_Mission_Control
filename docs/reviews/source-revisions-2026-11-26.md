# Revisión de `start_sim_backend.sh` y `present_recovery.py` (26/11/2026)

Dos archivos fijados por revisiones anteriores cambiaron sin que las pruebas conocieran la revisión posterior.
Se ha revisado cada diff contra su contrato y se ha reconstruido la cadena desde evidencia versionada; no se ha
actualizado ningún hash a mano.

## `simulation/ros2_gazebo/scripts/start_sim_backend.sh`

- Revisado el 19/11: `660e27bf…` (`evaluation/rover_r1_followup_2026_11_19/candidate/…`).
- Actual: `0fb1aef8…` = revisado + `evaluation/rover_private_deployment_2026_11_22/implementation-source.patch`
  (`fc5b82ca…`), reproducido byte a byte; fijado por la revisión del sucesor del 24/11
  (`evaluation/rover_combined_successor_20261124T093209Z/final-review.json`, `scope.reader_hashes`).
- Diff (2 bloques): con perfil `rover_only`, la verificación del arranque usa el payload capturado
  (`guard-passive-start` + `passive-start-payload --kind verify`) dentro del entorno pasivo, y el log se lee del
  directorio privado `/tmp/tfg-passive-<sesión>`. Los demás perfiles ejecutan exactamente lo mismo que antes.
- Contrato: coherente con el despliegue privado (`sim_processes.deploy_private_passive`, hashes comprobados antes
  de escribir) y con la exclusión pasivo/diagnóstico. No relaja ninguna comprobación. **Aceptado.**

## `tools/rover_xrce_trace/present_recovery.py`

- Anterior: `89cf799c…` (versión del 10/11, `evaluation/rover_final_freshness_2026_11_22/before/…`).
- Actual: `1665856e…` = anterior + `evaluation/rover_final_freshness_2026_11_22/candidate.patch` (`27e5dd16…`,
  «reverse check PASSED» en su manifiesto), reproducido byte a byte; fijado por la misma revisión del 24/11.
- Diff: añade la base `FINAL_COMPLETE_ACQUISITION_MONOTONIC_V2`, aceptada **solo** si se prueba la continuidad
  entre preparación y adquisición final (revalidada, anterior a la ventana, mismo contexto de reloj, misma
  ejecución inicial, mismos `init_ticks`). La base antigua sigue igual; base desconocida → error.
- Contrato: más estricto, emparejado con la relectura final (`_final_environment_metadata`). **Aceptado.**

## Cómo queda protegido

`tests/fixtures/reviewed_source_revisions.json` + `tests/reviewed_revisions.py`: las pruebas
`test_stop_proposal_preserves_all_reviewed_fixed_reader_bytes` y
`test_offline_candidate_changes_only_the_exact_reader_version` recalculan en cada ejecución la cadena
ancla + parche = archivo actual = fijación de la revisión posterior. Comprobación negativa: añadir una línea sin
registrar al script hace fallar la prueba (verificado y revertido).
