# STOP V2: evidencia de auditoría bloqueada, sin candidato operativo

Se ha detenido la corrección operativa al reproducir una dependencia de proyecto
no capturada dentro de `read_process()`, perteneciente al lector fijado R1.
No se cambió el lector, no se aplicó el candidato STOP anterior y no se creó un
parche operativo V2 incompleto. `candidate_patch_sha256` es `null` en el manifiesto.

- `manifest.json`: estado bloqueado, hashes R1 y del candidato previo conservados.
- `tests.json`: 182 pruebas anteriores y 20 pruebas forenses, con su interpretación.
- `previous-182.{log,xml}`: repetición íntegra de los casos anteriores.
- `findings.{log,xml}`: reproducciones de contratos inválidos, imports y garantías.
- `audit-tests/test_rover_stop_v2_audit.py`: código de las nuevas reproducciones.
- `audit-tests.patch`: añade únicamente esos tests; no es un candidato STOP V2.
- `reviewed-sources/`: fuentes activas revisadas, sin cambios.
- `input-manifest.json`, `preservation.json`: conservación del árbol activo.
- `previous-evidence-integrity.log`: comprobación de los sellos históricos.
- `SHA256SUMS`: integridad de esta evidencia, excluyéndose a sí mismo.

Las seis pruebas que reproducen la aceptación de respuestas inválidas afirman que
el doble de Docker recibió STOP. Es una observación del defecto del candidato V1;
no es el comportamiento deseado de una versión futura ni una relajación de tests
de seguridad. No hubo Docker ni señales reales.

La copia utilizada es `/tmp/rover-stop-v2-audit-20261120/candidate`: archivos activos
R1 más los dos archivos del candidato STOP previo, exclusivamente en esa copia.
Los 182 tests conservan sus aserciones y datos. El módulo forense añade solo
reproducciones y no cambia la implementación. Se usa el Python existente y
`PYTHONPATH` de la copia con cwd `/home/joelm`.

Ejemplo de reproducción:

```bash
cd /home/joelm
PYTHONPATH=/tmp/rover-stop-v2-audit-20261120/candidate \
 /home/joelm/TFG/Agentic_Drone_Mission_Control/.venv/bin/python -m pytest \
 /tmp/rover-stop-v2-audit-20261120/candidate/tests/test_rover_stop_v2_audit.py -q
```

Informe de código, matriz de garantías y transición pendiente:
[auditoría STOP V2](../../docs/architecture/rover-stop-v2-audit-2026-11-20.md).
