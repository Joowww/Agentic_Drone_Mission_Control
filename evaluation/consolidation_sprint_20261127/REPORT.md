# Consolidación funcional y validación reproducible

Sprint iniciado el 27/11/2026 y cerrado el 28/11/2026. Trabajo local, sin push ni
merge. Los resultados siguientes no acreditan SafeFlight, hardware, un nuevo
vuelo SITL, inferencia LLM ni runtime real de OpenSandbox.

## 1. Ramas y fuentes

Trabajo: `staging/tfg-experimental-integration`. Base inmediata:
`d4e3bdae562ac2c09ae706facb9fa7e8266a24e9`. Último commit de código/test:
`169dfd26ef1533051eda4773d9d6e485e168aa0f`. El commit de entrega de este paquete
se obtiene con `git log -1 --format=%H -- evaluation/consolidation_sprint_20261127/REPORT.md`.

La rama independiente `publication/tfg-experimental-core` está en
`7bf86c5f68b037828ed11cc6f327a9851cf42f68`. Es una distribución de fuentes de
alcance explícito, con raíz nueva; no reescribe la historia original. Su manifiesto
identifica el commit fuente, las exclusiones y los hashes de correspondencia.

Se conservan `integration/tfg-2026-11-25` en
`cc6cd73a01e8dfb92386e4e69876cc2fa377a058` y
`feature/tfg-functional-integration` en
`1c3e619ac9640fbfd4c697e7124f96b93222c170`.
No se modificaron worktrees ajenos, SafeFlight, simuladores ni hardware.

## 2. Commits locales

Los nueve commits de desarrollo, en orden, son:

| Commit | Resultado |
|---|---|
| ad8cea8e4 | Observación y demo ligadas a misiones conservadas por hash; sin store local implícito |
| ec190623b | Harness de lanzamiento coherente con firmas actuales; captura privada ausente declarada |
| 2fdabf444 | Allowlist de importación de la imagen sincronizada |
| 28bd3f602 | Contrato v2, lector, verificación de bundles y adaptador de replay |
| 6508a9c66 | CLI integrada, API de vista y trayectorias verificadas |
| 214ba64af | 86 extractos idénticos, estudio de replay y regresiones de coordinación |
| f13317fe1 | Clasificación de referencias, archivo opcional y distribución separada |
| 18e58ca36 | Guardas de frescura/armado/plan; vehículos visibles en replay; diagnóstico de cierre |
| 169dfd26e | Fixture del catálogo correcto también sin objeto histórico privado |

La rama pública tiene tres commits propios: `3b9b7c75a`, `88b7565a6` y
`7bf86c5f6`. Todos mantienen la identidad Git habitual del propietario, sin
coautorías ni firmas automáticas. `source-commits.json` conserva hashes completos.

## 3. Discrepancia de regresiones y causas

Los 3624 correctos y 796 omitidos suman 4420, el alcance selectivo documentado en
`deploy/clean_install/clean_install_check.sh` y `docs/test-environment.md`:

```text
tests/test_supervisor_*.py tests/test_webapp_viewer.py tests/test_multiagent_*.py
tests/test_qgroundcontrol_*.py tests/test_rover_*.py
```

Se han recolectado esos mismos 4420 casos en un clon independiente de la base.
Ninguno de los 65 casos originales con fallo/error pertenece a esa selección.
La cifra no era una regresión global verde. El log histórico no registra por sí
solo comando, HEAD ni freeze; el HEAD c8e409ed1 procede de la documentación. Entre
ese commit y cc6cd73a0 solo cambió documentación. Se distingue esta reconstrucción
del alcance de una acreditación histórica del entorno, que no es posible.

Hoy se verifican Python 3.12.3, pytest 9.1.1, Pydantic 2.13.5, MCP 2.3.0,
LangGraph 1.2.12 y PyYAML 6.0.3. Coinciden entre el entorno de trabajo y la
instalación nueva, pero no prueban qué estaba instalado en aquella ejecución.
La selección actual de staging recoge 4453 casos; tampoco se presenta como una
nueva ejecución de los 4420 antiguos.

