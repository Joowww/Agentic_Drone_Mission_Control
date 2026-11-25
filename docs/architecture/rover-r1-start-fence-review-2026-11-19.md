# R1: revisión adicional de la valla de START y de las fuentes

Estado: candidata aislada, pendiente de autorización de adopción. Fecha: 19/11/2026.
Esta revisión amplía el paquete R1 sin sustituirlo ni modificar sus evidencias.
El árbol activo conserva sus scripts, ejecutores, parámetros y tres políticas.

El parche completo actualizado, el delta respecto al candidato revisado, los hashes
y las pruebas están en
[el paquete adicional](../../evaluation/rover_r1_followup_2026_11_19/README.md).
El [informe R1 anterior](rover-r1-protected-review-2026-11-19.md) conserva su valor
histórico; sus hashes destino identifican exclusivamente aquella propuesta.

## Carrera confirmada

La secuencia anterior comprobaba `StartedAt`, ejecutaba una sonda y aceptaba los
`start_ticks` de PID 1 devueltos por ella. Un reinicio entre inspección y sonda
podía asociar la generación nueva al `StartedAt` antiguo. El boot del kernel no
detecta necesariamente ese reinicio, porque puede compartirse entre contenedores.

La candidata vuelve a comprobar la identidad completa después de la sonda y justo
antes de entrar en el runner de lanzamiento. Cada comprobación compara engine,
ID completo, nombre, creación, imagen, estado ACTIVE y `StartedAt` con la ejecución
del lease. La lectura del engine rodea la inspección. Un error, JSON incompleto,
tipo contradictorio o diferencia provoca rechazo.

Una segunda inspección por sí sola dejaría otra ventana antes de `docker cp`.
Por eso la ruta pasiva deja de usar copias independientes: el despliegue de archivos
y el lanzamiento comparten un único `docker exec`, con comprobación de boot,
generación e inventario antes de escribir. El runner no puede sobrevivir al reinicio
y continuar en el namespace nuevo. START sigue sin arrancar el contenedor ni hacer
STOP o limpieza general. Los demás perfiles conservan su ruta anterior.

Esto no establece una transacción global contra administradores externos de Docker.
Si el contenedor se detiene durante el despliegue pueden quedar archivos parciales;
el lifecycle debe conservar la incertidumbre. La garantía es que no se adopta una
generación nueva para autorizar un lanzamiento de la ejecución anterior. R1 sigue
sin acreditar una ejecución operativa dentro del contenedor real.

## Una revisión de fuentes para sonda y lanzamiento

El contexto producido por el lifecycle incluye los SHA-256 de cuatro fuentes:
lector de procesos, START, catálogo de perfiles y launch `rover_only`. START exige
ese conjunto exacto, captura sus bytes en un directorio temporal privado y verifica
tanto los originales como la copia antes y después de las comprobaciones.

La sonda y el runner se generan desde esa misma captura. El runner despliega los
mismos bytes que ejecuta; no vuelve a cargar el lector desde una ruta mutable para
iniciar el launch. Los archivos desplegados se releen y comparan antes de iniciar.
El catálogo usado por el código embebido queda ligado al módulo capturado, sin
depender de un `tools.simulation_profiles` diferente en el entorno del contenedor.

Las ediciones entre comprobaciones se rechazan. Después de construir y validar el
payload final, los bytes de ejecución ya están capturados: una edición posterior
del host no se incorpora silenciosamente al payload. Los temporales se retiran al
salir del shell; las pruebas solo crean y modifican archivos de sus sandboxes.

## Pruebas y transición histórica

Las pruebas específicas cubren reinicio antes y durante la sonda, cambio de
`StartedAt` tras una inspección satisfactoria, sustitución de cada componente de
identidad, errores y estados UNKNOWN en la segunda lectura, y edición de las cuatro
fuentes tanto en la sonda como antes del lanzamiento. También verifican la captura,
el aislamiento del catálogo y el rechazo de una generación nueva antes de escribir
o lanzar. Todas las llamadas Docker de esta revisión usan dobles.

Resultado final: **645/645 pruebas distintas superadas**, sin fallos, errores ni
omisiones. Incluye 22 casos nuevos específicos y 55 pruebas focalizadas, repetidas
como subconjunto. Se comprobaron START/STOP, lifecycle, propiedad, sesiones pasivas,
locks, restricciones, recuperación, sucesores, puentes y regresión de los agentes.
Las órdenes reproducibles y las ejecuciones intermedias se conservan en `tests.json`
y sus XML/logs; no se ha repetido la suite general completa del repositorio. No se relajan
aserciones, presupuestos ni tests históricos. La fixture de Docker existente se
amplía para responder a las nuevas lecturas; conserva sus comprobaciones de efectos.

Se actualizan los hashes destino de los dos lectores y el consumidor candidato de
su transición exacta. Los hashes origen y sus copias archivadas permanecen intactos.
No se amplía `REVISABLE_PINS`. El manifiesto y el parche del primer R1, y todos los
manifiestos históricos, permanecen sin cambios. El nuevo manifiesto identifica
los nuevos bytes y deja explícito que no están adoptados.

