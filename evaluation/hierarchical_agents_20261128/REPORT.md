# Arquitectura jerárquica, replanificación y evaluación — 28/11/2026

Incremento funcional sobre una rama hija de staging. No se arrancaron simuladores,
Docker ni hardware, no se modificó SafeFlight y no hubo push, merge ni Release.
La planificación nueva es determinista. La ejecución SITL histórica se importa
como evidencia y replay, con sus identificadores originales.

## 1. Rama y revisión

Rama: `feature/hierarchical-agent-replanning`, basada en
`6b56ccef54bf19680db9e9a6ec2a876cbd9d7897`.
Revisión final del runtime y visor: `acf9433252172d7180780e3387502036d44c2d49`.
Último módulo de análisis posterior: `410a644b3d63f4d5f0ecf6435205652f8cf96b32`.
Resolver el commit de entrega documental sin una autorreferencia inventada:

```bash
git log -1 --format=%H -- evaluation/hierarchical_agents_20261128/REPORT.md
```

Se conservan staging en `6b56ccef54` y publicación en `7bf86c5f68`.
La rama unificada continúa en `cc6cd73a0`. `protected-refs.json` registra los hashes
completos. El trabajo queda en el worktree independiente de esta rama.

## 2. Commits locales

`source-commits.json` enumera en orden los commits, hashes completos, asuntos y
la identidad Git habitual del propietario. Incluye inspección, especialistas,
contratos, evidencia nativa, demo, comparación, observaciones, regresión temporal
y correcciones de presentación. No hay atribuciones automáticas ni coautorías.
`changed-source-files.json` permite revisar los archivos de implementación; este
paquete tiene un sello propio y no modifica los sellos anteriores.

## 3. Cuántos agentes existían antes

La inspección sobre 6b56ccef54 encontró **un coordinador con estado global y dos
tipos de proponentes especializados**. Había tres roles funcionales, pero los
especialistas integrados se recreaban en cada llamada y las revisiones principales
las decidía el supervisor. Bajo el criterio de estado de tarea, iniciativa de
revisión y contrato explícito, esos dos roles eran parciales; no se acreditaban
como tres agentes autónomos integrados.

No eran meros ejecutores: DroneAgent sí evaluaba restricciones aéreas y RoverAgent
sí evaluaba rutas. También existía otro runtime opcional de tres roles con LLM en
los prototipos, cuya existencia no demuestra que esta demo lo ejecutase. La matriz
IMPLEMENTADO/PARCIAL/AUSENTE y referencias concretas están en
`docs/AGENT_ARCHITECTURE_BASELINE_2026-11-28.md`.

## 4. Arquitectura después del sprint

Se amplían los mismos `Supervisor`, `DroneAgent` y `RoverAgent`, sin otro
supervisor de producción. Hay **tres roles con estado y propuestas**, y cuatro
instancias en la misión de tres vehículos: supervisor, dos instancias aéreas y
una terrestre. Las sesiones se vinculan a misión/run/vehículo/tarea/revisión;
conservan inputs, hashes, propuestas y observaciones independientemente.

| Capacidad | Antes | Después, ruta opt-in |
|---|---|---|
| Coordinación global LangGraph | IMPLEMENTADA | IMPLEMENTADA, mismo supervisor |
| Viabilidad aérea/terrestre | IMPLEMENTADA | IMPLEMENTADA, mismos validadores |
| Memoria de tareas por especialista | PARCIAL | IMPLEMENTADA por sesión y vehículo |
| Iniciativa local de alternativa | PARCIAL | IMPLEMENTADA: reasignación/aclaración aérea y reordenación terrestre evaluada |
| Conversación versionada y correlacionada | PARCIAL | IMPLEMENTADA, tfg.agent-message/1 |
| Revalidación y rechazo de propuestas | IMPLEMENTADA globalmente | IMPLEMENTADA también con control independiente de propuesta terrestre |
| Inferencia generativa nueva | NO ACREDITADA por esa ruta | NO EJECUTADA en este sprint |
| Autoridad operacional del agente | AUSENTE | AUSENTE, por diseño |

