# ADR: candidato R1 de propiedad pasiva y transición exacta de lectores

Fecha: 19/11/2026. Estado: propuesta técnica preparada; adopción y operación pendientes.

## Contexto

El START pasivo alcanza una limpieza general y no deja marcas suficientes para
atribuir sus procesos. El STOP activo lo rechaza de forma preventiva. Dos fuentes
necesarias para corregirlo son lectores fijados por la recuperación histórica.
El cierre por el procedimiento existente carece de inventario actual completo;
el contenedor está detenido y R1 no permite iniciarlo.

## Decisión propuesta

Mantener los scripts activos y las tres políticas cerradas. Preparar en una copia
aislada el START sin limpieza, el STOP de la misma sesión y la identidad conjunta
de owner, boot, ejecución del contenedor y generación del proceso. Conservar las
reservas ante cualquier cierre incierto. Los modos pasivo, diagnóstico y ordinario
siguen siendo excluyentes y la entrada pública mantiene su lease heredado obligatorio.

Preparar `ROVER_PROCESS_READERS_SUCCESSOR_V1` como una transición atómica de dos
pares exactos de fuentes. Los bytes originales se archivan y ambas versiones se
verifican antes de construir el enlace. No se amplía `REVISABLE_PINS`, no se cambian
los manifiestos sellados ni se reutilizan las declaraciones históricas.

La propuesta se identifica por el manifiesto independiente R1, SHA-256
`21e26348797e4c095f6763718885493761c35e51ed1ca1ce8e1410076f3f86f1`.
Su adopción requiere revisión humana. La aplicación de un sucesor seguirá exigiendo
observaciones actuales completas y `AUTHORIZE_DIAGNOSTIC_DISPOSITION` con owner y
digest nuevos. Una aprobación de fuentes no sustituye esa declaración, la promoción
pasiva separada ni el scope de sesión de R2.

## Alternativas consideradas

- Cerrar primero con los lectores vigentes: conserva el protocolo actual, pero
  está bloqueado por el inventario UNKNOWN; requiere preparación futura autorizada.
- Preparar el par verificado: permite revisar y probar la corrección ahora,
  preservando los originales y los rechazos de cambios ajenos. Es la propuesta R1.
- Ampliar pines genéricos o reaplicar los scripts antiguos: no ofrece una revisión
  exacta de los bytes ni resuelve los defectos identificados; se descarta.

## Consecuencias y límites

Los tests candidatos de protocolo deben comprobar los campos nuevos y sus bytes
exactos. Dos variantes sustituyen invariantes de versión anteriores por comprobaciones
explícitas del nuevo par, con rechazos negativos adicionales. Los tests activos
originales y los presupuestos temporales se conservan. Los logs negativos forman
parte de la evidencia; una repetición positiva no borra un fallo anterior.

La validación de R1 usa procesos y Docker simulados. La evidencia no acredita una
sesión real, telemetría, movimiento ni parada física. La generación de PID 1 añade
una valla frente a reinicios del contenedor que comparten boot de kernel; no convierte
una lectura de `/proc` en una instantánea atómica.

La adopción del candidato y la preparación del contenedor activo son trabajo futuro.
R2 necesita la revisión de dependencias pendientes, recuperación actual, política
pasiva promovida por separado y declaración de sesión consumible una sola vez.
Los flags de ejecución operativa y ensayo de movimiento continuarán desactivados.

Referencias: [informe R1](rover-r1-protected-review-2026-11-19.md),
[manifiesto](../../evaluation/rover_r1_2026_11_19/manifest.json),
[ADR anterior](adr-rover-session-promotion.md).
