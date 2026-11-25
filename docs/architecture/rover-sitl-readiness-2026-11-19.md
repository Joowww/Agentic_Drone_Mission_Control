# Estado y procedimiento del primer desplazamiento SITL

## Evidencia actual

Inspección de lectura del 19/11/2026:

- Contenedor `tfg-ardupilot-gazebo`: `exited`, código 255, `OOMKilled=false`.
  Último inicio: 13/11/2026 17:15:27 UTC; finalización: 15/11/2026 15:04:27 UTC.
- `resolve_active_simulation()` devuelve `UNKNOWN`, `bound=false`, motivo
  `ActiveExecutionReadError: metadata.before.status: METADATA_NOT_ACTIVE`.
- `tools/rover_ground_executor.py`: `OPERATIONAL_ROVER_ENABLED=False`.
- `tools/rover_sitl_trial_policy.py`: `SITL_TRIAL_POLICY_ENABLED=False`.
- Existen contenedores activos de otros proyectos. No se han detenido, borrado ni
  recreado contenedores o volúmenes. No se ha arrancado SITL durante esta revisión.

El código 255 no permite determinar la causa de terminación. El final del log
muestra señales SIGTERM a procesos Gazebo y salida de consola; no demuestra un
fallo del controlador ni una navegación. No se registra desplazamiento alguno.

## Bloqueos diferenciados

| Bloqueo | Evidencia | Consecuencia |
| --- | --- | --- |
| No hay simulación activa vinculada | `simulation-binding.json` | No puede acreditarse vehículo, sesión o telemetría actuales |
| Política operativa desactivada | `rover_ground_executor.py` | El ejecutor general no admite movimiento |
| Política de ensayo desactivada | `rover_sitl_trial_policy.py` | Tampoco puede utilizarse el ensayo acotado para obtener el primer movimiento |
| Contrato de control requiere revisión | `docs/rover-package-review-2026-11-09.md`, `docs/rover-first-navigation-sitl.md` | No se cambian pines, propietarios ni políticas para fabricar un resultado positivo |

Estos bloqueos se conservan como resultados `BLOCKED`, no como fallos del Rover
Agent. El nuevo hito offline no los elimina.

## Procedimiento reproducible después de resolver la revisión

1. Revisar el paquete de control y cierre identificado en los documentos enlazados.
   Las restricciones son garantías del ejecutor; un arranque no las levanta.
2. Inventariar contenedor, mounts y procesos. Acreditar que la siguiente sesión es
   exclusivamente SITL. Conservar la identidad del host y del contenedor, sin limpieza
   de imágenes, volúmenes ni registros históricos.
3. Usar la entrada protegida de lifecycle para el perfil revisado `rover_only`.
   Conservar owner, sesión, arranque y resultado. Si se rechaza, no recurrir al
   backend de shell para eludirlo. El perfil pasivo tiene bloqueos de propiedad
   documentados; deberán resolverse antes de usar ese camino.
4. Exigir readiness actual y `rover_01/v3` correctos. Obtener identidad, estado,
   capacidades de parada, topología y fuentes atribuibles al mismo arranque.
5. Obtener `rover_motion_binding.collect(container_id, lifecycle_id=...,
   environment_execution=..., host_boot_id=...)`. No reutilizar una captura histórica.
6. Medir cadencia y RTF de esa sesión con `rover_sim_metrics`. Pasarlos a
   `rover_first_navigation.cadence_from_metrics` con los mismos identificadores.
   Comprobar los requisitos de failsafe mediante `rover_autopilot_failsafe` sin
   alterar parámetros críticos.
7. Construir `rover_first_navigation.build_trial(evidence, lifecycle_id=...,
   environment_execution=..., host_boot_id=..., mission_bytes=..., cadence=...,
   autopilot_failsafe=...)`. El builder calcula el objetivo corto desde la pose
   acreditada; no se escribe una coordenada arbitraria.
8. Ejecutar `rover_first_navigation.dry_run(trial)` y conservar todos los motivos.
   Solo se puede proponer el ensayo si los requisitos reales pasan y la revisión
   habilita la política correspondiente. No sustituir facts por fixtures en vivo.
9. Obtener la declaración humana ligada al `scope_sha256` y los textos de admisión,
   coordinación y arranque previstos por el contrato. No aceptar la aprobación
   del fixture offline como autorización de movimiento.
10. Ejecutar una única prueba por el ejecutor protegido con límites de distancia,
    velocidad y tiempo revisados. Conservar muestras, estado inicial/final y
    resultado de parada/desarmado. No repetir una orden cuyo efecto sea incierto.
11. Evaluar el desplazamiento desde odometría atribuida y, cuando esté disponible,
    pose Gazebo independiente. Usar los umbrales de la revisión concreta: el
    evaluador histórico de primer metro y el de primera navegación tienen contratos
    diferentes; no mezclar sus tolerancias.
12. Cerrar mediante lifecycle protegido. Un cierre incierto conserva reservas y se
    reconcilia por las herramientas existentes. STOP de infraestructura no acredita
    inmovilidad previa, llegada ni aterrizaje.

## Criterio de aceptación

Guardar misión, intento, owner, lifecycle, vehículo y frame; fuente y antigüedad
de cada muestra; posición inicial y final; desplazamiento calculado; error respecto
al destino; límites y tiempos; parada observada; desarmado; estado de reservas y
cierre del worker. Una aceptación de comando sin estas observaciones no es éxito.

La misión dron–rover SITL deberá esperar el cierre acreditado del vuelo antes de
admitir el rover. La integración de este camino permanece pendiente hasta conseguir
el desplazamiento individual y el cierre seguro.