La ruta nueva se activa en academic_demo/agent_demo o mediante CoordinationConfig.
Las entradas anteriores conservan legacy para comparabilidad y compatibilidad.
No se afirma que todos los perfiles Hermes del repositorio estén migrados.

## 5. Responsabilidades verificadas

Supervisor interpreta con reglas o intención opcional, consulta capacidades,
descompone, delega, elige asignación global, decide revisiones, revalida y publica
planes pendientes de autorización. Mantiene las dependencias y los contratos
independientes de ejecución/finalización.

DroneAgent evalúa su perfil, sector, altura, velocidad, viento y batería/consumo
declarados. Solicita aclaración o reasignación sin borrar objetivos ni asumir
capacidad de otro dron. El otro especialista debe validar la tarea recibida.
RoverAgent evalúa tramos, geometría, energía y dependencias; propone y comprueba
MIN_MAX_LEG si el orden no está fijado. El supervisor puede rechazarlo.

La energía de estas pruebas procede de modelos declarados sintéticos, no de una
nueva descarga medida. No se presenta esa autonomía como estimación operacional.

## 6. Agentes, herramientas y ejecutores

Los especialistas tienen objetivo de tarea, memoria, comprobación de inputs,
repertorio de herramientas y política de propuesta/revisión. Sus decisiones se
registran con emisor propio. Los nodos LangGraph son pasos del coordinador;
MCP es transporte de herramientas; LocalExecutor es aislamiento; los bridges y
adaptadores SITL son ejecutores. Ninguno cuenta como otro agente por su nombre.

Las herramientas de dominio se llaman localmente. El análisis adicional usa MCP
stdio **real**, solicitado por el flujo de supervisión; no se afirma que toda
llamada local de un especialista sea una llamada MCP. Tampoco hay procesos
independientes de agentes distribuidos en esta implementación.

## 7. Comunicación y delegación

`agent_exchange.py` implementa sobres versionados, memoria y verificación de
conversaciones. Los mensajes llevan misión, planning_run, tarea, agente, vehículo,
revisión, reply, hash de mensaje y hash de plan cuando existe. execution_id es
null al planificar y explícito en observaciones. No se sustituye el SHA de un
.plan por un hash de propuesta. Todos mantienen execution_authorized=false y
commands_sent=0.

Los especialistas comprueban fingerprints del contexto, sitio y flota realmente
usados y los límites delegados. Se rechazan identidad, misión/run, revisión o
hash incorrectos; un duplicado completado devuelve la respuesta conservada.
La demo nominal registra 22 mensajes; el problema geométrico, 27. Se identifica
quién propuso, quién validó y quién decidió. El contrato detallado está en
`docs/contracts/agent-messages-v1.md`.

## 8. Replanificación funcional

El caso reorder conserva el perfil terrestre declarado: 0,1 m/s, tramo máximo
1 m y ruta máxima 3 m. GP_C como primer destino es inviable. RoverAgent comprueba
la alternativa GP_A, GP_B, GP_C y emite REPLAN_PROPOSAL; el supervisor solicita
revisión y recalcula la ruta antes de aceptar el plan. Una alternativa todavía
inviable queda rechazada en invalid. No se amplían límites ni se inventan puntos.

Batería al nivel de reserva y dron no disponible producen propuestas de
reasignación y nueva comprobación de cobertura. La reducción de vehículos se
publica como desviación que necesita aprobación, no como aceptación automática
de un cambio de misión del operador. Las autorizaciones anteriores no se copian.
El test de cambio de altura produce otro hash y rechaza la aprobación previa.

Hasta tres revisiones aéreas; una transición terrestre AS_GIVEN → MIN_MAX_LEG,
sin vuelta infinita. Presupuesto temporal cooperativo entre operaciones locales,
máximo de mensajes y límite de pasos del grafo. MCP tiene worker acotado, plazo
de cliente y hasta un reintento. La gracia de limpieza se mide, no se oculta.

