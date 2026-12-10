"""Operator entry for the demo GUID_TIMEOUT START (prepare / run). Added 25/11/2026.

prepare-parameter  read-only: rover_demo_target.prepare('start', diagnostic=True, parameter_trial=True), writes
                   <out>/request.json and prints the THREE independent declarations the operator must grant.
inspect-close / close-unconfirmed  release a demo lease left UNCONFIRMED after a verified stop
                   (separate grant AUTHORIZE_ROVER_DEMO_CLOSE_UNCONFIRMED).
run-parameter      consumes them through ros2_gazebo.simulation_lifecycle.run_lifecycle (the only protected route) with
                   ros2_gazebo.rover_demo_inputs.parameter_inputs as prepare_inputs. Never ARM, mode or velocity.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def prepare_parameter(out: Path, operator='joelm'):
    from ros2_gazebo import rover_demo_target as target
    from ros2_gazebo.rover_guid_timeout import declarations
    out.mkdir(parents=True, exist_ok=False)
    prepared = target.prepare('start', operator, diagnostic=True, parameter_trial=True)
    grants = declarations(prepared['scope'])
    (out / 'request.json').write_text(json.dumps(prepared, indent=2) + '\n')
    (out / 'required-independent-grants.json').write_text(json.dumps(grants, indent=2) + '\n')
    return {'request': str(out / 'request.json'), 'session_id': prepared['scope']['owner_id'],
            'expires_at_utc': prepared['scope']['expires_at_utc'],
            'start': prepared['required_authorization'], **grants}


def run_parameter(request: Path, start: str, change: str, restore: str):
    from ros2_gazebo import rover_demo_target as target
    from ros2_gazebo import simulation_lifecycle as life
    from ros2_gazebo.rover_demo_inputs import parameter_inputs
    prepared = json.loads(request.read_bytes())
    trial = {'declarations': {'change': change, 'restore': restore}, 'prepare_inputs': parameter_inputs}
    path = request.parent / 'result.json'
    if path.exists():   # checked BEFORE consuming the grant, never after
        raise SystemExit('result.json already exists; refusing to overwrite evidence')
    result = life.run_lifecycle('start', gui=False, profile='rover_only', target_container=target.NAME,
                                demo_scope=prepared['scope'], demo_authorization=start,
                                demo_parameter_trial=trial)
    path.write_text(json.dumps(result, indent=2, default=str) + '\n')
    return result


def prepare_motion(out: Path, operator='joelm', route_plan: Path | None = None):
    """Combined one-metre START: control contract + GUID_TIMEOUT held at 2 + diagnostic monitor (socket admission)."""
    from ros2_gazebo import rover_demo_target as target
    from ros2_gazebo.rover_guid_timeout import declarations as guid
    from ros2_gazebo.rover_demo_control import declarations as control
    out.mkdir(parents=True, exist_ok=False)
    plan_bytes = route_plan.read_bytes() if route_plan else None
    prepared = target.prepare('start', operator, control_trial=True, diagnostic=True, parameter_trial=True,
                              route_plan=plan_bytes)
    if route_plan:
        (out / 'route.plan').write_bytes(plan_bytes)   # the exact bytes bound by plan_sha256
    grants = {**control(prepared['scope']), **{'guid_' + k: v for k, v in guid(prepared['scope']).items()}}
    (out / 'request.json').write_text(json.dumps(prepared, indent=2) + '\n')
    (out / 'required-independent-grants.json').write_text(json.dumps(grants, indent=2) + '\n')
    return {'request': str(out / 'request.json'), 'session_id': prepared['scope']['owner_id'],
            'expires_at_utc': prepared['scope']['expires_at_utc'], 'start': prepared['required_authorization'], **grants}


def run_motion(request: Path, start: str, grants: dict):
    from ros2_gazebo import rover_demo_target as target
    from ros2_gazebo import simulation_lifecycle as life
    from ros2_gazebo.rover_demo_inputs import motion_trial
    prepared = json.loads(request.read_bytes())
    trial = {'declarations': {k: grants[k] for k in ('policy', 'motion', 'stop', 'restore')},
             'parameter_declarations': {'change': grants['guid_change'], 'restore': grants['guid_restore']},
             'prepare_inputs': motion_trial}
    path = request.parent / 'result.json'
    if path.exists():
        raise SystemExit('result.json already exists; refusing to overwrite evidence')
    result = life.run_lifecycle('start', gui=False, profile='rover_only', target_container=target.NAME,
                                demo_scope=prepared['scope'], demo_authorization=start, demo_trial=trial)
    path.write_text(json.dumps(result, indent=2, default=str) + '\n')
    return result


def prepare_restore(out: Path, operator='joelm'):
    from ros2_gazebo import rover_demo_target as target
    from ros2_gazebo.rover_guid_timeout import declarations
    out.mkdir(parents=True, exist_ok=False)
    prepared = target.prepare('start', operator, diagnostic=True, restore_trial=True)
    grants = declarations(prepared['scope'])
    (out / 'request.json').write_text(json.dumps(prepared, indent=2) + '\n')
    (out / 'required-independent-grants.json').write_text(json.dumps(grants, indent=2) + '\n')
    return {'request': str(out / 'request.json'), 'session_id': prepared['scope']['owner_id'],
            'expires_at_utc': prepared['scope']['expires_at_utc'], 'start': prepared['required_authorization'], **grants}


def run_restore(request: Path, start: str, restore: str):
    from ros2_gazebo import rover_demo_target as target
    from ros2_gazebo import simulation_lifecycle as life
    from ros2_gazebo.rover_demo_inputs import restore_inputs
    prepared = json.loads(request.read_bytes())
    path = request.parent / 'result.json'
    if path.exists():
        raise SystemExit('result.json already exists; refusing to overwrite evidence')
    result = life.run_lifecycle('start', gui=False, profile='rover_only', target_container=target.NAME,
                                demo_scope=prepared['scope'], demo_authorization=start,
                                demo_parameter_trial={'declarations': {'restore': restore}, 'prepare_inputs': restore_inputs})
    path.write_text(json.dumps(result, indent=2, default=str) + '\n')
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('prepare-parameter'); a.add_argument('--out', required=True, type=Path)
    b = sub.add_parser('run-parameter'); b.add_argument('--request', required=True, type=Path)
    for name in ('start', 'change', 'restore'):
        b.add_argument('--' + name, required=True)
    m = sub.add_parser('prepare-motion'); m.add_argument('--out', required=True, type=Path)
    m.add_argument('--route-plan', type=Path, default=None)
    r = sub.add_parser('run-motion'); r.add_argument('--request', required=True, type=Path)
    for name in ('start', 'policy', 'motion', 'stop', 'restore', 'guid-change', 'guid-restore'):
        r.add_argument('--' + name, required=True)
    pr = sub.add_parser('prepare-restore'); pr.add_argument('--out', required=True, type=Path)
    rr = sub.add_parser('run-restore'); rr.add_argument('--request', required=True, type=Path)
    rr.add_argument('--start', required=True); rr.add_argument('--restore', required=True)
    ic = sub.add_parser('inspect-incident'); ic.add_argument('--owner', required=True)
    ci = sub.add_parser('close-incident'); ci.add_argument('--owner', required=True); ci.add_argument('--authorization', required=True)
    c = sub.add_parser('inspect-close'); c.add_argument('--owner', required=True)
    d = sub.add_parser('close-unconfirmed'); d.add_argument('--owner', required=True); d.add_argument('--authorization', required=True)
    args = p.parse_args(argv)
    if args.cmd == 'prepare-restore':
        print(json.dumps(prepare_restore(args.out), indent=2)); return
    if args.cmd == 'run-restore':
        print(json.dumps(run_restore(args.request, args.start, args.restore), indent=2, default=str)); return
    if args.cmd in ('inspect-incident', 'close-incident'):
        from ros2_gazebo import rover_demo_target as target
        out = (target.inspect_incident_close(args.owner) if args.cmd == 'inspect-incident'
               else target.close_incident(args.owner, args.authorization))
        print(json.dumps(out, indent=2, default=str)); return
    if args.cmd in ('inspect-close', 'close-unconfirmed'):
        from ros2_gazebo import rover_demo_target as target
        out = (target.inspect_unconfirmed_close(args.owner) if args.cmd == 'inspect-close'
               else target.close_unconfirmed(args.owner, args.authorization))
        print(json.dumps(out, indent=2, default=str))
        return
    if args.cmd == 'prepare-motion':
        print(json.dumps(prepare_motion(args.out, route_plan=args.route_plan), indent=2)); return
    if args.cmd == 'run-motion':
        grants = {'policy': args.policy, 'motion': args.motion, 'stop': args.stop, 'restore': args.restore,
                  'guid_change': args.guid_change, 'guid_restore': args.guid_restore}
        print(json.dumps(run_motion(args.request, args.start, grants), indent=2, default=str)); return
    if args.cmd == 'prepare-parameter':
        print(json.dumps(prepare_parameter(args.out), indent=2))
    else:
        print(json.dumps(run_parameter(args.request, args.start, args.change, args.restore), indent=2, default=str))


if __name__ == '__main__':
    main()
