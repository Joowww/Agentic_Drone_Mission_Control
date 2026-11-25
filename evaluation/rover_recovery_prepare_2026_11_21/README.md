# STOP V2 incorporado y preparación administrativa implementada

- STOP V2: parche autorizado `700906842ab1ca7f1ae2d54797256e4d94c4be33d7b03c918cedc1d6ccd80da3`, aplicado y 11 destinos verificados. `STOP_V2_adoption.json` conserva la lista y los hashes.
- Entrada pública: `python -m tools.recovery_environment inspect|execute`. Es independiente de START y sesiones pasivas. Inspección de solo lectura; ejecución con declaración exacta de un scope fresco y un solo intento.
- Se conservan los locks de ejecución/registro, reservas y sesiones. No se prepara con una sesión ajena abierta, un registro UNKNOWN o un trabajador host incompatible.
- Se ligan engine, contenedor, creación, imagen, configuración completa, montajes, entorno y archivos de arranque. Antes de activar se revalidan esas condiciones y las fuentes del código.
- Tras activar se exige una ejecución estable y un inventario atribuido: PID1 Bash ocioso y observador de solo lectura. Solo se espera hasta cinco segundos por inicialización conocida, sin repetir el arranque. Un proceso desconocido o resultado incierto conserva la restricción global; no hay limpieza automática.
- Se libera únicamente el lease nuevo propio tras confirmación. El registro durable de la operación se conserva; ningún registro anterior se elimina.

## Resultados

`STOP-focused.xml`: 58/58 pruebas sobre STOP V2 activo y compatibilidad. `prepare-final.xml`: 45/45 de preparación, locks y exclusión, con Docker simulado. No se repitió la suite de 688 casos. Las tres políticas permanecen en False.

Con autorización expresa de lectura se completó `inspect` contra Docker real, sin start/stop/exec. Se verificaron 2.185 entradas de arranque y el estado detenido. Un rechazo inicial por variables Python de I/O y metadatos de empaquetado se corrigió con una regla específica y un test; los controles sobre carga de código permanecen cerrados.

## Acción real pendiente de autorización

`activation-request.json` contiene el comando exacto y la declaración requerida. `prepare-scope.json` fija el alcance y sus hashes. Validez: una hora monotónica desde su creación, mismo boot host y fuentes sin cambios. Si caduca, debe generarse y revisarse otro alcance; no se reutiliza la declaración.

La operación solicitada permitiría una única activación del contenedor `0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f` y su inventario `/proc` de solo lectura. No lanza Gazebo, SITL ni vehículos, no adjunta stdin ni modifica Docker. **No se ha ejecutado.**

`functional-recovery-steps.json` enumera los siguientes pasos concretos: preparación, readiness de toolchain, recuperación histórica, sesión rover_only y ensayo de destino cercano. Las promociones, declaraciones y efectos posteriores siguen separados; preparar el contenedor no autoriza movimiento.