| Causa de los 23 fallos + 42 errores de base | Impacto | Resolución |
|---|---:|---|
| Fixture/demo dependían de misiones en un store ignorado por Git | 42 errores + 8 fallos | Lectura de archivo conservado, verificación de SHA e identidad; controles de alteración y de no acceso al store |
| Export REAL_3 de diario pasivo privado ausente | 4 fallos | Omisión explícita solo ante ausencia; expectativas de datos medidos sin cambiar |
| Harness AST de Popen desfasado respecto de argumentos, contexto y save_state | 8 fallos | Dobles con la firma real, conservando negativos; sin cambiar scripts de lanzamiento |
| Allowlist de imagen desfasada respecto del cierre de imports | 1 fallo | Regeneración exacta de la lista; test de equivalencia, sin Docker |
| Tests exigen política pasiva apagada mientras la fuente la activa | 2 fallos | Pendiente de decisión del propietario; no cambiar política ni expectativa para conseguir verde |

En la nueva batería completa, los 65 casos originales quedan en **59 correctos,
4 omitidos y 2 fallos**. Los 42 errores de preparación desaparecen.
`test-reconciliation.json` contiene IDs, recuentos y hashes de los JUnit privados.
El fallo adicional del MCP del sprint anterior estaba ya corregido y pasa ahora.

## 4. Correcciones funcionales

Además de los fixes anteriores, el lector v2 exige identidades y planes fijados,
orden por vehículo, frescura del sobre y de la observación UTC cuando existe,
coherencia del armado entre eventos y muestras, y un plan identificado antes de
confirmar un final. Conserva una desconexión explícita. No fabrica canales ausentes.
La fixture del catálogo ya ausente retira únicamente constantes materializadas;
no activa accidentalmente el lector lazy. Es una corrección de preparación del
test, con la misma expectativa de indisponibilidad y sin modificar producción.

## 5. Tests y límites de cada ejecución

| Ejecución | Correctos | Fallos | Errores | Omitidos | Tiempo |
|---|---:|---:|---:|---:|---:|
| Base cc6cd73a0, archivos con los 65 problemas originales | 285 | 23 | 42 | 1 | 115,69 s |
| Global previa al sprint, estado anterior no definitivo | 5961 | 24 | 42 | 805 | 1038,95 s |
| Global nueva, commit f13317fe1 | 6070 | 3 | 0 | 809 | 1151,40 s |
| Núcleo final, delta de observación/visor de 18e58ca36 | 80 | 0 | 0 | 0 | 23,21 s |
| Catálogo después de 169dfd26e | 3 | 0 | 0 | 0 | ver log privado |
| Clon público inicial, antes del fix de fixture | 78 | 1 | 0 | 1 | 35,74 s |
| Clon público final, raíz sin archivo privado | 79 | 0 | 0 | 1 | 28,84 s |

Los conjuntos se solapan: no sumar sus correctos. La batería global se ejecutó
con nice 19, 16 CPU, carga inicial 4,65 y unos 14,6 GiB disponibles; los tests
focalizados usaron baja prioridad. No se arrancó infraestructura de simulación.
La ejecución global precede al delta final; no se afirma una global verde del
HEAD de entrega. Una ejecución temporal previa interrumpida por reinicio no tiene
log final recuperable y no se contabiliza como éxito.

Dos de los tres fallos globales son las contradicciones de política anteriores:
`test_policies_stay_closed_in_the_shipped_sources` y
`test_prepare_is_independent_one_shot_and_preserves_history`. La fuente tiene
`PASSIVE_SCOPE_POLICY_ENABLED=True`; ambos esperan False. Los flags de ensayo
SITL y operación rover permanecen cerrados; no se han cambiado para esta entrega.

