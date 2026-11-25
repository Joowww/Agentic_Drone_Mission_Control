# R1 adoptado como código; preparación y R2 pendientes

La autorización del usuario identifica el parche completo SHA-256
`4e799c0ac3143eba3871641f65f89dc665d3e1c696a35ed3be89b1fc8740ee9a`
y el manifiesto SHA-256
`e9c188a8abd7ae3173bdd576d179bb1a256c2d47b78fa26387ca845e1e2eb0c5`.
Se aplicó exclusivamente ese parche sobre `dev/simulation-recovery-week1`.

- `preflight.json`: verificación previa de rama, HEAD, orígenes e insumos existentes.
- `git-status-before.txt`: cambios previos conservados, incluidos integración y QGC.
- `adoption.json`: 13 destinos aplicados y hashes verificados.
- `original/`: siete archivos sustituidos, conservados antes de la aplicación.
- `preservation-final.json`: comprobación final de los insumos y destinos autorizados.
- `policies.json`: las tres constantes activas en False, verificadas por AST.
- `active-tests.{xml,log}` y `tests.json`: 645 pruebas superadas en el árbol activo.
- `stop-proposal/`: parche de STOP y tests nuevos, con manifiesto propio; **no aplicado**.
- `stop-proposal-final.{xml,log}`: 182 pruebas de la propuesta y fronteras originales.
- `stop-proposal.{xml,log}`, `stop-compatibility.{xml,log}`: ejecuciones previas conservadas.
- `container-config.json`, `container-stdio.json`: configuración efectiva, imagen y estado.
- `startup-environment-selected.json`: solo variables relevantes de arranque, sin volcado general.
- `startup-files/`, `startup-index/`, `startup-hooks/`: archivos leídos y sin ejecutar.
- `startup-hooks.json`: manifiesto de 2.064 consultas y 1.914 archivos del grafo ampliado.
- `startup-selected-hooks.json`: selección estática de DSV y tres hooks shell efectivos.
- `startup-fallbacks.json`: 98 alternativas ausentes verificadas, sin errores desconocidos.
- `startup-completion-helpers.json`: lectura del generador de completado, sin ejecutarlo.
- `container-state-final.json`: comprobación final de que sigue detenido y sin otra ejecución.
- `*-integrity.log`: verificación de los cuatro sellos previos, sin modificarlos.
- `SHA256SUMS`: integridad de esta entrega, excluyéndose a sí mismo.

Las primeras consultas de inspección fallaron porque el formato accedía a campos
opcionales ausentes (`Healthcheck` y `User` de imagen). Se conservaron los errores y
se repitió la lectura con acceso seguro a campos opcionales. `container-config.json`
contiene la observación completa que sustituyó ese resultado de colección UNKNOWN.
No se alteró el contenedor para resolverlo.

## Reproducción de los tests activos

Ejecutar el Python existente desde el repositorio activo, con `PYTHONPATH` apuntando
al mismo repositorio y la lista de módulos de
`evaluation/rover_r1_followup_2026_11_19/affected-test-inputs.json`.
Las fixtures aíslan locks y estado; las llamadas START/STOP de las pruebas usan dobles.
No se modificaron los tests autorizados ni se repitió la suite general completa.

La propuesta STOP se probó en `/tmp/rover-r1-stop-review-20261120` sobre una copia
de las fuentes adoptadas. Sus 25 casos nuevos y los tests originales se ejecutaron
con Docker simulado y datos temporales; no se ejecutó el cierre contra Docker real.
`git apply --check` del parche propuesto pasa sobre R1 activo, sin aplicarlo.

Los lectores fijados y su protocolo de transición permanecen idénticos a R1: la
propuesta modifica únicamente STOP, que no es un lector fijado, y añade un test.
Su adopción exige una autorización nueva; la autorización de R1 no la cubre.

## Alcance operativo

Las consultas reales se limitaron a metadatos y `docker cp <id>:<ruta> -` de lectura
sobre el contenedor detenido. No hubo start, exec, stop, Gazebo, SITL ni comandos de
vehículo reales. Los scripts leídos no se ejecutaron ni se evaluó su salida.
La preparación administrativa se diseña, pero no se implementa ni autoriza aquí.

Se mantienen abiertos el doble cero del watchdog, la cancelación nativa ausente y
la intermitencia previa del presupuesto de pipe. No se modificaron sus módulos.

Informe de ocho puntos y diseño de la entrada administrativa:
[arquitectura de adopción y preparación](../../docs/architecture/rover-r1-adoption-and-r2-preparation-2026-11-20.md).
