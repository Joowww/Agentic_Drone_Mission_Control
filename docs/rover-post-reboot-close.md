# Cierre administrativo de STOP después de reinicio del host

`tools/rover_post_reboot_close.py` añade una vía específica sin cambiar el cierre
activo existente. No arranca Docker, no hace exec dentro del contenedor, no llama
al daemon ROS y no envía señales. No autoriza movimiento ni cambia políticas.

Preparación (solo lectura bajo los mutexes existentes):

```bash
.venv/bin/python -B -m tools.rover_post_reboot_close prepare \
  --owner 786d7885-ed10-48f7-945e-c84ccd8deea4 --operator joelm
```

Requiere START/STOP y claim correspondientes, recibo STOP exitoso sin procesos
restantes ni señales ajenas, reserva UNCONFIRMED debida solo a cooldown, host con
boot_id diferente, mismo motor/contenedor/imagen/fecha de creación y StartedAt,
contenedor exited con PID 0 sin exec pendiente y FinishedAt entre STOP y el
arranque del host actual. Esa cronología es consistente con apagado/reinicio;
no identifica quién apagó el host o Docker. Se rechaza un contenedor reiniciado,
recreado o desaparecido. Procesos y endpoints de simulación en el host bloquean.
Las políticas deben seguir True / False / False. Los lectores originales y
los archivos de evidencia quedan vinculados por SHA-256 a la declaración.

La salida incluye un scope exacto y una declaración
`AUTHORIZE_PASSIVE_STOP_POST_REBOOT_FINALIZE`, caducidad UTC y monotónica de
300 segundos. Guardar el JSON completo de preparación en un archivo nuevo.
La preparación no modifica la reserva. Una declaración caducada exige preparar
otra, nunca extender ni reutilizar una autorización antigua.

Solo después de autorización explícita del operador:

```bash
.venv/bin/python -B -m tools.rover_post_reboot_close apply \
  --request-file <preparacion.json> --authorization '<declaracion exacta>'
```

La aplicación revalida las condiciones, crea un guard de reconciliación durable,
conserva copias exactas de los originales y cierra como CLOSED_INCOMPLETE.
Un fallo conserva bloqueos y estado incierto. No declara validación ni misión
completada. No edita los START/STOP originales ni sus logs. El arranque posterior
requiere su propia preparación y permiso. La política SITL y el movimiento de
un metro necesitan autorizaciones independientes vinculadas a la nueva sesión.

Pruebas focalizadas:

```bash
.venv/bin/python -B -m pytest -q -p no:cacheprovider \
 tests/test_rover_post_reboot_close.py tests/test_rover_stop_cooldown_finalize.py
```

**Estado actual (30/11/2026):** `PASSIVE_SCOPE_POLICY_ENABLED` está en `False` a propósito (`835702e64`), así que
esta herramienta se niega siempre (`Policies changed`) antes de escribir nada. Las pruebas de ese rechazo se
ejecutan siempre. Las pruebas originales del cierre solo se ejecutan con `TFG_RESEARCH_PASSIVE_POLICY=1`, dentro de
su sandbox y con la política activada solo en memoria
([ESTADO_FINAL_Y_PENDIENTES.md](ESTADO_FINAL_Y_PENDIENTES.md) §5.1).
