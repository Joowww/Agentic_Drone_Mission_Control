# Exportación para PlotJuggler

Los CSV contienen `time_s` y una columna numérica con nombre de señal. Hay un archivo
por señal y vehículo/namespace: esto permite importar directamente series de distintas
frecuencias sin rellenar filas ni interpolar valores. Un CSV largo con columnas
signal/value no se entrega como si PlotJuggler fuera a pivotarlo automáticamente.
`events.csv` conserva texto de eventos en una tabla aparte; no se convierte texto
arbitrario en una falsa magnitud numérica.

## Dos fuentes demostradas

1. `results/plotjuggler-versioned/ap_v1` y `ap_v2`: observaciones históricas de estado y
   geopose completamente versionadas en el commit base. Cada namespace aporta tres
   valores de armado, modo y altura AMSL, con tiempos originales del observador.
   Los nombres ap_v1/ap_v2 no atribuyen identidades adicionales a los vehículos.
2. `results/plotjuggler-recorded`: registro externo real de SITL de `f47a70d4`, cuya
   huella está anclada en `evaluation/rover_plan_route_start_20261126T065054Z/route-record.json`.
   El JSONL externo no estaba versionado en este checkout; sí lo están su referencia,
   hash y resumen. Se verifica ese hash antes de exportar. Hay 4.697 muestras de
   velocidad y altura local, 97 de armado y modo, 347 por señal GLOBAL_POSITION_INT
   y LOCAL_POSITION_NED, y 69 eventos STATUSTEXT.

La altura `height_local_m` del odómetro no se renombra como AMSL o altura relativa
al terreno. El modo se conserva como código ArduPilot; su interpretación depende de
la clase y versión del vehículo. La batería no está registrada en este replay y no
se genera una curva con ceros. Las alturas AMSL y relativa al home se conservan separadas; el eje z NED mantiene
su signo positivo hacia abajo. La velocidad horizontal global se deriva de la norma
de vx/vy observados, y el ascenso positivo de -vz, conservando fórmulas en metadata.
Las clases MAVLink no soportadas se enumeran en metadata,
no se presentan como señales procesadas. Posiciones/latitud/longitud requieren una
opción explícita del exportador; se omiten por defecto.

## Apertura y comparación

1. Abrir PlotJuggler y elegir la carga de archivos CSV. Seleccionar, por ejemplo,
   `rover_01__speed_mps.csv` y `rover_01__armed.csv` del mismo directorio.
2. Elegir `time_s` como columna temporal, en segundos. Arrastrar las columnas numéricas
   al gráfico. Verificar unidades, origen y hash en `metadata.json` antes de interpretar.
3. Para comparar ejecuciones, exportarlas en directorios distintos con prefijos de
   vehículo distintos, por ejemplo `run_A_rover` y `run_B_rover`; importar ambos y
   superponer velocidad/armado. Usar los mismos criterios de origen del reloj.
4. Los replays monotónicos se alinean por primera observación documentada, no por un
   reloj absoluto compartido. Si interesa alinear eventos de arranque, usar un marcador
   realmente presente en ambos registros y documentar manualmente el desplazamiento.
   No hay remuestreo automático ni corrección de relojes en el exportador.
5. Consultar los STATUSTEXT de `events.csv` como anotaciones externas. No inferir
   distancias al objetivo o error de waypoint por muestra sin la asignación temporal
   de objetivos. Los errores finales por llegada permanecen en el resumen de misión.

No se instaló ni ejecutó la GUI de PlotJuggler. La compatibilidad demostrada es el
formato CSV numérico con columna temporal; la apertura interactiva queda pendiente.

Referencias primarias: [MAVLink](https://mavlink.io/en/messages/common.html#GLOBAL_POSITION_INT),
[PlotJuggler](https://github.com/PlotJuggler/PlotJuggler).