El tercer fallo fue `test_failed_start_protected_success_is_classified_without_rewriting_history`:
KeyError al faltar start_outcome. No se conserva en aquel JUnit el objeto devuelto
ni la fixture temporal original, por lo que no se inventa su causa. Las fuentes de
producción relevantes coinciden con la base. En staging y base, el archivo aislado
da 17 correctos/1 omitido; el caso tras recolectar toda la suite da 1 correcto;
con módulos precedentes, 116 correctos/50 omitidos. No demuestra ausencia de
interferencia de orden, reloj u otra condición transitoria. El diagnóstico se ha
mejorado para conservar el objeto si reaparece; el fallo sigue **intermitente no
resuelto**, no cerrado por esos reruns.

Un rerun diagnóstico configurado con temporales bajo el directorio personal fue
rechazado correctamente por exigir /tmp; se repitió con una ruta propia /tmp.
No se relajó esa restricción y aquel intento no se cuenta como defecto del producto.

## 6. Supervisor y finalización

Se mantiene la separación entre estructura .plan, restricciones, contrato de
misión, autorización, ejecución y confirmación segura. Un STATE o el último
waypoint no confirman COMPLETED. El final actual v2 necesita inicio, autorización
reflejada vigente, plan_id/hash, cierre de recursos, LAND/RTL → LANDED → DISARM
para Copter o STOP → DISARM para rover. Un armado posterior, error, cancelación,
timeout o pérdida de enlace impide completar esa ejecución.

Sigue siendo un espejo experimental. Un emisor puede mentir si no está
acreditado: checksums y secuencias no sustituyen autenticación ni autorización.
Todos los recibos mantienen authority_granted=false y commands_sent=0.

## 7. Adaptador de lectura para SafeFlight

Contrato `tfg.fleet.exchange/2`, schema y documentación en
`docs/contracts/fleet-exchange-v2.*`. `fleet_replay.py` convierte paquetes
verificados o exports métricas/CSV en NDJSON, sesión, snapshot y auditoría.
Reconstruye el estado a partir de los mismos mensajes. Conserva IDs nativos
cuando existen y etiqueta los IDs derivados por hash. SYSID y enlace están
fijados; si se declaran porque faltan en el export, se indica.

Los tests incluyen duplicados, colisiones, versión, identidad, secuencia,
frescura, hash, pérdida de vehículo, autorización y final. El límite de mensaje
es 16 KiB, sin claves repetidas ni NaN/Infinity. Un replay siempre está desconectado
actualmente; la conexión histórica se muestra por separado. No revalida una
aprobación antigua ni anuncia una misión nueva completada.

No se ha implementado ni probado un enlace de red entre aplicaciones. No se ha
modificado SafeFlight ni añadido control MAVLink. Esta es la primera fase de
intercambio funcional de evidencias, no una acreditación E2E de SafeFlight.

## 8. Visor y comprobación visual real

API GET con índices y SHA verificados, planes, trayectorias previstas/observadas,
vehículos, estados individuales, decisiones, eventos, validaciones, errores y
huecos. Muestras reducidas solo para presentación, conservando el recuento y
último punto; no se interpolan modo, velocidad o waypoint. Sin servicios de mapa
ni envío remoto; los POST siguen rechazados.

Chrome Windows headless, perfil temporal exclusivo, HTTP local y capturas PNG
reales verificaron tres filas de vehículos y seis polilíneas en demo/replay, y una
fila en el export Copter. `browser-corrected/results.json` y PNG/DOM son la prueba
final del visor en 18e58ca36. La revisión detectó una tabla vacía en replay que se
corrigió; `browser/` conserva la captura previa como evidencia del defecto. Las
capturas no son un ensayo de SafeFlight Desktop, Android ni del SIYI físico.

## 9. Resultados científicos

Se mantiene la referencia de **56 casos únicos, 166 ensayos**, sin nuevas etiquetas
ni revisión externa inventada. El paquete nominal contiene la tabla caso por caso,
resultados, causas y figuras reproducidas con intervalos Wilson descriptivos al 95 %.