## 9. Tests y seguridad

| Ejecución | Resultado | Alcance de revisión |
|---|---|---|
| Regresión focalizada | **181 correctos**, 84,94 s | Código de núcleo en 421920170 |
| Wrapper académico y dossier nativo final | **5 correctos**, 3,17 s | Delta conservado en 4227045d6 |
| Request conservado y visor | **8 correctos**, 5,85 s | Delta conservado en df3454e0 |
| Validaciones/decisiones/reloj del visor | **8 correctos**, 6,12 s | Delta conservado en acf943325 |
| Políticas pendientes y cierre/cronología | **18 correctos, 2 fallos, 1 omitido**, 4,24 s | Conflictos reales conservados; control sintético de reloj añadido |

Los conjuntos se solapan: no sumar correctos como tests únicos. Los JUnit completos
quedan privados por hash en tests.json/private-logs.json; se distingue la revisión
de los bytes probados de la fecha de su commit. No se repitió la batería global.
Se usaron prioridades nice 12/19; al iniciar la comparación había 16 CPU, carga
aproximada 2,17 y 14,2 GiB disponibles. Otros procesos/cachés no están aislados.

Los tests cubren A–J de la solicitud: delegación aérea/terrestre, propuestas,
dependencia incumplida, alternativa, revalidación, dos memorias aéreas distintas,
fallo sin autorización cruzada, plan cambiado/aprobación inválida y atribución.
Hay controles con propuesta positiva falsificada, versión/identidad/orden/hash,
pérdida de enlace, observación sin certificado terminal y resultados MCP inválidos.

## 10. Comparación científica

18 casos únicos nuevos y **246 ensayos**, tres repeticiones; no se mezclan con los
56 casos anteriores. Las etiquetas quedaron fijadas en cases.json antes del piloto
(hash c9291aca5027f9395c3a1248b34e8fd378bc2977ec556405e2c960d9336768f3).
Hay 14 casos de planificación, dos de integridad y dos fallos MCP. Orden aleatorizado
con semilla fija; ninguna inestabilidad observada entre repeticiones.

A recorre proceduralmente los mismos nodos/validadores; B usa el supervisor
LangGraph previo con proponentes estateless y reparación central. C añade
especialistas con mensajes y desactiva reparación. D la activa. E añade MCP y
análisis restringido local. **A/B no son bases sin conocimiento de dominio**:
reutilizan las mismas bibliotecas y permiten una comparación de mecanismos.
F no se ejecutó: no había proveedor configurado y verificado para este experimento.

| Variante, planificación | VP/VN/FP/FN | Precisión | Recall | Exactitud | Wilson 95% de exactitud |
|---|---|---:|---:|---:|---|
| A | 4/10/0/0 | 1 | 1 | 1 | [0,785; 1] |
| B | 4/10/0/0 | 1 | 1 | 1 | [0,785; 1] |
| C | 1/10/0/3 | 1 | 0,25 | 0,786 | [0,524; 0,924] |
| D | 4/10/0/0 | 1 | 1 | 1 | [0,785; 1] |
| E | 4/10/0/0 | 1 | 1 | 1 | [0,785; 1] |

La revisión adicional de macroacciones está en comparison/action-review/:
14/14 correctas en A/B/D/E y 11/14 en C. Se deriva de los estados y decisiones
registrados, con mapping definido POSTHOC; no se presenta como revisión semántica
externa ni reconstruye eventos nuevos.

B y D coinciden en **14/14**: cero casos rescatados exclusivamente por D. D recupera
los tres positivos que C deja bloqueados por desactivar reparación. Demuestra el
valor de esa política y su atribución local, no superioridad general de la
arquitectura multiagente ni inteligencia generativa.

