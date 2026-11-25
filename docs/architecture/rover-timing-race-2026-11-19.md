# Diagnóstico de la intermitencia del presupuesto temporal

## Evidencia preservada

La suite general previa registró el fallo de
`test_rover_pipe_budget.py::test_old_budget_lets_the_real_alarm_break_the_session`:
esperaba `response_received=False` y observó `True`. El log original está en
`evaluation/integration_2026_11_19/baseline.log` y no se ha modificado.

En esta revisión se repitió el mismo test cinco veces, en procesos pytest separados,
con sus aserciones originales. Las cinco pasaron. Una captura adicional, posterior
a la excepción de `PipeRos2Session.exchange`, guardó el diagnóstico, el presupuesto,
los timings y el estado de la sesión. No alteró plazos ni respuestas.

| Ejecución | `response_received` | Sesión | Resultado |
| --- | --- | --- | --- |
| Suite general anterior | `True` | No conservado en el assert fallido | Fallo original preservado |
| Cinco repeticiones actuales | `False` | `broken=TimeoutError` | 5/5 superadas |

La suite completa de `test_rover_pipe_budget.py`, junto con regresiones QGC y MCP,
también pasó en esta revisión. No se declara resuelta la intermitencia.

## Mecanismo identificado en el código

El test fuerza el presupuesto **antiguo** con `WORKER_SHARE=1`, `IPC_RESERVE_S=0`
y `HOST_GUARD_S=0`. Las capturas muestran aproximadamente:

```text
host_s = worker_s = receive_s = 0.99997 s
reserve_s = 0
```

`call()` arma una alarma host de 1 s antes de `exchange()`. El presupuesto se calcula
con el tiempo restante. El worker recibe prácticamente todo ese plazo. Compiten dos
rutas reales:

1. La alarma o el receive timeout vence sin respuesta: `_call` registra
   `response_received=False`, rompe la sesión y declara efectos `UNCONFIRMED`.
2. Llega una respuesta de error del worker antes de que venza/interrumpa la lectura:
   `_call` construye un `TimeoutError` con `response_received=True` y efectos
   `UNCONFIRMED`. Los códigos que pasan por esa rama son
   `TIMEOUT_EFFECT_UNCONFIRMED` y `BACKEND_ERROR_EFFECT_UNCONFIRMED`.

El `True` del fallo anterior identifica la segunda rama. El log anterior no conserva
`worker_code` ni los relojes de esa llamada; no permite atribuir con certeza el código
concreto o una carga causal del host. El worker sintético configurado con 1,5 s de
retardo y un plazo de aproximadamente 1 s es compatible con la respuesta de timeout.
La aserción antigua presupone que siempre gana la primera ruta, aunque no hay margen
que ordene determinísticamente ambas.

La producción usa `WORKER_SHARE=0.7`, reserva IPC de 0,25 s y guard de 0,05 s. No se
han modificado estas constantes. Ambas rutas conservan la incertidumbre de efectos;
no se reintenta automáticamente un movimiento. No se extrapola este diagnóstico a
una maniobra SITL, que no ha ocurrido.

## Reproducción

Prueba original, sin instrumentación:

```bash
.venv/bin/python -m pytest -q tests/test_rover_pipe_budget.py::test_old_budget_lets_the_real_alarm_break_the_session
```

Captura adicional, conservando las aserciones originales y usando un fichero nuevo:

```bash
PYTHONPATH="$PWD/evaluation/rover_readiness_2026_11_19/timing:$PWD" TIMING_CAPTURE_OUT=/tmp/rover-timing-new.json .venv/bin/python -m pytest -q -p exception_capture tests/test_rover_pipe_budget.py::test_old_budget_lets_the_real_alarm_break_the_session
```

`timing/summary.json`, `run-1.json` a `run-5.json` y sus logs conservan los resultados.
El plugin solo observa la excepción producida; su pequeño coste de captura ocurre
después de seleccionar la rama y puede afectar el resto del scheduling. Las cinco
repeticiones son una muestra, no una garantía de ausencia de carrera.

## Resolución propuesta, sin aplicar

Preparar una revisión del arnés que controle explícitamente la entrega de respuesta
y la alarma, conservando por separado una prueba real de SIGALRM/pipe y una prueba
de respuesta de timeout del worker. Cada prueba debe exigir su rama concreta,
`effects=UNCONFIRMED`, no reenvío y capacidad de parada o rechazo coherente según el
estado del canal. Los límites de producción y las aserciones actuales permanecen
intactos en esta entrega; no se marcan xfail ni se amplían tolerancias.
