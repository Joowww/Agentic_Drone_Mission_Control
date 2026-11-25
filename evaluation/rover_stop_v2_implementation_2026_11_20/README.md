# STOP V2: implementación preparada para revisión

El parche completo parte de R1 adoptado. No requiere aplicar el candidato STOP
anterior. Los cambios permanecen en una copia aislada; no se ha activado Docker.

- `candidate.patch`: implementación completa, SHA-256
  `700906842ab1ca7f1ae2d54797256e4d94c4be33d7b03c918cedc1d6ccd80da3`.
- `manifest.json`: once archivos, hashes origen/destino y transiciones exactas.
- `candidate/` y `original/`: fuentes propuestas y versiones activas conservadas.
- `tests.json`, XML/logs: regresión y resultados iniciales conservados.
- `regression-inputs.json`: módulos exactos y directorio de ejecución.
- `preservation.json`: conservación de R1 activo, históricos y políticas.
- `SHA256SUMS`: integridad del paquete.

## Cambios

1. `sim_processes.py`: clasifica el marcador diagnóstico mediante el mismo digest
   canónico, sin importar APIs de proyecto; el vacío conserva la clasificación sin
   descriptor. La sonda pasiva usa fuentes explícitos de la captura y un paquete
   capturado propio. Sus imports se limitan al catálogo capturado y biblioteca estándar.
2. El mismo lector valida el contrato positivo completo de la sonda y genera el
   runner por AST. Exige estructura y código capturado exactos, conserva una llamada
   de comprobación en el runner y vuelve a validar sesión/generación antes de cerrar.
3. `stop_sim_backend.sh`: usa esas funciones sobre la captura verificada. Conserva
   las tres comprobaciones host de identidad y la selección de la sesión, sin copias
   al contenedor ni limpieza general pasiva.
4. `historical_disposition.py`: admite enlaces exactos originales→V1, originales→V2
   y R1→V2. En este último solo cambia el lector; START conserva su hash. Los dos
   lectores R1 quedan archivados además de los originales anteriores. No se amplían
   los pines genéricos ni se cambian auditorías o autorizaciones.

Se reutilizan los tests existentes. Las fixtures devuelven ahora los cuatro campos
reales del contrato; sus comprobaciones de seguridad se mantienen. Una comprobación
textual del runner pasa a comprobar el mismo nodo de llamada mediante AST. Las
comprobaciones de versión se actualizan explícitamente a V2, conservando los casos
negativos. Se añaden 18 casos funcionales de clasificación, esquema, procedencia,
cierre de la sesión y compatibilidad de una cadena V1 preservada.

## Verificación y siguiente paso

La regresión usa el Python existente, cwd `/home/joelm` y `PYTHONPATH` de
`/tmp/rover-stop-v2-implementation-20261120/candidate`. No se instalan paquetes.
Resultado: **688/688 pruebas superadas**, sin fallos, errores ni omisiones,
incluidos los 182 casos STOP y 18 casos funcionales nuevos. El detalle figura en
`tests.json`; las repeticiones no se suman como casos distintos. Se conservan los errores iniciales de fixture y su corrección.

El código está preparado para revisión y adopción; las tres políticas permanecen
False. No se aplica ningún sucesor ni se consume una declaración real. Tras revisar
e incorporar este parche, el siguiente paso operativo será preparar la entrada
administrativa protegida del contenedor. Cualquier activación real se presentará
como acción concreta y esperará autorización; no se sustituirá por un arranque directo.

Los límites de la señalización heredada y los riesgos temporales anteriores no se
presentan como corregidos por este cambio. La validación SITL real queda pendiente.
