# ADR: conservar el bloqueo de sesión hasta revisar propiedad y cierre

Estado: aceptada para esta entrega; promoción operativa pendiente. Fecha: 19/11/2026.

## Contexto

El entorno contiene ROS 2 Humble, Gazebo Harmonic y un binario ArduRover, pero el
contenedor está detenido. La entrada pública `rover_only` se bloquea antes del
backend por política de promoción. Las políticas de movimiento también están
cerradas y el manifiesto histórico no coincide con todos los bytes actuales.

## Alternativas

- Promover directamente la política o arrancar por otro perfil/backend.
- Cambiar los lectores de proceso y actualizar pines sin cerrar sus dependencias.
- Mantener las puertas actuales, demostrar el rechazo y preparar la revisión exacta
  del paquete mientras se valida la conexión MCP de planificación.

## Decisión

Se adopta la tercera opción. No se modifican políticas, lectores fijados, parámetros,
reservas ni scripts de simulación. Se añade inventario reproducible de solo lectura,
feedback de rechazo para el Rover Agent y una prueba real del cliente MCP Hermes
con configuración efímera, sin proveedor LLM.

## Justificación y consecuencias

La presencia de paquetes no demuestra identidad, localización, control ni parada.
El rechazo preserva las garantías de propiedad de sesiones y el tratamiento de
cierres inciertos. La conexión Hermes puede verificarse de forma independiente.
El hito de movimiento permanece `BLOCKED`, con desplazamiento desconocido y parada
sin verificar. La demostración dron–rover SITL depende de cerrar ese hito individual.

## Riesgos y criterio de revisión

El diagnóstico instalado se limita a metadatos estáticos, y el inventario nunca
produce autorización. La prueba Hermes depende de APIs internas del cliente
instalado; los hashes registrados y la CLI explícita permiten detectar una versión
distinta. La promoción del rover requiere revisión nueva de fuentes, alcance y
pruebas de propiedad/cierre, seguida de una sesión y autorización exactas. Los
resultados de fixture y las inspecciones no pueden sustituir telemetría atribuida.