## Camino mínimo hacia R2: tres autorizaciones distintas

### A. Preparación del contenedor, sin vehículos

No existe hoy una entrada pública revisada que permita activar únicamente el
contenedor detenido para recuperación. `run_lifecycle START` está orientado al
simulador y no debe usarse como sustituto de esa preparación. Tampoco se propone
ejecutar directamente el backend ni arrancar otro perfil.

El siguiente cambio mínimo, sujeto a revisión propia y **no implementado aquí**,
sería una operación administrativa pública de preparación para recuperación:

1. Obtener y revisar en solo lectura la identidad persistente completa y la
   configuración de ese contenedor: Entrypoint, Cmd, healthcheck, política de
   reinicio, servicios de inicio y montajes. Demostrar que activarlo solo mantiene
   una infraestructura ociosa, sin iniciar SITL, Gazebo, ROS launches o vehículos.
   Si esa demostración no es posible, rechazar la preparación; cualquier cambio de
   configuración necesita otra propuesta, sin sustituir a ciegas el contenedor.
2. Construir un alcance finito de preparación ligado al ID, engine, imagen y
   configuración revisados, operador y propietario histórico, plazo y efecto único
   permitido. Obtener aprobación humana exacta del digest de ese alcance. Esta
   revisión no define una declaración ya aceptada por una API existente.
3. Hacer que la entrada futura use el orden vigente de mutexes y registro, compruebe
   propietarios y ausencia de ejecutores incompatibles, y mantenga todas las reservas
   y restricciones históricas. No eliminar ni reinterpretar una restricción para
   obtener admisión. La coexistencia con el registro histórico requiere una regla
   administrativa expresa y revisada, no una excepción genérica.
4. Solo tras esas admisiones, permitir una activación del mismo contenedor, sin
   comandos de lanzamiento de vehículos. Registrar identidad antes/después, retorno,
   `StartedAt`, boot, generación e inventario. Si aparece un proceso prohibido o el
   resultado es incierto, no continuar ni hacer limpieza general: conservar el estado
   y solicitar una recuperación limitada al alcance autorizado.

No se ha ejecutado ninguno de estos pasos contra Docker real. La preparación no
crearía una sesión pasiva, no consumiría su scope y no concedería movimiento.

### B. Recuperación histórica

Con la infraestructura ociosa acreditada, recoger el inventario completo, actual y
atribuido por el lector revisado. Construir el nuevo sucesor y solicitar la
declaración exacta existente `AUTHORIZE_DIAGNOSTIC_DISPOSITION <owner> <scope_sha256>`.
Aplicarlo por su consumidor protegido, preservando las auditorías anteriores. La
autorización de preparación no autoriza esta escritura ni permite reciclar un digest.

### C. Apertura de sesión pasiva

Revisar por separado la promoción pasiva y sus dependencias, construir un scope
contemporáneo y obtener `AUTHORIZE_PASSIVE_ROVER_SESSION <operator_id> <scope_sha256>`.
Usar la entrada pública para su consumo único, telemetría pasiva y STOP de esa
misma sesión con inventario final. Las políticas operativa y de ensayo permanecen
cerradas. R1 no implementa ni autoriza ninguno de esos cambios.

```mermaid
flowchart LR
  R[R1: revisión y adopción de bytes] --> A[Preparación pública futura, contrato propio]
  A --> I[Contenedor ocioso e inventario completo]
  I --> B[Recuperación histórica y autorización del sucesor]
  B --> C[Promoción pasiva y autorización exacta de sesión]
  C --> P[R2: identidad, telemetría y cierre, sin movimiento]
```

## Dictamen acotado

**Sí: R1 puede someterse a adopción como cambio de código sobre estos bytes**,
con las 645 pruebas afectadas superadas y los riesgos previos explícitos. Falta la
autorización humana para aplicarlo al árbol activo. El parche completo tiene
SHA-256 `4e799c0ac3143eba3871641f65f89dc665d3e1c696a35ed3be89b1fc8740ee9a`; el nuevo manifiesto,
SHA-256 `e9c188a8abd7ae3173bdd576d179bb1a256c2d47b78fa26387ca845e1e2eb0c5`. No concede promoción de políticas, preparación del
contenedor, aplicación del sucesor, R2 ni movimiento. Las correcciones permanecen
en la copia aislada hasta recibir esa autorización.

Los dos fallos temporales del R1 anterior —doble cero del watchdog y cancelación
nativa ausente— siguen abiertos para el dictamen de R2. Su evidencia permanece en
`evaluation/rover_r1_2026_11_19/timing-followup/`. No se modifican esos módulos ni
se presentan las repeticiones positivas como correcciones. La intermitencia previa
de `test_rover_pipe_budget.py` tampoco se da por resuelta.
