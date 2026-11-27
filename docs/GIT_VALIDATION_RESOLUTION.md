# Integración preparada de la corrección de validación

Solo se ha trabajado en `feature/tfg-functional-integration`. No se ejecutó cherry-pick, merge o push sobre
la unificada. La comprobación dirigida está en `evaluation/validation_resolution_20261127/git-compatibility.json`.

## Base observada y prueba de aplicación

La rama unificada local consultada sigue en `cc6cd73a01e8dfb92386e4e69876cc2fa377a058`, ancestro de la entrega.
La consulta de origin no anunció una referencia `integration/tfg-2026-11-25` con ese nombre; no se afirma
haber validado una rama remota que no se anunció. Repetir la comprobación dirigida si el destino avanza.

La serie de código hasta `2bd4653ed` se aplica completa a un índice Git temporal partiendo de esa base,
con `git apply --cached --check`. Se compara el árbol resultante con el árbol de origen. El índice normal,
los checkouts y las referencias de destino no cambian. Esta prueba comprueba aplicación de parches;
los tests funcionales se ejecutaron en el worktree propio. No es un merge ni valida cambios futuros.
El commit de documentación/evidencia que contiene esta guía es posterior y añade archivos nuevos.

## Orden de incorporación

Si el destino ya contiene la entrega `cc9f8583e`, los nuevos commits son:

1. `70868272a`: geometría cerrada exacta, transmisión explícita de política de misión, guardas de
   finalización observada y regresiones. Incluye la evaluación por scope para no alterar etiquetas.
2. `2bd4653ed`: demo de resolución, revisión caso por caso y contraste de scopes con entradas congeladas.
3. Commit que contiene `evaluation/validation_resolution_20261127/REPORT.md`: resultados, gráficos y guías.
   Obtenerlo con `git log -1 --format=%H -- evaluation/validation_resolution_20261127/REPORT.md`.

Si se parte de la unificada `cc6cd73a0` sin los experimentos, aplicar primero los commits en
`docs/GIT_INTEGRATION_EXPERIMENTS.md`, resolviendo su antiguo punto 14 como `cc9f8583e`, y después los tres
anteriores. La lista exacta preparada está en `cherry-pick-order.txt` dentro de la evidencia nueva.
No duplicar commits ya equivalentes por cherry-pick; comprobar la historia/equivalencia antes.

Trabajar en otra rama de revisión cuando se autorice la incorporación; nunca aplicar la serie directamente
sobre un checkout con cambios ajenos. Ante conflictos, inspeccionar por componente o abortar el cherry-pick.
No actualizar hashes de planes o revisión para hacer pasar verificaciones.

## Superficies y riesgos

- `pilot/validator.py`: nuevo error FORBIDDEN_SEGMENT_INTERSECTION; los errores anteriores permanecen en las
  evidencias históricas. Consumidores que dependan del código antiguo deben actualizar su mapeo.
- `supervisor/sandbox_analysis.py`: transmite `completion_policy` en misiones Copter completas. Sigue apagado
  por defecto y consultivo. El perfil estructural no se convierte en aprobación ni en observación de vuelo.
- `supervisor/completion.py` y `multi_vehicle.py`: un futuro adaptador real necesita raíz de evidencia
  confiable e informe vinculado al run. La mera etiqueta REAL_SITL ya no permite completar; revisar cualquier
  adaptador paralelo antes de integrarlo, sin inventar evidencia para compatibilidad.
- `supervisor/{executors,results}.py`: criterios de finalización ausentes o contradictorios ya no se aceptan
  como éxito. Se añade completion_confirmed para diferenciarlo de la confirmación de intento. Revisar
  consumidores de estados nuevos INCOMPLETE/COMPLETION_UNCONFIRMED.
- `reference_eval.py`: parámetro opcional mission_policy y columnas de scopes. Su valor por defecto conserva
  la medición de archivo/restricciones; las etiquetas v1 no cambian.
- No hay dependencias obligatorias nuevas. Fraction y las lecturas de evidencia usan stdlib; gráficos usan
  el lock científico opcional existente. El código no habilita runtime OpenSandbox.

## Tests mínimos y aceptación

Tras el primer incremento:

```bash
.venv/bin/python -m pytest -q tests/test_validation_resolution.py \
  tests/test_supervisor_multi_vehicle.py tests/test_supervisor_integration.py \
  tests/test_supervisor_rover_plan_execution.py experiments/agent_sandbox/tests
```

Tras el segundo, ejecutar la demo resolution en ruta nueva y `demo --verify-only`. Comprobar que la tabla
conserva las 24 etiquetas, los dos scopes y las causas. Los límites no cambian y el contacto con una zona
prohibida sigue rechazándose. Para una revisión con nuevas modificaciones del supervisor, repetir las
regresiones dirigidas de supervisor, MCP, Opik y visor, dejando desactivados los tests de modelos reales.

La entrega actual no ejecuta tests que accedan al checkout de SafeFlight Desktop. Su compatibilidad externa
no se da por demostrada en este incremento; se verifican los contratos y resultados del supervisor propio.

Tras el commit de evidencia, verificar SHA256SUMS de los tres bundles y los hashes de la referencia v1.
`demo --verify-only` comprueba el nuevo bundle. Las referencias POSTHOC y SUMMARY_ONLY no se reclasifican.
No probar esta incorporación arrancando hardware o un runtime real.

## Rollback

La primera medida reversible es retirar `--experimental-analysis`/`TFG_PLAN_ANALYSIS` del entorno propio;
no borrar planes o evidencias ya generados. No modifica las guardas de finalización.

Para retirar la entrega en una rama de revisión, revertir primero su commit de documentación/evidencia,
luego `2bd4653ed`. Usar los hashes resultantes si se incorporó mediante cherry-pick. `git revert` produce
historia auditable; no usar reset --hard sobre trabajo compartido.

El primer commit combina correcciones de validación y guardas de seguridad. Revertirlo sin una protección
equivalente reintroduciría el comportamiento que permitía completar por una etiqueta del adaptador: no debe
usarse como rollback operativo. Conservar las guardas o preparar un revert parcial revisado, manteniendo
inactivos los adaptadores reales no acreditados. No desactivar failsafes, fabricar criterios ni restaurar
etiquetas de éxito como solución de compatibilidad. Ningún contenedor o simulador ajeno necesita detenerse.
