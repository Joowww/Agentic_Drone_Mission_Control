# ADR: completar el MVP con ejecución de prueba explícita

Estado: aceptada para validación offline, 19/11/2026.

## Contexto

El supervisor LangGraph y los dos especialistas ya generan propuestas validadas.
La demo integrada termina pendiente de autorización. El ejecutor terrestre mantiene
`OPERATIONAL_ROVER_ENABLED=False` y la política del ensayo SITL está desactivada.
Las entregas aisladas de noviembre incluyen demos, contratos y observabilidad
adicionales que no están integrados en el checkout operativo.

## Alternativas

1. Importar todas las entregas aisladas. Añadiría contratos de observación y políticas
   de capacidades coexistentes, junto con dependencias de observabilidad, antes de
   verificar una única misión común.
2. Habilitar el rover operativo para completar la demo. No resuelve la ausencia de
   evidencia contemporánea de localización, movimiento y parada.
3. Reutilizar los agentes y contratos existentes, completar tareas mediante un
   fixture sin transporte y recuperar separadamente las correcciones QGC comprobadas.

## Decisión y justificación

Se adopta la alternativa 3. `OfflineExecution` es una frontera de ejecución de prueba,
no un supervisor nuevo. Consume la propuesta existente, revalida Hermes y rover,
comprueba identidad, orden y dependencias y devuelve resultados por tarea.
Solo acepta aprobación vinculada al fixture y nunca transmite autoridad operativa.
El servidor MCP de planificación expone el supervisor actual con vocabulario controlado,
sin registrar configuraciones ni añadir un segundo grafo.

D1, D2 final y la validación finita de home se recuperan desde las entregas aisladas
tras reproducir sus fallos. El estado de aclaración de una entrada estructurada se
conserva antes de entrar al grafo. Los contratos de percepción alternativos de aquellas
entregas quedan fuera hasta acordar una única migración y sus fuentes acreditadas.

## Consecuencias

Es posible verificar de extremo a extremo los tres roles, las dependencias, la
aprobación de prueba, errores y cancelación, con cero comandos. Se conservan los
planes de dos drones. El resultado `COMPLETED_OFFLINE` no sustituye `VERIFIED_SITL`.
El cliente Hermes aún necesita conexión y validación de configuración propias.

## Riesgos y límites

El fixture calcula muestras del plan, sin dinámica ni telemetría; no permite medir
rendimiento físico. La idempotencia es local a una instancia; no constituye un
scheduler persistente. Los timeouts son resultados inyectados, no watchdogs de
hardware. El paso a SITL requiere los ejecutores, reservas, binding y parada
existentes, además de las revisiones pendientes del rover. Los datos de percepción
actuales son sintéticos y su contrato geométrico v1 no incorpora misión/intento;
no se acredita atribución de una cámara real con este hito.
