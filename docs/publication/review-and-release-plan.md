# Revisión y preparación de publicación

La rama de staging tiene nombre técnico neutral. Los commits nuevos usan la
identidad Git habitual del propietario, sin firmas ni trailers de coautoría.
Los nombres reales de tecnologías, protocolos, modelos y dependencias del TFG
se conservan. Las excepciones de runtime se revisan por hash exacto de línea,
archivo y regla, sin excepciones globales por nombre de proveedor.

El árbol heredado contiene atribuciones de desarrollo en evidencias selladas,
identificadores de compatibilidad y documentación retrospectiva. No se puede
certificar neutralidad completa de ese árbol. No se han cambiado sus bytes ni
sus sellos para ocultar su procedencia. Los nombres anteriores también pueden
permanecer en diffs históricos tras un renombrado; un commit de limpieza no
elimina los blobs de sus antecesores.

## Puerta de revisión reproducible

`tools/publication_review.py` recibe una lista JSON externa de términos y genera
un informe privado de ubicaciones y otro sin nombres ni textos de atribución.
No modifica el historial ni los originales. El alcance es el árbol actual,
metadatos de commits antecesores y la rama actual; no inspecciona todos los blobs
de cada árbol histórico ni otras ramas de trabajo. Los binarios requieren una
revisión de metadatos adicional. Un resultado BLOCKED prohíbe certificar una
publicación completa aunque los mensajes de commit estén limpios.

```bash
python -m tools.publication_review \
  --terms-file /ruta/privada/terms.json \
  --allowed-runtime docs/publication/runtime-exceptions.json \
  --private-report /ruta/privada/locations.json \
  --out /ruta/privada/review.json \
  --prepare-candidate /ruta/privada/candidate-nuevo
```

La lista de términos y las ubicaciones completas deben quedar fuera del árbol
que se publicará. La lista aplicada está identificada por su SHA-256 en el
informe. Las excepciones no permiten añadir nuevas atribuciones en una línea
modificada: su hash ya no coincidiría.

La copia opcional es un **candidato parcial de revisión**, sin `.git`. Copia
solo bytes textuales admitidos, con hashes originales por archivo; retiene fuera
del candidato archivos con referencias pendientes, binarios y enlaces simbólicos.
El manifiesto usa identificadores hash para rutas omitidas. No es una distribución
completa, ni demuestra que todos los tests y vínculos antiguos funcionen: estos
pueden necesitar archivos omitidos. Los puntos de entrada demostrados se
identifican por separado. Los archivos copiados no se redactan ni transforman.

## Solución segura para la publicación definitiva

1. Conservar un archivo privado completo del repositorio original y los paquetes
   históricos. Verificar sus sellos antes de cualquier operación posterior.
2. Revisar las ubicaciones pendientes del informe privado. Separar menciones de
   tecnología legítima de atribuciones de desarrollo; admitir las primeras con
   excepciones exactas y justificar las decisiones.
3. Mantener las evidencias originales fuera de la distribución pública cuando
   su publicación choque con la restricción de presentación. Referenciarlas por
   hash y conservar un catálogo privado de correspondencias. Una tabla derivada
   neutral tendrá identidad propia y declarará su carácter derivado.
4. Resolver la capa de compatibilidad histórica y las dependencias de los tests
   antiguos antes de calificar el candidato como proyecto público completo.
   No eliminar identificadores que todavía consuman evidencias sin un adaptador
   explícito, revisado y probado.
5. Tras aprobar esa distribución concreta, preparar un repositorio público
   independiente con un commit raíz técnico y la identidad habitual del
   propietario. No trasladar `.git`, remotos locales, rutas del host ni ramas
   antiguas al nuevo repositorio. Registrar privadamente el commit fuente y la
   correspondencia de hashes. Esta preparación de historial requiere aprobación
   explícita; no se ha ejecutado.
6. Instalar desde cero, ejecutar regresiones e integridad, inspeccionar también
   binarios y metadatos y volver a aplicar la puerta de revisión. Solo entonces
   solicitar autorización de publicación.

No se ha hecho push, merge ni reescritura de historia. Las ramas y repositorios
que pertenecen a otros trabajos no se renombran desde este staging.
