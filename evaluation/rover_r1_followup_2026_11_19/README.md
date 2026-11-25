# R1, revisión adicional: valla de ejecución y captura de fuentes

Propuesta aislada; no adoptada en el árbol activo. No concede R2 ni movimiento.
El paquete anterior `evaluation/rover_r1_2026_11_19/` conserva sus bytes y su sello.

- `candidate.patch`: parche completo actualizado, para revisar sobre las fuentes
  activas conservadas. SHA-256:
  `4e799c0ac3143eba3871641f65f89dc665d3e1c696a35ed3be89b1fc8740ee9a`.
- `delta-from-reviewed-R1.patch`: únicamente las diferencias respecto a la copia
  candidata revisada anteriormente. No se aplica sobre el árbol activo inicial.
- `manifest.json`: los 13 archivos propuestos, sus hashes activos, anteriores y
  nuevos, la transición de lectores y las cuatro fuentes de la captura pasiva.
- `candidate/`: fuentes propuestas; `original/`: archivos activos sustituidos.
- `process-reader-pairs.json`: hashes origen históricos y destinos actualizados.
- `tests.json`, `tests/`: resultados finales y ejecuciones intermedias conservadas.
- `affected-test-inputs.json`: lista exacta de los módulos de la regresión final.
- `input-manifest.json`, `preservation.json`: preservación del árbol y políticas.
- `prior-package-integrity.log`: verificación del sello R1 anterior.
- `SHA256SUMS`: sello de esta entrega, excluyéndose a sí mismo.

Se han comprobado ambos parches con `git apply --check`, sin aplicarlos.
El parche completo incluye las correcciones del primer R1; no se deben aplicar
ambos parches consecutivamente. Su adopción requiere la autorización todavía pendiente.

## Cambios acotados respecto a R1

Se revisan el lector, START, el transporte de hashes del lifecycle, los dos hashes
destino del consumidor histórico, la fixture de Docker y un nuevo módulo de pruebas.
Las aserciones previas se conservan. STOP, ejecutores operativos, parámetros,
políticas y módulos temporales no reciben cambios adicionales respecto al candidato
anterior. Los hashes origen de los lectores y sus archivos archivados no cambian.

Las cuatro fuentes se capturan y se comprueban frente al contexto del lifecycle.
La sonda y el runner usan esa captura. La identidad completa se comprueba antes y
después de la sonda y antes del runner. Este último comprueba la generación antes
de desplegar los bytes capturados y lanzar dentro del mismo `docker exec`.

## Reproducción offline

La copia usada es `/tmp/rover-r1-followup-candidate`, con las fixtures históricas
locales completas de R1 y el entorno Python existente, sin instalaciones nuevas.
Para reproducir, reconstruir una copia aislada con los archivos iniciales del
manifiesto y las fixtures documentadas en el paquete anterior; superponer allí
`candidate/`, nunca en el árbol activo antes de la autorización.

Las ejecuciones usan cwd `/home/joelm`, `PYTHONPATH` apuntando a la copia y el
Python existente. Ese cwd mantiene la comprobación histórica que rechaza rutas
relativas fuera del sandbox `/tmp`. Ejemplo focalizado:

```bash
cd /home/joelm
PYTHONPATH=/tmp/rover-r1-followup-candidate \
 /home/joelm/TFG/Agentic_Drone_Mission_Control/.venv/bin/python -m pytest \
 /tmp/rover-r1-followup-candidate/tests/test_rover_passive_start_revision.py \
 /tmp/rover-r1-followup-candidate/tests/test_rover_session_process_revision.py \
 /tmp/rover-r1-followup-candidate/tests/test_rover_passive_backend_identity.py -q
```

La regresión final usa los módulos de `affected-test-inputs.json`. Las repeticiones
focalizadas forman un subconjunto y no aumentan el total de tests distintos.
Una ejecución intermedia se interrumpió expresamente para añadir la fijación del
import del catálogo antes de repetir la regresión con los bytes definitivos; se
conserva su motivo y no se presenta como validación final.

Todos los Docker de las pruebas son dobles. La prueba del runner usa un filesystem
temporal y un lanzamiento simulado. No se ejecutó Docker real, backend real, ROS,
SITL ni vehículo. Las tres políticas permanecen en False.

Los dos hallazgos temporales anteriores siguen abiertos en
`evaluation/rover_r1_2026_11_19/timing-followup/`; sus módulos y pruebas no se
modifican ni se dan por corregidos. La propuesta de preparación administrativa
del contenedor es documental, sin implementación ni ejecución.

Informe, limitaciones y separación entre preparación, recuperación y sesión:
[revisión adicional R1](../../docs/architecture/rover-r1-start-fence-review-2026-11-19.md).