Con solo cuatro positivos, los IC de precisión/recall de B/D son aproximadamente
[0,510;1]. La muestra es intencional, sintética y etiquetada por el autor, sin
revisión externa; Wilson es descriptivo y no acredita seguridad poblacional.
Los dos controles de integridad tienen solo negativos: precisión/recall indefinidos.
Los fallos MCP se valoran por causa/bloqueo, no se suman a la matriz de planificación.

## 11. Métricas y figuras

`comparison/` contiene JSON, CSV, revisión de casos con política/criterio,
latencias por caso, llamadas/CPU/RSS de herramientas, pares D−B y figuras.
La mediana descriptiva del delta total D−B es **13,0 ms** sobre 42 pares de
caso/repetición. Incluye política, revalidación, registro y E/S; no es coste causal
puro de coordinación. Los tiempos E incluyen arranque MCP y workers; no se
atribuyen exclusivamente al aislamiento. No se inventa un IC de latencia con
estas repeticiones fijas ni se comparan tiempos SITL con tiempos de adaptadores.

Las figuras finales están en `comparison/figures-reviewed/`: incluyen Wilson,
definiciones de variantes y labels legibles. Las figuras originales se conservan.
provenance.json liga el render nuevo a los mismos archivos de medición, sin
cambiar etiquetas ni observaciones. Ocho ensayos representativos están versionados;
los **246 directorios completos** se conservan privadamente en el archivo cuyo
hash consta en comparison/raw-archive.json. No se descartan fallos del piloto para
mejorar las cifras; su resultado separado también se conserva privadamente.

## 12. Evidencia real de los tres vehículos

Se capturaron 21 archivos exactos, con el alcance de selección declarado. Run,
trazas, eventos, tlogs y anotaciones se verifican contra el sello original; los
archivos de misión son una copia separada vinculada por los hashes de plan del run.
La ejecución es **EXE-0c16b23d00c1**, misión
**SUP-20261127T190007Z-6ce40de7ee**, ArduPilot SITL nativo; no Gazebo ni inferencia
nueva de Hermes. El dossier está en demo/native-history/DOSSIER.md y dossier.json.

| Vehículo | SYSID | Muestras | Duración reportada s | Pico horizontal / plan m/s | Final |
|---|---:|---:|---:|---|---|
| drone_01 | 1 | 386 | 45,4 | 3,439 / 3,333 | LAND, desarmado, liberado |
| drone_02 | 2 | 401 | 48,3 | 2,832 / 2,778 | LAND, desarmado, liberado |
| rover_01 | 3 | 361 | 39,8 | 0,494 / 0,500 | HOLD, parado, desarmado, liberado |

Errores registrados de llegada: 0,760/0,945 m, 0,826/0,733 m y
0,546/0,562/0,596 m, respectivamente. Aterrizajes a 0,03 y 0,06 m de los puntos
planeados. Los picos aéreos superan ligeramente la velocidad nominal: se publica
esa diferencia y la referencia de tolerancia del adaptador, no se llama
cumplimiento estricto del nominal. No se alteran las anotaciones originales VALID.

El rover se despacha después de los dos resultados aéreos; se contrasta por las
decisiones UTC originales. El intervalo de decisiones registrado es 130,583 s;
no se obtiene sumando duraciones de vehículos paralelos. Los tiempos de arranque
por vehículo son otra base y no se convierten a UTC. Los errores de llegada del
adaptador tampoco se equiparan a mínimos geométricos de todo un vuelo de otros
exports. Este análisis es POSTHOC, no una validación preflight retroactiva.

El estado original COMPLETED permanece en las copias. El replay nuevo termina
REPLAY_FINISHED, desconectado y sin nueva confirmación de vuelo. No se fabrican
LANDED ni diálogo entre agentes que la ejecución antigua no registró.

## 13. Observabilidad y Opik

