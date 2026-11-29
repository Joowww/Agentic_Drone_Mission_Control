# Capturas: retención del plan (`tfg.plan-hold/1`), 29/11/2026

**Origen:** capturas reales del visor (`webapp/static/story.html`), tomadas con Chrome headless y el servidor local de
solo lectura. Muestran los casos sellados de `evaluation/plan_hold_20261129`. No se ha editado ninguna imagen.

**Qué muestra cada vista:** cuatro hechos por separado:
1. intervención recomendada;
2. retención solicitada;
3. retención efectivamente activa;
4. nuevo inicio bloqueado.

| Captura | Caso |
|---|---|
| `01-hold-B-production-no-authentication.png` | B sin autenticación: solicitada sí, activa **no**, bloqueo **no**; creación rechazada (`ATTEMPT_REFUSED`) |
| `02-hold-B-test-authenticator.png` | B con el autenticador **de prueba**: activa; drone_02 bloqueado por la retención, rover por la dependencia; drone_01 completa sin órdenes nuevas |
| `03-hold-tampered-store.png` | registro manipulado: activa no, inicio bloqueado (`PLAN_HOLD_STATE_INVALID`) |
| `04-hold-A-v1-safe.png` | A: sin retención, V1 se ejecuta |
| `05-hold-C-unknown.png` | C: solicitud sin efecto; no se habilita nada |
