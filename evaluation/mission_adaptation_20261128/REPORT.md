# Adaptación agéntica a eventos de ejecución — 28 de noviembre de 2026

## Resultado implementado

Se implementa un ciclo offline que recibe eventos vinculados a la ejecución, identifica objetivos pendientes, solicita propuestas a los agentes existentes, revalida los planes residuales y registra otra versión de misión. No se ejecutan comandos ni se conceden aprobaciones operativas.

La demo positiva comienza después de una tarea aérea finalizada según el contrato simulado. El segundo dron queda indisponible antes de su tarea; el primero, observado en tierra, desarmado y en el inicio declarado, recibe solo los dos objetivos aún pendientes. Las tres visitas del rover se conservan. No se vuelve a ejecutar la tarea ya completada ni se inventa una posición en vuelo.

En el bloque de 30 s, los nueve fixtures cumplen el contrato esperado con cada una de las tres estrategias: 27 decisiones de caso, no 27 misiones independientes. La heurística y la híbrida empatan sin inferencia; LLM con reparación aporta propuestas válidas, sin ventaja de resultado en esta muestra. Los rechazos y esperas correctos son parte del resultado.

Se conservan además los controles iniciales, tres timeouts auténticos de proveedor, el seguimiento separado y los controles finales. No se cambian etiquetas para convertir esos resultados en éxitos. Hay 13 respuestas Qwen auténticas entre el seguimiento y el bloque con proveedor disponible, más tres intentos fallidos: 16 intentos reales combinados de un máximo 24. Los controles sintéticos no se cuentan como respuestas Qwen.

## Código y contrato de adaptación

Base: `integration/llm-agents-strategy-eval`, `0ba44ba5e0e9025bd65f3f0c6e12451925801055`. La rama nueva es `feature/mission-event-adaptation`. El protocolo y los nueve casos se fijan en `4cf34dd1d` antes de ejecutarlos. No se cargan ni se usan muestras lingüísticas reservadas de otras evaluaciones.

`multiagent/supervisor/mission_adaptation.py` compone `Supervisor`, `DroneAgent`, `RoverAgent`, el chequeo de dependencias, el contrato de finalización y la supersesión existente. Los especialistas reciben tareas con la disponibilidad, batería y objetivos restantes, y usan sus validadores de siempre. No se introduce otro ejecutor, otro agente paralelo ni otro mecanismo de autorización.

El evento contiene misión, ejecución, manifiesto, secuencia, origen y observaciones por vehículo con tarea, plan y tiempo. Las identidades y hashes deben coincidir con la versión activa. Se rechazan observaciones de más de 30 s, futuras, secuencias antiguas, duplicados contradictorios y claves JSON repetidas. Un duplicado idéntico devuelve el resultado persistido. Los datos ausentes permanecen desconocidos.

Los eventos detectables son indisponibilidad explícita, enlace desconectado explícito, batería en/bajo la reserva declarada, fallo de tarea, error de waypoint si se conoce una tolerancia y bloqueo de dependencias. La falta de una línea de telemetría no se convierte en pérdida de comunicación. Un error de waypoint no crea coordenadas nuevas. La ruta alternativa es una propuesta aparte, no un hecho telemétrico.

SYNTHETIC y REPLAY se conservan separados. Replay requiere un reloj explícito y conserva el origen; el test de replay usa origen sintético. Un registro REAL con origen incoherente se rechaza, y una etiqueta REAL coherente sigue exigiendo un observador acreditado: aquí devuelve intervención. No hay demostración de eventos actuales provenientes de un vehículo real ni de un nuevo replay SITL auténtico.

El estado COMPLETED aislado no acredita finalización. Para el Copter simulado se invoca el contrato existente con pasos de navegación, terminal LAND y estado final desarmado. La evidencia real exige el lector de confianza y LAND/RTL, aterrizaje y DISARM; no se la sustituye por el fixture. El incremento no certifica finalización real del rover.

## Decisiones y estados

| Situación | Decisión |
|---|---|
| Observación normal | CONTINUE_MONITORING |
| Rover con predecesor aún en ejecución | WAIT_FOR_DEPENDENCY |
| Receptor sin observación válida de batería o capacidad | STOP_PREPARATION |
| Batería no permite los objetivos residuales | REJECT_INFEASIBLE |
| Candidata de ruta viola restricciones | REJECT_ALTERNATIVE |
| Comunicación perdida, vuelo activo inseguro o cierre no verificado | INTERVENTION_REQUIRED |
| Nueva misión revalidada y anterior supersedida | NEW_VERSION_PENDING_REVIEW |

La última decisión no significa autorización ni misión COMPLETED. Si el evento indica una tarea activa con un problema de seguridad, se requiere intervención antes de tratarlo como una mera espera del rover.

Se comprueba cobertura residual exacta y se preservan las dependencias pendientes mediante su correspondencia de objetivos. Si no pueden preservarse con el contrato actual, no se acepta la nueva versión. Se registran versión, misión anterior y nueva, hashes, evento de origen y tareas finalizadas con su evidencia. La versión nueva tiene archivos, manifiesto y conversación propios y no hereda aprobaciones.