| Categoría | Casos binarios | VP/VN/FP/FN | Precisión/recall/exactitud | IC exactitud | IC precisión y recall |
|---|---:|---|---|---|---|
| Evidencia de ejecución | 11 | 1/10/0/0 | 1/1/1 | [0,741;1] | [0,207;1] |
| Contrato de misión | 5 | 2/3/0/0 | 1/1/1 | [0,566;1] | [0,342;1] |
| Restricciones de plan | 17 | 7/10/0/0 | 1/1/1 | [0,816;1] | [0,646;1] |
| Transporte de lectura | 18 | 1/17/0/0 | 1/1/1 | [0,824;1] | [0,207;1] |

Un duplicado idempotente y cuatro casos de herramientas no tienen clase binaria;
no se usan para inflar precisión o exactitud. Sus estados/causas sí se contrastan.
Las clases positivas difieren por categoría: no existe una exactitud conjunta
comparable. La muestra es intencional y las etiquetas no son revisión académica
independiente; estos intervalos no justifican inferencia poblacional ni seguridad
operacional. Las repeticiones no aumentan el tamaño muestral independiente.

Nuevo estudio: tres cargas diferentes, tres repeticiones cada una, nueve medidas
por fase y cinco flujos de cobertura. Medianas conversión/reconstrucción:
modelo de tres vehículos 56,0/8,5 ms; export Copter 45,0/18,7 ms; export rover
69,4/29,4 ms. Rango completo y n en CSV. No comparar velocidades relativas entre
cargas con tamaños/relojes diferentes, ni atribuir este coste al aislamiento.
Orden fijo y cachés calientes; solo estadística descriptiva, sin IC inferencial
de latencia con n=3. Figuras PNG/SVG en `replay-study/`.

Dos controles sobre copias explícitamente sintéticas rechazan bytes de plan
alterados y falta de DISARM por checksum y END_SEQUENCE_UNCONFIRMED,
respectivamente. No se suman a los 56 casos congelados.

La telemetría Copter P1–P4 aporta 240 posiciones y resumen final armado=true;
no aporta .plan, transiciones terminales ni modo/velocidad/waypoint por muestra.
El rover histórico aporta otra base de reloj y un resumen final desarmado; eso
no prueba por sí solo una transición DISARM. Los huecos del export no prueban que
un evento nunca ocurriera. No se mezclan esas grabaciones con la ejecución Copter
automática LAND/DISARM ni se reconstruyen etapas que no se registraron.

## 10. Integridad

Verificados sin diferencias: 1204, 440, 576 y 1504 archivos de los cuatro sellos
previos, cinco anclas históricas (rover, inicio de ruta, incidente Copter y vuelo
automático), y 86 extractos de publicación por SHA. `historical-integrity.json`
registra los resultados. Los índices propios de cada bundle nuevo se verifican
antes de leerlo. Este paquete tiene su propio SHA256SUMS; no sustituye los sellos
antiguos. Los logs completos quedan privados por hash; no se publican rutas ni
metadatos de herramientas de desarrollo contenidos en sus tracebacks.

## 11. Neutralidad y distribución

La revisión congelada contiene 3806 coincidencias: 3783 pendientes y 23 ya
permitidas. Clasificación final: A=30 tecnologías/estudios legítimos; B=3 referencias
reales a dependencias; C=3728 referencias en evidencia histórica preservada;
D=45 referencias de presentación resueltas; E=0 en metadatos de ancestros.
Entre las 3783 pendientes: 10 legítimas adicionales, 45 resueltas y 3728 archivadas.
No se ha hecho sustitución global ni cambiado los nombres de tecnologías del TFG.

Staging conserva archivo histórico y, por ello, **no es íntegramente publicable**.
La rama independiente retiene 1352 archivos idénticos y un README de presentación
derivada; excluye 12022 archivos por unidades históricas completas u otros límites
de distribución. No se anuncian las características que dependen de esos archivos
como demostradas en un checkout sin archivo privado. Se mantienen los originales,
sus hashes y un manifiesto privado-público; no se reescriben los commits originales.

