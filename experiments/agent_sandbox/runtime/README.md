# Preparación de OpenSandbox en una VM independiente

Estado: preparado y bloqueado; runtime real no ejecutado. No se ha usado el Docker del host del TFG.
La plantilla no arranca servicios ni contiene digests de imagen inventados. `runtime_prepare` enumera las
condiciones pendientes y el smoke exige evidencia explícita antes de contactar al SDK.

## Revisión exacta de requisitos

Se contrastaron archivos primarios de OpenSandbox fijados a
[`7319a38c89355a2bb58916ffd87ac670759b5ba6`](https://github.com/opensandbox-group/OpenSandbox/tree/7319a38c89355a2bb58916ffd87ac670759b5ba6),
no se depende del contenido futuro de `main`. URLs y SHA-256 de cada archivo consultado:
`consolidation/upstream-reference.json`. Las fuentes no se copiaron al repositorio.

Referencias verificadas:

- [Configuración del servidor](https://github.com/opensandbox-group/OpenSandbox/blob/7319a38c89355a2bb58916ffd87ac670759b5ba6/server/configuration.md):
  Docker con política de egress requiere bridge; `secure_access` pertenece al modo Kubernetes/gateway.
- [Esquema de configuración](https://github.com/opensandbox-group/OpenSandbox/blob/7319a38c89355a2bb58916ffd87ac670759b5ba6/server/opensandbox_server/config.py):
  `allowed_host_paths=[]` rechaza montajes de host. El comentario del ejemplo que sugería lo contrario no es
  la autoridad elegida. No se añaden `sandbox_binds` globales.
- [Esquema de recursos](https://github.com/opensandbox-group/OpenSandbox/blob/7319a38c89355a2bb58916ffd87ac670759b5ba6/server/opensandbox_server/api/schema.py):
  `disk` es cuota de la capa escribible de Docker y depende del soporte del almacenamiento.
- [Dependencias del servidor](https://github.com/opensandbox-group/OpenSandbox/blob/7319a38c89355a2bb58916ffd87ac670759b5ba6/server/pyproject.toml):
  Python >=3.10 y dependencias de servidor separadas del SDK. El origen se fija por commit; falta resolver y
  verificar su lock transitivo en la VM. No se afirma que el lock del SDK sea un lock del servidor.

El adaptador se corrigió para `secure_access=False` en este backend Docker y pide CPU=1, memoria=256Mi y
disco=256M. La API de control sigue requiriendo una clave privada de esa VM y escucha en loopback. Esta
corrección de compatibilidad no desactiva la autenticación del servidor ni cambia permisos de vuelo.
Las pruebas actuales son de contrato SDK; no demuestran compatibilidad funcional con un servidor levantado.

## Infraestructura que hay que aprovisionar

Usar una VM Linux desechable que no comparta el daemon, las redes ni los volúmenes del TFG. Propuesta de
capacidad para este experimento: 2 vCPU, 4 GiB RAM y 12 GiB disco. Es una propuesta operativa, no un mínimo
publicado por OpenSandbox. El kernel invitado debe permitir Landlock ABI >=3 y seccomp; comprobarlos dentro
de la imagen final. El worker necesita `/usr/bin/python3` y `libseccomp.so.2`.

Dentro de esa VM:

1. Instalar Docker desde una versión revisada y fijada. Darle socket propio
   `/run/tfg-opensandbox/docker.sock`, data-root y exec-root propios. Registrar UUID de VM, daemon ID,
   almacenamiento y versión; demostrar que no son los del entorno compartido.
2. Prepara una red de gestión aislada. Tras precargar imágenes/dependencias, denegar rutas hacia host del TFG,
   LAN, Internet, ROS 2/DDS, MAVLink y metadatos cloud. Sin passthrough de USB, serie, GPU ni otros dispositivos.
   No compartir `/home`, credenciales, `.ssh`, ROS ni sockets del host. El único socket Docker pertenece al
   plano de control de la VM y nunca se monta en un sandbox.
3. Usar almacenamiento con cuotas de capa escribible verificables (por ejemplo overlay2 sobre XFS con cuotas
   de proyecto correctamente habilitadas). Una petición `disk` aceptada no demuestra que la cuota se aplique:
   medirla con inspección del daemon y una prueba de escritura acotada. Si no se puede medir, seguir bloqueado.
4. Construir la imagen de análisis con base por digest y paquetes fijados. Debe contener Python, libc,
   libseccomp y `/tmp/tfg-analysis` preparado para los archivos del worker. No instalar ROS, clientes MAVLink,
   claves ni herramientas de control físico. Registrar manifiesto de imagen/SBOM y comprobar dependencias.
5. Fijar por digest las imágenes de análisis, execd y egress. Resolver el lock del servidor en un venv privado
   desde el commit indicado, registrar versiones y comprobar el esquema de la plantilla con ese servidor.
   El SDK fijado es 1.2.1; el servidor no se da por validado por tener un SDK compatible en importación.
6. Generar una clave local en la VM con permisos 0600, fuera de Git. Configurar
   `OPENSANDBOX_SERVER_API_KEY`, `DOCKER_HOST=unix:///run/tfg-opensandbox/docker.sock` y
   `SANDBOX_CONFIG_PATH` explícitos en su servicio. No habilitar el arranque sin autenticación.
7. Sustituir los marcadores de imagen de `server.template.toml`. Sus límites son 120 s de vida, 64 PIDs,
   loopback para publicaciones y una franja propia de 100 puertos (39100–39199). Egress denegado por defecto;
   sin host network, privilegios, bind mounts ni exportación OTLP.
8. Conservar las capacidades mínimas que el execd confiable necesita para preparar archivos y cambiar a
   UID/GID 65534. El proceso de análisis se ejecuta como ese usuario y aplica Landlock, seccomp, límites y
   `no_new_privs` antes de leer el plan. No confundir estas restricciones del proceso con aislamiento completo
   de la API execd: la VM y el daemon requieren comprobación independiente.

No hay script que ejecute estos pasos sobre el host compartido. La plantilla de servidor sigue sin ser un
paquete de despliegue acreditado: los digests, el lock transitivo, el soporte de cuotas y las mediciones de
aislamiento están pendientes.

## Evidencias exigidas y pruebas

`deployment.json` relaciona un hash por condición y `evidence_files` apunta a los archivos medidos:
VM independiente, daemon independiente, rutas bloqueadas, inspección de montajes, ausencia de hardware,
egress probado, CPU/memoria/PIDs, cuota de disco, caducidad/limpieza, ausencia de credenciales, imágenes y
lock del servidor. Los hashes verifican contenido, no la veracidad de una declaración; requieren revisión
independiente. `enabled` permanece false hasta superar esa revisión.

Pruebas de infraestructura, antes del smoke del plan:

- Inspeccionar montajes/capacidades/dispositivos, daemon ID y límites efectivos. Crear un canario sin secretos
  en la VM; demostrar que no es legible dentro del proceso restringido.
- Medir denegación con un servicio canario propio y contadores de firewall. ECONNREFUSED sin un servicio no
  prueba aislamiento. No hacer probes hacia puertos reales del TFG o hardware.
- CPU/memoria/disco/PIDs: sobrepasos controlados en contenedores desechables, con límites externos ya
  aplicados y medición desde la VM. Los RLIMIT del worker no prueban la cuota de la capa completa de Docker.
- Verificar timeout, borrado explícito y caducidad de un sandbox abandonado. Si la limpieza falla, detener
  solo los recursos del experimento en la VM y conservar la evidencia; no probar sobre recursos compartidos.

Después, el entrypoint real (no se ejecutó durante esta consolidación) es:

```python
import asyncio
from pathlib import Path
from experiments.agent_sandbox.consolidation.runtime_prepare import smoke

# La clave la proporciona el operador desde el almacén local de esa VM; no se registra en el resultado.
result = asyncio.run(smoke(Path('/ruta/deployment-acreditado.json'),
                          Path('/ruta/evidencia-nueva'), api_key=clave_local_de_la_vm))
```

No acepta factories de prueba ni hace fallback local. Ejecuta un probe real del worker, un plan válido,
rechazo por hash y rechazo de operación de vuelo. Exige `runtime_executed=true` y limpieza confirmada por
cada sandbox para dar PASS. `PROBE_PASSED` es un estado diagnóstico del smoke, no un nuevo estado de
validación de planes ni autorización de ejecución.

El probe comprueba denegaciones reales del proceso: archivos externos/home/dispositivos, creación de
archivos, sockets TCP/UDP/UNIX, fork y exec. Son restricciones del worker. Las mediciones externas de recursos,
red de la VM y ciclo de vida siguen siendo necesarias. Un doble de protocolo siempre informa
`runtime_executed=false`, incluso si se simula un probe satisfactorio.