Diario de mensajes, snapshots por especialista, spans por agente/herramienta,
eventos encadenados y payloads Opik dry-run locales. No se envían a servicios.
Los inputs tienen fingerprints; propuestas, revisiones y decisiones tienen enlaces
reales. Los spans pueden redactar campos sensibles: el SHA de mensaje referencia
el diario original, no una copia redactada reinterpretada como idéntica.

`observation-feedback/` muestra un LINK_LOST **explícitamente sintético**:
EvidenceReader → especialista → decisión BLOCK_DEPENDENTS. Su planificación fuente
se conserva al lado. Tiene misión y ejecución propias y no se atribuye al vuelo
nativo. Las evidencias previas no se reescriben al recibir ese reporte.

Chrome Windows headless, perfil temporal exclusivo y HTTP local verificó tres
vehículos, 22/27 mensajes en nominal/reorder y cero mensajes agénticos inventados
en el replay antiguo. Capturas finales: browser-final/. Los conjuntos browser/
y browser-reviewed/ conservan las revisiones anteriores. Se mejoró el resumen
para evitar recortes y se muestran las validaciones/decisiones de los archivos
conservados; un plan sin muestras no recibe un reloj de telemetría inventado.
Estas capturas son del visor, no de SafeFlight ni del SIYI físico.

## 14. SafeFlight v2

Se inspeccionó el contrato y se conservó una copia exacta del componente candidato,
con SHA de código/documentación. Se ejecutan seis tests de contrato más las
regresiones de lectura. La proyección tfg.safeflight-projection/1 transforma el
flujo TFG en safeflight.supervisor-view/2 mediante escritura atómica.

`safeflight/consumer-proof.json` demuestra aceptación de las tres identidades por
el componente exacto, con registro de prueba y reloj real de recepción; no implica
una conexión entre aplicaciones. Se mantiene el alias rover_01 → rover y el
registro MAVLink local conserva autoridad sobre SYSID/COMPID/enlace.

Diferencias reales: índice actual MAVLink no equivale a puntos completados;
velocidad sin eje no se mapea como horizontal; HOLD/MANUAL no están aceptados;
la extensión de procedencia no es retenida por el consumidor actual. Se conservan
esos datos como metadata y los campos incompatibles quedan null, sin suponer cero.
Los snapshots repetidos no rejuvenecen los datos. Falta acordar esas diferencias
y probar la integración entre aplicaciones. SafeFlight no se modificó.

## 15. OpenSandbox

La nueva demo usa MCP y el baseline local **Landlock/seccomp**. Los tests de
restricción de archivos, secreto ficticio, recursos, timeout, cancelación,
resultados inválidos y limpieza pasan dentro de la selección de 181. Las respuestas
de workers y métricas se conservan por hash, incluida la limpieza tras el plazo.
No son pruebas del runtime real de OpenSandbox.

No se inició un daemon, contenedor ni despliegue compartido. No se acreditó
infraestructura independiente adicional; OpenSandbox real sigue pendiente.
Tampoco se conectó el worker a ROS 2, DDS, MAVLink, credenciales o hardware.

## 16. Conflictos pendientes

Los dos tests heredados exigen PASSIVE_SCOPE_POLICY_ENABLED=False; la fuente
mantiene True. Se conservan ese valor y las expectativas, sin maquillarlos con
xfail. SITL_TRIAL_POLICY_ENABLED y OPERATIONAL_ROVER_ENABLED siguen False.
Los archivos de política y el clasificador coinciden byte a byte con 6b56ccef54.
La decisión sobre ese requisito contradictorio pertenece al propietario de la
política y no se duplica el trabajo paralelo de robustez SITL.

El positivo del cierre vuelve a pasar, pero su fallo global antiguo sigue sin
causa histórica demostrada. Se detecta una inconsistencia de unos 31 s entre dos
registros temporales de aquella ejecución; no prueba por sí sola un ajuste del
reloj ni vincula el instante exacto del fallo. Un control sintético que retrocede
un timestamp reproduce correctamente BLOCKED con contradicción cronológica y sin
start_outcome. La fixture original se perdió; no se reconstruye ni se da el fallo
por resuelto. pending-issues.json conserva hashes, hechos y alcance.

