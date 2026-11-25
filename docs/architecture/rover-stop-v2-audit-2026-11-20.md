# STOP V2: auditoría previa y bloqueo de procedencia en el lector fijado

Fecha: 20/11/2026. Estado: `BLOCKED_PENDING_FIXED_READER_COMPATIBILITY_REVIEW`.
R1 adoptado permanece intacto. No se aplica el candidato STOP anterior ni se crea
un candidato operativo V2 mientras siga abierto el bloqueo identificado aquí.

Evidencia: [paquete de auditoría](../../evaluation/rover_stop_v2_review_2026_11_20/README.md).

## 1. Construcción del runner

El productor real `readonly_probe_source('verify_passive_stop')` genera un bootstrap
de dos módulos en memoria y termina exactamente con:

```python
print(json.dumps(m.verify_passive_stop()))
```

Se ha comparado su AST y el prefijo obtenido por el candidato anterior. Con los
bytes R1 actuales, el corte elimina exclusivamente esa última expresión; no corta
un literal interno del lector. Por tanto, no se reproduce un corte incorrecto con
el productor actual. El problema es la ausencia de una condición estructural
explícita que lo rechace si cambia el productor o se recibe otra estructura.

La transformación correcta puede prepararse sin cambiar el productor: analizar el
AST, validar el bootstrap completo y sus literales contra los fuentes capturados,
exigir la última expresión exacta y reemplazarla mediante nodos AST. Debe conservar
una llamada explícita a `m.verify_passive_stop()`, validar su resultado y solo entonces
invocar `m.shutdown()`. No basta validar únicamente el nombre de la última función.

El candidato anterior elimina esa llamada final en el runner, pero **no elimina
todas sus garantías**: `shutdown()` vuelve a ejecutar `passive_context()` y
`passive_stop_inventory()` al entrar y durante `discover()`. Esas comprobaciones
ya existen; no necesitan duplicarse mediante cambios del lector para resolver el
corte textual. La transformación AST quedaría en el controlador STOP.

## 2. Resultado de la sonda

El contrato real de `verify_passive_stop()` tiene cuatro campos:

```text
success: true
session_id: identificador de la sesión solicitada
container_init_ticks: entero no negativo
processes: lista de pares [pid, start_ticks]
```

El productor devuelve éxito después de validar contexto e inventario, o lanza una
excepción. No utiliza `success:false` para sus errores ordinarios. Esto no justifica
aceptar una respuesta de transporte incompleta o contradictoria.

El candidato anterior solo valida el tipo y signo de `container_init_ticks`.
Se han reproducido **seis contratos inválidos que llegan al STOP simulado**: éxito
falso, ausente, nulo, texto UNKNOWN, entero y sesión equivocada. Ninguno produce
señales reales: son contraejemplos del contrato en un doble de Docker.

También se confirma que JSON malformado, `null`, listas, objetos sin ticks y ticks
booleanos o de texto ya se rechazan; un retorno no cero de la sonda bloquea antes
de efectos. No es necesario cambiar esas garantías.

La validación pendiente debe exigir objeto del esquema esperado, `success is True`,
sesión exacta, generación con tipo entero estricto y lista de identidades bien
formadas. El runner debe volver a exigir respuesta positiva y generación coincidente
en su revalidación local, antes de entrar en el cierre. Un error o incertidumbre
debe bloquear sin señales ni limpieza.

## 3. Qué revalida realmente shutdown

| Garantía | Código actual y límite |
| --- | --- |
| Identidad persistente completa y `StartedAt` | El guard del host compara metadatos completos antes/después de la sonda y antes del runner. `shutdown()` compara el contexto completo solicitado con el encabezado persistido, pero no vuelve a consultar Docker dentro del namespace |
| Boot | `passive_context()` lee el boot actual y exige igualdad con el scope |
| Generación PID 1 | Lee `/proc/1/stat`; compara la generación adquirida y el estado de la sesión. Se llama al entrar, al descubrir y antes de señalizar |
| Sesión, perfil y propietario | Exige UUID canónico, `rover_only`, modos excluyentes y encabezado persistido exactamente igual al contexto |
| Inventario y atribución | Lectura completa, selección por marcas de sesión/boot/perfil, rechazo de descendientes incompletos, otra sesión del proyecto y auxiliares sin atribuir |
| PID reutilizado o dueño cambiado | Relee el PID antes de la señal; compara identidad `(pid,start_ticks)`, argv, padre y marcas. Las pruebas originales vuelven a pasar |
| UNKNOWN o reinicio | Los errores de inventario/contexto bloquean; el cambio de generación justo antes de señalizar se reproduce con cero señales y estado retenido |
| Cierre incierto | Los errores impiden borrar estado. La ausencia final de procesos no convierte un error en confirmación |

No debe afirmarse que el lector observa de nuevo toda la identidad Docker antes
de **cada** señal. Se demuestra además que puede completar el cierre simulado sin
llamar a `subprocess.run` para consultar Docker. La combinación actual es guard
host más vallas del namespace, no una transacción atómica Docker–señal.

Tampoco se atribuye atomicidad kernel a la secuencia lectura de PID–`os.kill`:
se revalida antes de llamar, pero no se usan pidfds. Las pruebas acreditan los
intercalados reproducidos, no todos los posibles cambios posteriores a la última
lectura. Exigir esa garantía absoluta requeriría otra revisión explícita.

