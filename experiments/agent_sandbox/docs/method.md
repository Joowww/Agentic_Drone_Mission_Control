# Aislamiento de herramientas y evaluación

Un agente puede producir documentos incorrectos, instrucciones incrustadas o cargas
que agoten recursos. El aislamiento limita la autoridad de la herramienta que procesa
la propuesta; no convierte esa propuesta en segura ni demuestra la intención del
operador. Por ello se separan cuatro decisiones: planificar genera una propuesta;
validar comprueba propiedades declaradas; autorizar requiere autoridad y condiciones
operativas; ejecutar produce efectos sobre el vehículo. En este módulo únicamente
se analizan propuestas. `VALIDATED` nunca autoriza un vuelo ni un movimiento terrestre.

## Frontera implementada

El baseline usa un proceso nuevo con entorno limpio, stdin nulo y descriptores
cerrados, salvo sus salidas controladas. Landlock restringe lectura a la biblioteca
del intérprete y archivos concretos de la copia; no se concede creación de archivos.
Seccomp impide sockets de cualquier familia, procesos nuevos, exec, ptrace, montajes,
acceso entre procesos y otras interfaces de alto riesgo. No se concede privilegio
adicional; no-new-privileges permanece activo. Los límites son efectivos en el kernel,
además de las comprobaciones de tamaño, esquema y número de elementos del analizador.
Los probes de pruebas son programas confiables seleccionados por los tests, no
operaciones seleccionables mediante el JSON de entrada o el contrato MCP.

El resultado del probe real está en `results/isolation-probe.json`. Se comprueban
lecturas externas, recorrido `..`, escritura externa, dispositivo existente, socket
UNIX, TCP y UDP, fork, exec y ausencia de un secreto sintético del entorno padre.
No se contacta ninguna dirección de un vehículo. El error de abrir un dispositivo
inexistente por sí solo no demostraría aislamiento; se comprueba también `/dev/null`.

No se crea una VM ni se considera Landlock una defensa contra fallos del kernel.
El host y el intérprete confiable siguen formando parte de la base de confianza.
Tampoco se protege contra un administrador hostil, un proceso host del mismo usuario
que altere el programa confiable o un control plane comprometido. El perfil no
implementa un verificador completo de todos los formatos QGC ni reglas aeronáuticas.
El contexto de batería/viento proporcionado podría ser falso: se necesita contrastarlo
con fuentes vigentes fuera de este piloto antes de cualquier autorización.

Las salidas del worker usan un conjunto fijo de archivos/descriptores con límite de
128 KiB por archivo; no se permite crear nuevos archivos para eludirlo. Esto acota el
disco de cada trabajo, sin afirmar que exista una cuota global de un filesystem.
Los archivos de entrada son copias privadas y de solo lectura. El lector del host
rechaza symlinks, directorios no regulares, entradas grandes y cambios detectables.
El padre exige un JSON completo y comprueba las huellas antes de aceptar la respuesta.

## Tiempo, cancelación y limpieza

El timeout de pared mata el grupo de procesos del trabajo; seccomp impide que el
worker cree otros procesos. `finally` retira el directorio en los caminos normales,
fallidos y cancelados. Con muerte abrupta del padre, PDEATHSIG mata al hijo; el test
real usa SIGKILL sobre un proceso de prueba y verifica que el worker no sigue activo.
SIGKILL, corte eléctrico o caída del host impiden ejecutar un `finally`: no se afirma
limpieza instantánea garantizada en esos supuestos. El journal conserva UID, PID y
su instante de inicio; el limpiador elimina solo directorios experimentales propios
cuyo proceso original ya no existe. Se ejecuta antes de nuevos trabajos y puede
invocarse con `cli reap`. La prueba de caída verifica también esa recuperación.

OpenSandbox añade la gestión remota de creación, recursos y destrucción mediante un
SDK, pero sus garantías dependen del backend. No basta con que un contenedor arranque:
se necesitan políticas efectivas de filesystem, dispositivos, privilegios, red y
recursos, y probes en ese runtime. El modo DNS no impide por sí solo acceso directo
por IP. La validación de red general requiere nftables o controles equivalentes;
el worker propuesto deniega además crear sockets con seccomp. No se proyectan sobre
OpenSandbox las pruebas que solo se ejecutaron en el baseline.

## Correlación, privacidad y medida

El plan se identifica por SHA-256 de sus bytes. La misión se enlaza a run_id, span_id,
parent_span_id y lifecycle_id únicamente cuando esos identificadores figuran en las
evidencias. Los eventos exportados conservan hashes de origen, estados y motivos de
rechazo. Una duración se usa solo si está registrada y es válida. El fin de un span
calculado a partir de inicio y duración se marca como derivado; los eventos sin
intervalo se conservan como puntos. Los tokens y costes ausentes siguen desconocidos,
sin estimarlos por el nombre del modelo. Los valores presentes se etiquetan como
mediciones reportadas por la fuente, no como facturación verificada.

La exportación Opik es local y no importa un cliente remoto. El payload tiene forma
de lotes de traces/spans; su aceptación por un servicio Opik o su SDK no se ha probado
en este sprint. El SDK Opik no estaba instalado. Los exportadores Opik existentes en
el proyecto no se sustituyen ni modifican. Los textos de petición/prompt se omiten
por defecto conservando huella; se redactan secretos conocidos y coordenadas por
claves y patrones. Esta redacción heurística no es un DLP completo. La barrera primaria
contra difusión remota es que no existe envío remoto en el flujo de demostración.

Cada señal de telemetría conserva sus timestamps observados y su frecuencia. Los
CSV usan un origen documentado: monotónico del registro o tiempo transcurrido del
observador. No se infiere sincronía entre ejecuciones a partir de relojes distintos.
No se asignan muestras de batería, error de waypoint o distancia al objetivo cuando
no están registradas con una relación temporal suficiente.

## Alcance de la evaluación

Se emplean diez casos de comprobación y cinco repeticiones por caso. Las repeticiones
estiman variación temporal del programa y no constituyen cincuenta misiones
independientes. La proporción de aceptación depende del corpus deliberadamente
adversarial; no mide la calidad general del planificador. No se ha llamado a un modelo
LLM nuevo ni a un vehículo, de modo que no se informa una nueva latencia de planificación.
La comparación local/OpenSandbox queda incompleta y sus celdas remotas no tienen valor.

Para integrar posteriormente se propone un cambio revisable del supervisor que
consuma el contrato, mantenga las políticas existentes y registre el resultado sin
elevarlo a autorización. El siguiente estudio debe añadir un runtime independiente,
probes de aislamiento allí, más planes representativos y condiciones de fallo del
control plane. Solo después procede comparar latencias, recursos y eficacia de las
restricciones entre ejecutores con las mismas entradas.

Referencias: [Landlock](https://docs.kernel.org/userspace-api/landlock.html),
[formato QGC](https://docs.qgroundcontrol.com/master/en/qgc-dev-guide/file_formats/plan.html),
[arquitectura OpenSandbox](https://open-sandbox.ai/architecture/),
[política de red](https://open-sandbox.ai/guides/network-security).
