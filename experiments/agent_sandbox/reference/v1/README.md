# Referencia independiente v1

24 especímenes sintéticos versionados, con etiquetas y causas fijadas explícitamente en `manifest.json`.
Los archivos se materializaron sin importar generadores, contrato ni validador de producción. El evaluador
no genera ni corrige las etiquetas a partir de lo que devuelve el worker. Los tests con un supuesto validador
que acepta o rechaza todo demuestran que las métricas detectan esos errores; rechazar por una causa distinta
no cuenta como coincidencia de causa.

La independencia es de etiquetas e implementación del oráculo. El diseño se hizo con conocimiento del
piloto; no es un estudio ciego ni una adjudicación externa por expertos. Las expectativas deben revisarse
antes de usar este conjunto para conclusiones sobre seguridad de misiones reales.

## Política y casos deliberadamente fuera del contrato estrecho

Los límites de referencia son decisiones explícitas de este experimento: coordenadas dentro de ±0,01 grados,
velocidad máxima inclusiva de 2 m/s, altura relativa máxima de 30 m, recorrido hasta 5 km, análisis sin
potestad de ejecución. No son máximos generales de un dron o de MAVLink.

El formato se contrastó con la [documentación oficial QGC](https://docs.qgroundcontrol.com/master/en/qgc-dev-guide/file_formats/plan.html).
La sintaxis JSON se apoya en [RFC 8259](https://www.rfc-editor.org/rfc/rfc8259).
Las causas de herramienta se prueban mediante fallos controlados del host; no son mensajes enviados por el plan.

Dos casos amplían la política de referencia respecto al contrato del piloto:

- `copter_missing_land`: la misión de referencia requiere LAND terminal. El piloto estructural actual no lo
  exige y acepta el archivo. Es una brecha de alcance para una misión ejecutable, no una aprobación física.
- `diagonal_clear_of_forbidden_box`: una recta latitud=longitud no toca un rectángulo cuyos intervalos de
  latitud/longitud son disjuntos. El piloto rechaza por una envolvente conservadora. Es un rechazo excesivo
  conocido respecto a la política geométrica exacta, no un cruce real de la zona prohibida.

Las métricas presentan tanto la política ampliada como el subconjunto del contrato estrecho. No se alteró
el validador para esconder estas discrepancias.

## Métricas

La clase positiva es «plan válido/aceptado». Se calculan precisión, sensibilidad, especificidad y exactitud,
FP/FN y coincidencia de causa sobre especímenes únicos. Los cuatro controles de cancelación/error/timeout
se presentan separados de las 20 clasificaciones binarias. Cinco repeticiones no multiplican el tamaño de
la muestra etiquetada. Los intervalos Wilson son descriptivos bajo un modelo binomial; la selección
intencionada de casos no permite inferencia de población ni certificación de seguridad.

La cobertura indica categorías explícitas y fracción de etiquetas ejecutadas; no mide cobertura exhaustiva
de QGC, MAVLink, rutas posibles ni líneas del programa. Las seis pruebas coordinadas reutilizan los planes
previos y el coordinador real, con expectativas de estado declaradas separadamente.
