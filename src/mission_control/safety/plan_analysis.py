"""Opt-in advisory analysis of immutable plans. Never grants execution authority."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import time
import uuid

STATUSES = frozenset({'VALIDATED', 'REJECTED', 'TOOL_ERROR', 'TIMEOUT', 'SANDBOX_UNAVAILABLE'})


@dataclass(frozen=True)
class AnalysisConfig:
    enabled: bool = False
    backend: str = 'local'
    timeout_s: float = 2.0
    deployment: object = None

    def __post_init__(self):
        if self.backend not in ('local', 'opensandbox'):
            raise ValueError('unknown analysis backend')
        if not .05 <= self.timeout_s <= 10:
            raise ValueError('analysis timeout outside bounded interval')

    @classmethod
    def from_env(cls, environ):
        if environ.get('TFG_PLAN_ANALYSIS') != '1':
            return cls()
        return cls(enabled=True,
                   backend=environ.get('TFG_PLAN_ANALYSIS_BACKEND', 'local'),
                   timeout_s=float(environ.get('TFG_PLAN_ANALYSIS_TIMEOUT_S', '2')))


def analyze_plan(raw: bytes, *, config: AnalysisConfig, evidence_dir: Path,
                 mission_id: str, vehicle_id: str, run_id: str, constraints=None, tracer=None) -> dict:
    """Preserve the executor response and its integrity hash, with a separate correlation envelope.

    Disabled calls never launch a worker or create evidence. A remote backend without an independently
    accredited deployment reports unavailable; it never falls back silently to the local executor.
    """
    sha = hashlib.sha256(raw).hexdigest()
    common = dict(mission_id=mission_id, vehicle_id=vehicle_id, run_id=run_id, plan_hash=sha,
                  authorized_for_execution=False, advisory=True, backend=config.backend, constraints=constraints or {})
    if not config.enabled:
        return dict(common, status='DISABLED')
    from experiments.agent_sandbox.pilot.contract import request_for
    from experiments.agent_sandbox.pilot.validator import canonical, digest
    from mission_control.tracing.trace import redact
    from datetime import datetime, timezone
    started_utc = datetime.now(timezone.utc).isoformat()
    started = time.perf_counter()
    directory = Path(evidence_dir) / ('analysis-' + uuid.uuid4().hex)
    directory.mkdir(parents=True, mode=0o700)
    request = request_for(raw, mission_id, constraints, config.timeout_s)
    try:
        if config.backend == 'local':
            from experiments.agent_sandbox.pilot.local import LocalExecutor
            result = LocalExecutor(directory / 'workers').run(request)
        else:
            import asyncio
            from experiments.agent_sandbox.pilot.opensandbox_executor import OpenSandboxExecutor
            result = asyncio.run(OpenSandboxExecutor(config.deployment).run(request))
        body = {k: v for k, v in result.items() if k != 'output_hash'}
        if (result.get('status') not in STATUSES or result.get('plan_hash') != sha
                or result.get('authorized_for_execution') is not False
                or result.get('output_hash') != digest(canonical(body))):
            raise ValueError('executor response integrity mismatch')
    except Exception as exc:
        result = dict(status='TOOL_ERROR', errors=[redact(f'{type(exc).__name__}: {exc}')],
                      plan_hash=sha, authorized_for_execution=False)
        result['output_hash'] = digest(canonical(result))
    # Local request holds a copied plan, not credentials or arbitrary file paths.
    (directory / 'input.plan').write_bytes(raw)
    (directory / 'response.json').write_bytes(canonical(result))
    envelope = dict(common, status=result['status'], duration_s=time.perf_counter()-started,
                    input_sha256=sha, response_sha256=digest((directory / 'response.json').read_bytes()),
                    output_hash=result['output_hash'], evidence_dir=str(directory),
                    errors=result.get('errors', []), metrics=result.get('metrics', {}),
                    assessments=(result.get('analysis')or{}).get('assessments'))
    (directory / 'evidence.json').write_bytes(canonical(envelope))
    if tracer is not None:
        with tracer.span('supervisor', 'tool', 'isolated_plan_analysis', inputs=common) as span:
            tracer.output(span, envelope, status=result['status'])
        span['started_utc'] = started_utc
        span['duration_s'] = envelope['duration_s']
    return envelope


def analyze_mission(mission_dir: Path, *, config: AnalysisConfig, run_id: str, tracer=None, constraints_by_vehicle=None) -> list[dict]:
    """Only read manifest-owned bounded files through the existing no-symlink reader."""
    from experiments.agent_sandbox.pilot.local import read_copy
    manifest = json.loads((Path(mission_dir) / 'manifest.json').read_bytes())
    results = []
    for vehicle in manifest['vehicles']:
        raw = read_copy(mission_dir, vehicle['plan']['path'])
        if hashlib.sha256(raw).hexdigest() != vehicle['plan']['sha256']:
            raise ValueError('manifest plan changed')
        results.append(analyze_plan(raw, config=config, evidence_dir=Path(mission_dir)/'analysis',
                                    mission_id=manifest['mission_id'], vehicle_id=vehicle['vehicle_id'],
                                    run_id=run_id, tracer=tracer,
                                    constraints=(constraints_by_vehicle or {}).get(vehicle["vehicle_id"])))
    return results


def registry_constraints(registry: dict, rover_limits=None) -> dict:
    """Translate declared registry limits, never take limits from the plan being checked.

    Declared battery is not measured telemetry. The existing primary validators still enforce all constraints;
    this advisory pilot checks only its documented subset. Round like the existing QGC exporter (3 decimals).
    """
    result = {}
    for v in registry['vehicles']:
        c = v['constraints']
        if v['role'] == 'drone':
            result[v['vehicle_id']] = {'max_speed_mps': round(c['cruise_speed_kmh']/3.6, 3),
                                      'battery_percent': c['battery_percent'],
                                      'completion_policy': {'terminal_commands':[21], 'require_disarm':True}}
        elif rover_limits is not None:
            result[v['vehicle_id']] = {'max_speed_mps': rover_limits.max_speed_mps,
                                      'max_route_m': rover_limits.max_route_length_m}
    return result
