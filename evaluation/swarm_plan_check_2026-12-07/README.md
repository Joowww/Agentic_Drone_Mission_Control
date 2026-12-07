# Comprobación de los .plan del vuelo SITL del 7/12 frente al DroneLab

Orden: `mission-control plan-check drone_1.plan drone_2.plan --cage 33x72x15 --json`
(planes de ~/tfg-supervisor-runs/out/SUP-20261127T190007Z-6ce40de7ee/plans, hashes en inputs.sha256).
Resultado: NOT_FIT_FOR_REAL_SWARM (ubicación SITL por defecto y huella de 30 m frente a 33 m con margen 3 m).
Análisis: docs/VALIDEZ_PLAN_ENJAMBRE_REAL.md.
