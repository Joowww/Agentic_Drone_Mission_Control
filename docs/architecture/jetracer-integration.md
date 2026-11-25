# Preparación de la integración JetRacer Pro

Estado: interfaz `IMPLEMENTED`, adaptador físico `DESIGNED`, hardware `NOT_TESTED`.
No se ha establecido ninguna conexión al vehículo.

## Plataforma y fuentes

El objetivo es un Waveshare JetRacer Pro con Jetson Nano. NVIDIA publica JetRacer
y ejemplos Jupyter, incluida una imagen histórica basada en JetPack 4.5.1. Su guía
advierte que los kits de terceros necesitan las instrucciones del fabricante; la
imagen NVIDIA no debe asumirse compatible con el kit Waveshare. El sistema recibido,
su versión de JetPack/L4T y sus modificaciones deberán inventariarse.
Fuentes: [repositorio NVIDIA](https://github.com/NVIDIA-AI-IOT/jetracer),
[preparación de software](https://github.com/NVIDIA-AI-IOT/jetracer/blob/master/docs/software_setup.md).

Waveshare documenta control separado de dirección y aceleración mediante
`car.steering` y `car.throttle`, con ganancias y compensación de dirección.
La aceleración usa el intervalo [-1, 1] y cero solicita detener el motor. Estos
valores no son velocidades métricas. La documentación muestra acceso Jupyter por
la IP real del Jetson y puerto 8888. La versión del kit, la cámara y las
calibraciones deben comprobarse en el equipo recibido. No se atribuyen GNSS,
encoders, ROS 2 ni ArduPilot al vehículo sin inspección.
Fuente: [manual Waveshare JetRacer Pro](https://www.waveshare.com/wiki/JetRacer_Pro_AI_Kit).

El driver NVIDIA usa `ServoKit`; su implementación concreta no acredita el
cableado ni las asignaciones del Pro. No se copian valores de canales, ganancias
ni calibraciones al proyecto. Fuente:
[driver de referencia](https://github.com/NVIDIA-AI-IOT/jetracer/blob/master/jetracer/nvidia_racecar.py).

## Contrato reutilizado

`tools/rover_vehicle_contract.py:RoverVehicleExecutor` ya separa agente y hardware:
`identity`, `capabilities`, `observe`, `localization`, `telemetry`, `execute` y `stop`.
`NavigationPlan` expresa objetivo en un frame, velocidad máxima y timeout;
`ExecutionFeedback` conserva estado, error y semántica de fallo/parada.

`tools/jetracer_dry_run_adapter.py` implementa la interfaz sin actuadores y rechaza
`execute`. Carece de localización acreditada y no afirma una parada física.
Sus tests se reutilizan. No se crea un segundo driver provisional.

El adaptador físico futuro deberá traducir navegación a dirección/aceleración solo
después de disponer de una localización y un controlador revisados. El comando cero
no basta como evidencia de parada: deben observarse velocidad o inmovilidad mediante
una fuente comprobada. La pérdida de la conexión o del proceso supervisor exige una
parada local independiente y límites temporales en el Jetson; esto está diseñado,
no implementado ni verificado.

## Procedimiento cuando esté disponible el hardware

1. Registrar etiqueta, modelo exacto, Jetson, placa de control, cámara, almacenamiento
   y fotos del cableado. Distinguir las variantes del kit.
2. Identificar baterías, alimentación y método físico de corte según su manual.
   Preparar soporte de ruedas y un recinto controlado.
3. Conectar la red mediante consola local o el procedimiento correspondiente a la
   imagen instalada. Obtener la IP del propio equipo o del inventario DHCP autorizado.
4. Usar `ssh <usuario_verificado>@<ip_obtenida>` si SSH está habilitado. No asumir
   credenciales, claves ni direcciones predeterminadas. Consultar Jupyter solo en la
   red autorizada y con el mecanismo de autenticación realmente configurado.
5. Registrar `uname -a`, `/etc/os-release`, `/etc/nv_tegra_release`, paquetes Python,
   repositorio/commit del driver, servicios, cámara e interfaces de sensores. Copiar
   configuración y calibraciones antes de modificar nada.
6. Comprobar la variante del driver y asignaciones con actuadores deshabilitados.
   Evitar importar un controlador que escriba salidas al inicializarse sin revisión.
7. Ensayar dirección con ruedas elevadas, alimentación y límites revisados. Registrar
   centro, signo y topes reales; no copiar ganancias de un tutorial.
8. Comprobar el método de corte y la respuesta a cero, pérdida de cliente, caída del
   proceso y timeout. Observar la inmovilidad; conservar cualquier incertidumbre.
9. Solo con autorización específica, ensayar movimiento breve a baja potencia en
   recinto despejado. Medir distancia, tiempo, velocidad y parada con fuente externa.
10. Integrar identidad, salud y localización en el contrato existente. No admitir
    objetivos métricos hasta acreditar frame común, incertidumbre y vigencia.
11. Conectar el Rover Agent mediante su puerta de admisión, aprobación humana y
    reserva. Conservar resultados por misión, intento y sesión física.

## Localización interior y cartulinas

| Alternativa | Requisito | Límite |
| --- | --- | --- |
| Marcadores visuales y cámara externa calibrada | Mapa de marcadores, extrínsecos y sincronización | Oclusión y área visible |
| Marcadores observados desde ambos vehículos | Transformaciones al mismo mapa y asociación de identidad | Detectar color no resuelve por sí solo escala o posición |
| Seguimiento SLAM/odometría | Sensores/driver, inicialización y deriva medida | Capacidad no confirmada en el JetRacer recibido |

MVP propuesto: recinto pequeño con marcadores y localización externa compartida,
previa comprobación de visibilidad y precisión. La cartulina aporta clase/color;
la localización aporta coordenadas y su incertidumbre. Hasta disponer de ambas se
mantienen los fixtures identificados como sintéticos. Esta selección es una propuesta
de diseño, no una capacidad física validada.