## 4. Bloqueo nuevo: un import diagnóstico fuera de la captura

En `read_process()` el orden actual es:

```python
if item.startswith(b'TFG_DIAGNOSTIC_AGENT='):
    try:
        selection = diagnostic_api().digest(json.loads(item.split(b'=', 1)[1]))
    except (ValueError, TypeError):
        pass
```

La evaluación llama a `diagnostic_api()` **antes** de parsear el valor JSON.
Por ello un marcador vacío intenta resolver la API aunque después `json.loads`
fuera a rechazarlo. Se reproduce con un `/proc` temporal y una API no disponible.

El caso vacío no es hipotético en la integración: START R1 configura
`TFG_DIAGNOSTIC_AGENT=` y el launch hereda el entorno. Una prueba con Popen simulado
confirma esa herencia sin lanzar ROS o vehículos.

`diagnostic_api()` puede importar `tools.rover_xrce_trace.selection` o
`tfg_diagnostic_agent`. El `verified_import` del bootstrap liga los dos nombres del
catálogo a la captura, pero delega los demás imports. Una prueba ejecuta el bootstrap
real con los bytes capturados y demuestra que `read_process()` utiliza una selección
diagnóstica proporcionada por un módulo ambiente externo a esa captura.

Esto impide afirmar que todo el código de proyecto alcanzable durante el inventario
pasivo procede exclusivamente de la captura. Un import bloqueado por una política
estricta daría UNKNOWN; bloquear indiscriminadamente la ruta diagnóstica también
puede impedir inventariar los propios procesos pasivos con la marca vacía heredada.

No se introduce un stub de selección, no se sustituye `m.diagnostic_api`, no se
suprimen marcas del inventario y no se amplía silenciosamente la captura a un árbol
diagnóstico adicional. Esas alternativas cambiarían semántica o la base de confianza
y necesitan revisión propia. La corrección mínima a revisar debe ordenar el parseo
y la clasificación de la marca antes de resolver dependencias diagnósticas y definir
el rechazo pasivo de casos diagnósticos reales sin cargar código de proyecto no verificado.

Esa corrección afecta a **`sim_processes.py`, lector fijado**. Se aplica la condición
de detener la corrección operativa y explicar su compatibilidad; no se modifica.

## 5. Revisión de hashes y compatibilidad necesaria

La versión adoptada de `sim_processes.py` tiene SHA-256:
`1eefbb427ddd7afd0345f4130c60d1837e29498836681120de7925beb19e9a92`.
El nuevo hash destino queda **sin determinar**: no se ha escrito una modificación
del lector ni se reutiliza un digest anterior para bytes nuevos.

Una revisión posterior debe:

1. Conservar los originales V1 y archivar además los bytes R1 adoptados antes de
   cualquier sustitución.
2. Identificar el lector nuevo y revisar una transición exacta, no añadir el archivo
   a `REVISABLE_PINS`. START puede conservar su hash R1
   `660e27bfcaa0d6f44874f59ba115b86db580814f5513d3a934356130057257e4`.
3. Diferenciar la ruta desde lectores históricos originales hacia la nueva pareja
   revisada y la ruta desde R1, donde cambiaría el lector pero START permanecería igual.
   La regla V1 actual exige su pareja exacta; cambiar solo un hash no es compatible.
4. Mantener verificables las pruebas y enlaces V1 mediante archivos archivados,
   preservando byte a byte las auditorías. Probar rechazos de parejas parciales,
   cambios ajenos y autorizaciones antiguas, y repetir sucesores y recuperación.
5. Obtener aprobación de los bytes y protocolo nuevos. Una eventual aplicación de
   un sucesor seguirá necesitando observación actual y declaración de scope nueva;
   no se ejecuta ni consume nada de ello en esta auditoría.

Si además se exige lectura Docker contemporánea antes de cada señal, habrá que
revisar un mecanismo de comprobación entre host y lector; las comprobaciones
actuales no permiten certificarlo como si ya estuviera implementado.

## 6. Pruebas y dictamen

- **182/182** pruebas anteriores repetidas sin cambiar sus comprobaciones.
- **20/20** pruebas forenses nuevas: seis reproducen aceptación indebida; siete
  confirman rechazos ya existentes, y las restantes comprueban error de sonda,
  estructura del productor, imports, consulta Docker, generación e herencia de marcas.
- R1 y sus 13 hashes adoptados permanecen intactos; las tres políticas siguen False.
- Ninguna operación Docker real, señal real, preparación, R2, commit, push o merge.

Los veinte éxitos significan que los contraejemplos se reproducen, **no** que STOP V2
supere criterios de aceptación. No se ocultan fallos convirtiéndolos en validaciones
operativas positivas. Los XML, logs y el código exacto de auditoría están disponibles.

**Dictamen: no hay un STOP V2 adoptable sin resolver antes la revisión del lector.**
Los cambios AST y de esquema son realizables sin transición por sí solos, pero no
cierran la procedencia solicitada. No se entrega un parche operativo incompleto con
etiqueta de candidato aprobado. El paquete contiene un parche de tests de auditoría,
claramente separado; el SHA del candidato operativo figura como `null`.

La siguiente decisión es autorizar, si procede, la preparación de esa revisión
acotada del lector y su compatibilidad. No es una autorización de aplicación,
preparación del contenedor ni R2. Los riesgos temporales anteriores siguen abiertos.