En la rama pública final: cero bloqueos de texto, nombres de rama o metadatos de
commits; 33 menciones exactas legítimas. El gate de texto mantiene por diseño el
estado TEXT_REVIEW_PASSED_BINARY_REVIEW_PENDING. Una comprobación separada de los
1355 archivos versionados de la distribución encuentra **cero binarios** y cero
diferencias del manifiesto. No equivale a auditoría de secretos/licencias ni a una
versión operacional. No hay push, merge ni publicación remota.

## 12. Demo desde checkout limpio

Se clonó la rama pública con --no-local --no-tags --single-branch, sin alternates,
con tres commits y sin el blob histórico privado. Se creó un venv nuevo y se
instalaron requirements-dev.txt con constraints-verified.txt; pip check correcto.
Los tres modos de CLI finalizaron con código 0; informes y artefactos originales
están copiados sin cambios en `cold-checkout/` y las mediciones de proceso en
`cold-checkout-validation.json`. La primera prueba del clon falló por la fixture
opcional: se conserva ese resultado, seguido de la corrección y del clon final.

Desde esa rama, tras instalar las dependencias:

```bash
.venv/bin/python -m multiagent.supervisor.pipeline_demo --out /tmp/tfg-demo-nueva
```

Produce tres planes, cinco llamadas MCP, LangGraph, validaciones, autorizaciones
TEST_FIXTURE, coordinación con dependencias, trazas, métricas y replay v2. El
resultado nominal es COMPLETED_SIMULATED_ADAPTERS. No es inferencia Hermes ni SITL.

Para reproducir grabaciones conservadas sin otra ejecución:

```bash
.venv/bin/python -m multiagent.supervisor.pipeline_demo \
  --replay-bundle multiagent/fixtures/fleet/three_vehicle_pipeline \
  --out /tmp/tfg-replay-nuevo
.venv/bin/python -m multiagent.supervisor.pipeline_demo \
  --telemetry-export multiagent/fixtures/fleet/recorded_copter_export \
  --sysid 1 --link-id recorded-sysid-1 --vehicle-class ArduCopter \
  --out /tmp/tfg-copter-nuevo
TFG_PIPELINE_ROOT=/tmp .venv/bin/python -m webapp.server --port 8765
```

Abrir experiments.html en ese puerto. Usar siempre directorios de salida nuevos.
Para la evaluación adicional: `--evaluate` en la demo, figuras opcionales con las
dependencias científicas. El estudio separado se reproduce con
`python -m experiments.fleet_evaluation.replay_study --bundle multiagent/fixtures/fleet/three_vehicle_pipeline --out RUTA_NUEVA --repetitions 3` (Matplotlib necesario, o `--without-plots`).

## 13. Bloqueos pendientes e integración

Persisten las dos contradicciones de política y el fallo intermitente del cierre.
Falta revisión externa del dataset, infraestructura aislada acreditada para
OpenSandbox, autenticación/transporte del emisor y validación entre aplicaciones.
No hay nuevo vuelo SITL multivehículo ni prueba física. El paquete no cambia
estados históricos ni presenta análisis posterior como validación previa al vuelo.

`docs/CONSOLIDATION_INTEGRATION_2026-11-28.md` concreta orden, dependencias,
archivos, conflictos, tests por incremento, integridad y rollback. La rama
unificada sigue siendo antecesora sin cambios. No se han ensayado resoluciones
sobre trabajos paralelos todavía no entregados.

## 14. Entrega necesaria del productor de simulación

Se necesitan una ejecución identificada por vehículo; SYSID/enlace acreditados;
planes exactos y hashes; solicitud/autorización independiente con vigencia y
revocación; reloj UTC/monotónico y procedencia; muestras y eventos observados de
inicio, progreso, cancelación/error/pérdida de enlace; LAND/RTL, aterrizaje y DISARM
para Copter, STOP/DISARM para rover; cierre demostrado de sus recursos; resultados,
logs originales e índices de integridad. Hay que distinguir observación de ACK o
comando enviado. Si falta alguna prueba terminal, conservar INCOMPLETE/FAILED y
sus causas; no promover el último waypoint a COMPLETED. La interfaz preparada
consume ese contrato sin operar sobre el simulador ni los gates de SafeFlight.
