# Hallazgos temporales adicionales durante R1

No se modifican estas fuentes ni sus tests. `unchanged-sources.json` demuestra su
igualdad entre árbol activo y candidato. Los fallos se conservan en
`../tests/protected-remaining-verified.{log,xml}`. No deben confundirse con errores
de fixtures o de directorio de trabajo.

## Watchdog: doble publicación de cero

Test: `test_worker_alive_with_a_silent_host_trips_its_watchdog`.
Esperaba velocidades `[0.2, 0.0]`; obtuvo `[0.2, 0.0, 0.0]`.
La traza original `watchdog-failed-worker.jsonl` registra:

- 0,002 s: velocidad 0,2;
- 3,019 s: cero, llamada a HOLD y respuesta aplicada;
- 3,027 s: segundo cero;
- 3,120 s: cierre del worker.

Es un proceso de prueba con backend simulado; no hubo vehículo ni publicación ROS
real. El fallo no demuestra ausencia de parada, pero incumple la comprobación de
entrega única. `WorkerCore.monitor_tick/emergency_zero` y `safe_stop` comparten
`publish_lock`, pero la decisión de iniciar la parada y la finalización de
`stop_record` no constituyen una única transición bajo ese lock. El orden observado
es compatible con una carrera entre monitor y parada principal. No se capturaron
los stacks de ambos hilos durante el fallo; la atribución exacta de cada cero es
una inferencia del código, no una observación de hilo.

Resolución propuesta, pendiente de una revisión propia: reproducir el orden con
eventos deterministas, serializar la decisión conjunta de publicar cero y conservar
HOLD e incertidumbre; mantener la aserción exacta de entrega única. No se implementa
un cambio apresurado en el worker operativo como parte del parche START/STOP.

## Servicio nativo: cancelación no observada

Test: `test_native_service_timeout_cancels_once_without_retry[5]`.
El timeout se produjo, pero `future.cancel` tuvo cero llamadas frente a una esperada.
El test usa un future y cliente simulados con plazo real de 20 ms.
No hubo servicio ROS real ni comandos. El código de `_exchange` intenta cancelar en
`finally`, mientras `synchronous_deadline` puede emitir `TimeoutError` por SIGALRM.
La interacción entre entrega del temporizador y limpieza es una hipótesis que debe
instrumentarse: el log original no permite identificar la instrucción interrumpida
ni afirmar que el future ya hubiera sido asignado en ese instante.

Resolución propuesta: registrar el frame del SIGALRM y el orden de asignación y
limpieza sin alterar el presupuesto; preparar una reproducción determinista de la
ventana observada; revisar la cancelación sin reintento y mantener las aserciones
de una llamada y una cancelación. La causa exacta no queda cerrada en R1.

## Contraste y decisión

Los dos casos, con las veinte parametrizaciones del segundo, pasan sobre los
fuentes activos originales: `original-timing-followup`, 21/21. Eso acredita una
repetición positiva sobre los mismos bytes, no elimina los fallos ni demuestra
que el candidato sea su causa. Los resultados de la repetición del grupo completo
se conservan separadamente en `protected-remaining-final`.

El fallo previo de `test_rover_pipe_budget.py` continúa documentado en el hito
anterior, con test y presupuesto intactos. R1 vuelve a ejecutarlo positivamente,
sin atribuirle una corrección. Los tres hallazgos deben mantenerse visibles en la
revisión de seguridad y en el dictamen para R2; no se declara una suite general
libre de intermitencias.
