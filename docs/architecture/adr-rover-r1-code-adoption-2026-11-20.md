# ADR: adoptar R1 como código y separar su autoridad de la operación

Fecha: 20/11/2026. Estado: aceptado para el candidato expresamente autorizado.

Se incorpora exclusivamente el parche completo R1 con SHA-256
`4e799c0ac3143eba3871641f65f89dc665d3e1c696a35ed3be89b1fc8740ee9a`,
tras verificar los orígenes y su manifiesto autorizado. Los 13 destinos coinciden
y las 645 pruebas del árbol activo pasan. Se conservan las modificaciones previas,
las evidencias y los manifiestos históricos. No se crean commits.

La adopción no promueve las tres políticas, aplica una disposición histórica ni
permite preparar el contenedor o abrir una sesión. Se mantienen los tres flags en
False y no se ejecuta START/STOP real.

La revisión posterior de STOP confirma una ventana de procedencia de código entre
sonda y copia. Su corrección se prepara como propuesta separada: reutiliza el lector
R1 capturado, elimina la copia mutable y conserva las vallas de identidad y cierre.
No modifica lectores fijados ni sus pines y no se aplica al árbol activo.

La preparación mínima del contenedor se diseña como operación administrativa pública
con scope propio, locks, atribución e inventario. La inspección estática de su arranque
resulta compatible con infraestructura ociosa, pero no sustituye una observación de
procesos tras una activación autorizada. Su implementación queda pendiente.

La secuencia aprobable distingue tres efectos y autorizaciones: preparación del
contenedor, recuperación histórica y sesión pasiva. Los fallos temporales anteriores
permanecen abiertos para el dictamen R2. No se confunden pruebas offline con validación
SITL ni con movimiento medido.

Detalle y evidencia: [informe de adopción](rover-r1-adoption-and-r2-preparation-2026-11-20.md).
