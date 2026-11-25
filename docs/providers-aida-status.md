# Proveedores LLM: ollama-local, eetac y aida (25/11/2026)

## Selección

`TFG_LLM_PROVIDER = ollama-local | eetac | aida` (`aida` es alias de `aida-qwen`). La cadena de respaldo solo existe
si se declara en `TFG_LLM_FALLBACK`. Las credenciales se leen de `$VAR` o de `$VAR_FILE` (archivo fuera del
repositorio, chmod 600) y solo viajan en la cabecera `Authorization`; nunca se registran.

| Proveedor | Endpoint | Credencial | Transporte |
|---|---|---|---|
| ollama-local | `http://127.0.0.1:11435` | — | loopback |
| eetac | `http://raonador.upc.edu:4000` | `EETAC_API_KEY(_FILE)` | HTTP solo con `EETAC_ALLOW_HTTP_OVER_VPN=raonador.upc.edu` |
| aida (aida-qwen) | `https://aida-hpc.widening.eu` (`AIDA_BASE_URL`) | `AIDA_TOKEN(_FILE)` | HTTPS |

## Estado de AIDA

- Integración: proveedor OpenAI-compatible existente (`multiagent/models.py`, `providers.py`), alias `aida`,
  sonda de capacidades y comparativa (`multiagent/supervisor/provider_eval.py`), pruebas con mocks
  (`tests/test_supervisor_provider_eval.py`): autenticación, rechazo sin credencial, rechazo por HTTP en claro,
  timeouts, tool calls estructurados o solo texto, contexto desconocido, ausencia del secreto en los registros.
- **Pendiente:** en este equipo no hay `AIDA_TOKEN` ni archivo de credencial. No se ha hecho ninguna inferencia
  real con AIDA. Falta confirmar: URL base exacta, nombre del modelo (`AIDA_QWEN_MODEL`), longitud de contexto y
  soporte de `tools`. AIDA (servicio de modelos) y la máquina de simulación de Roberto se tratan como recursos
  distintos.
- Cuando exista la credencial:
  ```bash
  cd /home/joelm/TFG/Agentic_Drone_Mission_Control_supervisor
  AIDA_TOKEN_FILE=$HOME/.config/tfg/aida_token PYTHONPATH=$PWD ../Agentic_Drone_Mission_Control/.venv/bin/python -m multiagent.supervisor.provider_eval probe --provider aida
  AIDA_TOKEN_FILE=$HOME/.config/tfg/aida_token EETAC_API_KEY_FILE=$HOME/.config/tfg/eetac_api_key EETAC_ALLOW_HTTP_OVER_VPN=raonador.upc.edu PYTHONPATH=$PWD ../Agentic_Drone_Mission_Control/.venv/bin/python -m multiagent.supervisor.provider_eval benchmark --providers ollama-local,eetac,aida --out ~/tfg-supervisor-runs/provider-benchmark-<UTC>
  ```

## Medición real (25/11/2026 16:52 UTC, `~/tfg-supervisor-runs/provider-benchmark-20261125T165216Z`)

Tres casos de interpretación (`agri-3v`, `one-drone`, `rover-only`) con `model_intent`:

| Proveedor | Disponibilidad | Precisión de campos | Latencia mediana | Tokens | Tool calls (sonda) | Contexto |
|---|---|---|---|---|---|---|
| ollama-local (Qwen3-4B) | 3/3 | 1,000 | 1,28 s | 477 | STRUCTURED | 65 536 (perfil) |
| eetac (Qwen3-Coder-30B) | 3/3 | 0,778 | 0,51 s | 431 | ERROR en la petición con `tools` (sin confirmar si el servicio lo rechaza) | no expuesto |
| aida | — | — | — | — | no probado | no expuesto |

Tres casos son una muestra pequeña: indican tendencia, no una evaluación concluyente. La demostración
Hermes → MCP → EETAC acreditada (session-h01) no se ha modificado.