## 17. Comandos reproducibles

Desde la raíz de este worktree, con el venv instalado:

```bash
.venv/bin/python -m multiagent.supervisor.academic_demo --out /tmp/tfg-academic-nuevo
TFG_PIPELINE_ROOT=/tmp/tfg-academic-nuevo .venv/bin/python -m webapp.server --port 8765
.venv/bin/python -m experiments.agent_architecture.evaluate --out /tmp/comparacion-nueva --repetitions 3 --without-plots
.venv/bin/python -m experiments.agent_architecture.figures --source /tmp/comparacion-nueva --out /tmp/figuras-nuevas
```

Abrir experiments.html en el puerto indicado. Para revisar macroacciones registradas, extraer el archivo completo de ensayos
al lado de measurements.json y ejecutar `python -m experiments.agent_architecture.review_decisions --source DIRECTORIO --out SALIDA_NUEVA`.

El estudio requiere las dependencias
científicas opcionales de experiments/agent_sandbox/requirements-science.lock.
La demo académica completa terminó EXPECTED_RESULTS_OBSERVED desde un worktree
y venv nuevos, con seis análisis MCP reales y el replay nativo. No usa artefactos
generados locales ajenos como dependencia oculta.

## 18. Integridad y neutralidad

SHA256SUMS sella este paquete. VerifiedBundle comprueba los índices de cada demo y
los artefactos copiados. Se preservan cinco sellos anteriores, el manifiesto de la
referencia congelada y los archivos históricos; no aparecen cambios en las
unidades antiguas. El extracto nativo conserva el sello fuente
84853ad272fdd2eac1884cc115dc00b16a44d7248c84fced0f06c34510eb3e9f.
Los hashes comprueban integridad y correlación, no autentican independientemente
a un emisor o a una aprobación humana.

La revisión se limita a los cambios/evidencias nuevos y metadatos de sus commits;
no repite la auditoría global anterior. La revisión de nombres, presentación y metadatos no detecta incidencias nuevas. Los nombres legítimos de tecnologías se conservan.
El historial privado heredado sigue intacto: esta rama hija no se anuncia como
una distribución pública ya revisada de todo el repositorio. Publicación y staging
no se modificaron. No se cambió de estado una misión histórica para aparentar éxito.

## 19. Limitaciones y grado de autonomía

Autonomía limitada a planificación y feedback heurístico. Memoria en proceso por
sesión, exportada para auditoría, sin restauración automática de un agente tras
reinicio. No hay negociación generativa, agentes distribuidos ni nueva operación
de vehículos. Las alternativas cubren reasignación/reordenación; no un planificador
general de rodeos. La interpretación determinista tiene vocabulario acotado.

Los cambios de capacidad se prueban con snapshots declarados y nuevas propuestas,
no como recuperación operacional durante un vuelo real. La exactitud sobre este
conjunto pequeño no prueba seguridad general. La procedencia externa y la
autorización efectiva necesitan mecanismos independientes. La integración visual
se prueba en el visor local; no se valida aquí el runtime completo de SafeFlight.

## 20. Próximo incremento

La siguiente evaluación debe preregistrar más casos, equilibrar positivos/negativos
y obtener revisión externa de expectativas. Después, conectar un proveedor LLM
verificado con presupuesto explícito al mismo contrato de los especialistas y
compararlo con B/D sin cambiar validadores ni etiquetas tras observar resultados.
No empezar por otro vuelo: ya hay evidencia nativa y la tarea diferencial es
medir qué decisiones nuevas aporta el modelo frente a las reglas, manteniendo
los gates independientes. Para integrar las ramas, revisar los solapamientos y
el orden/rollback documentados en docs/HIERARCHICAL_AGENTS.md; no aplicar sobre
la unificada ni actualizar la distribución sin autorización.