## Persistencia y recuperación

SQLite con sincronización FULL conserva estado, eventos, fases e historial encadenado; un bloqueo de un escritor evita procesos simultáneos. Antes de publicar la candidata se persiste CANDIDATE_READY. Después se aplica `multi_vehicle.supersede` en el runs root exclusivo de esa sesión offline. Una interrupción antes de esa fase requiere intervención. Después de esa fase otro proceso verifica la candidata, completa la supersesión y actualiza la versión exactamente una vez; no vuelve a llamar al modelo.

La demo usa una interrupción controlada tras el checkpoint; los tests también terminan abruptamente un worker propio con `os._exit`, sin cerrar SQLite, y recuperan en otro proceso. Los controles comprueban recuperación en otro intérprete, repetición idempotente, colisión de evento, candidata alterada, diario alterado, observaciones obsoletas y escenario cambiado. También comprueban la secuencia de espera del rover seguida de finalización simulada válida: cambia el estado de dependencia sin ejecutar al rover.

Se crean únicamente concesiones TEST_FIXTURE para demostrar el rechazo. Antes del cambio son aceptables en SIMULATED_ADAPTER; después, el ledger existente las rechaza por MANIFEST_SUPERSEDED para todos los vehículos, incluido el rover cuyo archivo no cambia. REAL_SITL las rechaza incluso antes de la supersesión. La candidata queda sin aprobación. No se toca ningún ledger o autorización operativa.

Los tests prueban reinicio de proceso, no supervivencia certificada ante pérdida de alimentación ni un propietario malicioso que borre y reescriba los archivos. Las sesiones nuevas vinculan además el escenario a su versión y al checkpoint; esa comprobación se añadió después del bloque de inferencia y se valida en los controles finales. Los archivos anteriores conservan el código y hashes de su cohorte.

## Evaluación por cohortes, sin ocultar discrepancias

Mismos nueve fixtures dentro de cada bloque, mismo orden aleatorio con semilla 20261128 y expectativas previas. Los límites de misión y validadores no cambian al seleccionar estrategia. Los eventos comparten reloj sintético fijo para evitar que la cola de ejecución convierta un caso declarado en otro por antigüedad. No es una prueba de recepción a tiempo real.

| Cohorte | Heurística: coincidencias | LLM: coincidencias | Híbrida: coincidencias | Interpretación |
|---|---:|---:|---:|---|
| Controles iniciales | 9/9 | 8/9 | 9/9 | Fixture de reasignación devolvía asignación vacía |
| Proveedor, límite 8 s | 9/9 | 6/9 | 9/9 | Tres timeouts reales, parada segura |
| Proveedor, límite 30 s | 9/9 | 9/9 | 9/9 | Diez respuestas reales y un control truncado |
| Controles finales del código actual | 9/9 | 9/9 | 9/9 | Solo fixtures explícitos, ninguna inferencia real |

La discrepancia del control inicial no era un error de batería del validador: el fixture daba `{assignment: {}}` en una fase que exige cobertura completa. El sistema detenía la preparación correctamente, pero no llegaba al rechazo energético esperado. Se conserva el resultado 8/9 y se corrige el fixture, no las etiquetas ni las propuestas reales. El test nuevo exige que una propuesta completa con batería insuficiente llegue a REJECT_INFEASIBLE.

En el bloque de 8 s el proveedor no devolvió respuestas; no se atribuyen esos tres casos a incapacidad de razonamiento. Una consulta de estado de solo lectura mostró el modelo descargado de memoria. El seguimiento separado, con 30 s, obtuvo tres respuestas y una nueva versión válida en 12,465 s. Esto es compatible con un problema de disponibilidad/carga, pero no mide de forma aislada su causa. No se reinició ni reconfiguró el servidor. Después se fijó el bloque adicional completo con margen de 30 s y se contabilizaron los seis intentos anteriores dentro del máximo combinado.

Las 27 coincidencias del bloque disponible no constituyen una tasa poblacional. Por estratos: dos escenarios comunes de adaptación/versionado se resuelven en cada estrategia; la batería imposible y la ruta inválida se rechazan; la dependencia espera; la comunicación pide intervención; la batería ausente detiene preparación; la observación normal continúa. El control de proveedor inválido aplica al consumidor LLM, mientras las estrategias que no lo consultan pueden generar su candidata. No se cuenta esa ausencia de consulta como una respuesta correcta del modelo.

No hay muestras nuevas independientes al repetir los mismos nueve fixtures entre cohortes. La referencia es manual y no tiene revisión externa. Por el tamaño de los estratos y su selección fija se presentan numeradores y denominadores, sin afirmaciones inferenciales, significación o generalización estadística.

## Coste, validez y número de decisiones

Latencia del driver por caso, en segundos, exclusivamente en el bloque de 30 s. La recuperación incluye el proceso nuevo; los tiempos de planificación previa al checkpoint y recuperación interna quedan separados en JSON/CSV.

