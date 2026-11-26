# Despliegue OpenSandbox preparado, no ejecutado

El servidor de ciclo de vida y el daemon Docker son parte de la base de confianza.
`execd` reside en cada sandbox y proporciona comandos, archivos y métricas al SDK.
Docker y Kubernetes son backends del mismo protocolo; las fronteras de aislamiento
dependen del runtime y su configuración. El SDK MCP oficial expone herramientas
amplias de creación, archivos y shell; no se expone al agente en este piloto.
El wrapper del TFG registra únicamente `experimental_analyze_qgc_plan`.

Estado del sprint: SDK Python **1.2.1** instalado y ejercitado mediante modelos reales
y serialización HTTP con transporte de prueba, más pruebas del adaptador con dobles.
**No se ha ejecutado un runtime OpenSandbox.** `tfg-safeflight-sitl` estaba activo en
el daemon compartido. No se descargaron imágenes, construyeron contenedores ni se
reiniciaron servicios. No existe una comparación de latencias local/OpenSandbox real.

## Condiciones antes del smoke real

1. Proporcionar un daemon rootless o una VM/host de pruebas independientes. No usar
   el contexto Docker que contiene la simulación activa. Guardar inventario, versión
   del servidor, imagen y digest, red, configuración y controles efectivos.
2. Proveer una imagen auditada y fijada por digest con Python 3.12 en
   `/usr/bin/python3`, `libseccomp.so.2`, `/bin/sleep` y `nobody:nogroup`. El Dockerfile
   exige esa base; no realiza instalaciones o pulls implícitos. No ha sido construido.
   No es suficiente usar una imagen `latest` o tener éxito con `docker run`.
3. Servidor ligado a loopback y puerto exclusivo (39089 es solo un ejemplo, debe
   comprobarse antes), configuración en el directorio experimental, credencial
   exclusiva si se requiere. No reutilizar `~/.sandbox.toml`, credenciales del TFG,
   namespaces, imágenes o redes del SITL. El servidor necesita controlar su daemon;
   ese socket **no se monta en los sandboxes**.
4. Verificar usuario 65534, capacidades eliminadas, no-new-privileges, sin privilegio,
   PID/IPC separados, sin dispositivos, sin volúmenes de host, rootfs de solo lectura
   y área temporal privada limitada. Limitar el control plane a clientes de confianza.
   La API/SDK no constituye prueba de que esas opciones estén aplicadas: conservar
   inspecciones del backend. `Deployment.isolation_evidence_sha256` es una referencia
   al informe del operador, **no una atestación criptográfica del aislamiento**.
5. Recursos solicitados por el adaptador: 1 CPU, 256 MiB y TTL de 120 s. El worker
   aplica además 128 MiB de espacio virtual, 1 s CPU, límite por archivo de 128 KiB,
   denegación de creación de archivos, sockets y procesos nuevos. Verificar soporte
   Landlock >=3 y seccomp dentro del runtime; si falla, no se analiza el plan.
6. La política del SDK pide denegación por defecto y ninguna regla de egress.
   El modo DNS de OpenSandbox **no bloquea por sí solo conexiones por IP**. Para
   aislamiento general verificar `dns+nft` o un control equivalente del backend,
   incluyendo UDP/DDS, rutas privadas, metadatos y redes del SITL. El worker de este
   piloto añade seccomp para impedir crear cualquier socket, incluso UNIX.
7. Ejecutar dentro del runtime las pruebas negativas equivalentes a las locales y
   documentar resultado, errno, consumo, timeout y destrucción. Primero usar únicamente
   los fixtures sintéticos. No extrapolar los resultados locales a OpenSandbox.
8. Solo después sustituir los marcadores de `profile.example.json`, aportar la huella
   de las verificaciones y cambiar `enabled` a `true`. La activación es explícita;
   ningún cliente MCP puede habilitarla mediante el contenido de un plan.

Desde la raíz del worktree, con el runtime independiente ya verificado:

```sh
P=experiments/agent_sandbox
$P/.venv/bin/python -m experiments.agent_sandbox.pilot.cli smoke-opensandbox \
  --deployment "$P/deployment/profile.private.json"
```

El perfil de ejemplo permanece desactivado y no válido para ejecución accidental.
Añadir los perfiles privados a `runs/`, no versionarlos. La respuesta conserva
`sandbox_id`, métricas disponibles, duración, resultado y huellas. `kill` y `close`
se intentan en `finally`, con límites; un fallo de eliminación devuelve `TOOL_ERROR`
y `cleanup_confirmed=false`. El TTL es recuperación adicional, no prueba de borrado.
La cancelación también intenta destruir el sandbox. Un corte del host o del servidor
puede impedir confirmar la limpieza; el inventario del daemon independiente debe
reconciliar recursos por su id y etiqueta experimental antes de nuevas pruebas.

Fuentes primarias consultadas:
[arquitectura](https://open-sandbox.ai/architecture/),
[SDK Python](https://open-sandbox.ai/sdks/python),
[red](https://open-sandbox.ai/guides/network-security),
[MCP](https://open-sandbox.ai/sdks/mcp),
[configuración del servidor](https://github.com/opensandbox-group/OpenSandbox/blob/48347c8789202b611d2b8a184e6be260160f030f/server/opensandbox_server/config.py).