| Caso | Heurística | LLM con reparación | Híbrida |
|---|---:|---:|---:|
| battery_prevents_reassignment | 0.128 | 7.033 | 0.150 |
| communication_lost | 0.046 | 0.059 | 0.042 |
| drone_unavailable_before_next_task | 0.169 | 4.228 | 0.250 |
| invalid_ground_alternative | 0.069 | 0.069 | 0.050 |
| invalid_provider_response | 0.170 | 0.098 | 0.167 |
| missing_battery_observation | 0.087 | 0.053 | 0.063 |
| normal_observation | 0.048 | 0.062 | 0.051 |
| rover_waits_for_unfinished_drone | 0.047 | 0.051 | 0.048 |
| supervisor_recovery | 1.966 | 5.601 | 1.705 |

En el bloque de 30 s cada estrategia registra 41 decisiones del diario de adaptación y cuatro intentos de planificación residual. Las decisiones internas, mensajes y spans del supervisor y especialistas se conservan por separado; 41 no pretende contar todos los pasos internos de LangGraph. Heurística/híbrida producen tres versiones nuevas; LLM produce dos, porque el control de respuesta inválida debe detenerla.

El LLM utiliza tres respuestas al adaptar, tres al adaptar y recuperar y cuatro al evaluar/rechazar la batería insuficiente: diez respuestas reales. La consulta adicional no mejora el resultado en estos eventos estructurados. La híbrida no necesita invocarlo: su selector no escala rechazos de seguridad ni inviabilidad, y estos casos no contienen una insuficiencia semántica que justifique consulta. No se afirma que esa estrategia resuelva cualquier evento o lenguaje futuro.

La validez se mide para propuestas/planes, no para castigar rechazos seguros: las candidatas aceptadas pasan validación y cobertura; las inviables no se publican como preparadas. `validity=null` indica que no se generó una candidata completa, no un plan válido ni inválido. El intento de ruta alterna N3→N1→N2 incumple la pata diagonal de 7,071 m frente a 6 m y queda rechazado sin cambiar ese límite.

Entre seguimiento y bloque de 30 s se reciben 13 respuestas reales, con 6611 tokens de entrada y 635 de salida. CPU de la envoltura cliente: 0,0462 s; no mide el cómputo completo del planificador, GPU, memoria, energía ni coste económico. Los tres errores de proveedor no tienen tokens inventados. Los fixtures con tokens cero son controles, no mediciones del modelo. Todos los intentos se guardan con procedencia, tiempo, prompt y respuesta cuando existen.

![Decisiones por contrato](analysis/decisions.png)

![Latencias por caso](analysis/latency.png)

Los dos gráficos incluyen PDF vectoriales; las tablas y figuras se regeneran sin inferencia. No se mezcla la mediana de cohortes con distintos presupuestos ni se compara el coste de un rechazo con un plan completo como si hiciesen el mismo trabajo. Los controles finales coinciden con tests en el host y no se usan como comparación de rendimiento.

## Registro de prompts fallidos

`PlanningInference` guarda ahora una copia profunda del prompt de cada intento. Añadir una petición de corrección para el intento siguiente ya no modifica el prompt ni su hash anteriores. Los tests cubren JSON malformado y timeouts, con cero y un reintento. El registro permanece válido aunque se añada el mensaje de corrección final que no llega a enviarse.

El análisis comprueba los hashes de prompt de los 39 intentos capturados en estas cohortes y las respuestas cuando existen. No se modifica ninguna respuesta, prompt, hash o informe de los benchmarks anteriores.

## Tests, evidencias e integración pendiente

Integración: 425 tests correctos, 4 omitidos. Focalizados: 56 correctos. Tras quitar el solapamiento: 427 identificadores distintos correctos y 4 omitidos; 33 tests nuevos de adaptación. Los omitidos requieren tres pruebas remotas optativas y una sesión completa Hermes.

`sources/experiment.tar.gz` conserva todas las cohortes, incluidos SQLite, entradas, respuestas completas, trazas, mensajes por agente, planes y pruebas de revocación. `analysis/call-audit.csv` vincula cada intento a su archivo. `reference.json` contiene las expectativas originales. `preservation.json` comprueba las evidencias anteriores y los módulos operativos protegidos; la política pasiva sigue False y el tag baseline permanece en `76ef12f99fbc46d19fb826e08739af8a4189c1b5`.

Falta, antes de una integración operativa: un observador vivo acreditado, posiciones y condiciones de handoff verificadas, soporte de finalización real para cada tipo de vehículo, alimentación de eventos al ciclo, revisión de cada candidata y nuevas autorizaciones con el contrato existente. Este incremento no activa la entrada operativa ni conecta la candidata al SITL. Las rutas desde una posición intermedia, obstáculos nuevos, cancelación en vuelo y cambios arbitrarios de DAG requieren contratos adicionales; aquí se detiene la preparación si no pueden preservarse.

Las instrucciones de API, reproducción, incorporación y rollback están en `docs/MISSION_EVENT_ADAPTATION.md`. Los commits son locales, técnicos y con la identidad Git habitual. No hay push, merges, nuevos vuelos SITL, MAVLink ni operaciones físicas; no se modifica SafeFlight ni otros worktrees.
