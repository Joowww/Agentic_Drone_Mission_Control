"""Narrow demo extension of the existing rover core/pipe; no effects on import.

A live lifecycle lease is borrowed, never released or replaced. No module policy
flag is changed: the temporary SITL grant lives only in the owning call context.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict
from datetime import datetime, timezone
import math
from pathlib import Path
import time

from mission_control.persistence.artifact_store import fingerprint
from ros2_gazebo.rover_control import (NavigationGoal, RoverControlCore, RoverControlError,
                                RoverLimits, projected_ground_heading, unexpected_flying)
from ros2_gazebo import rover_demo_target as target

_ACTIVE = ContextVar('rover_demo_control', default=None)
LIMITS = RoverLimits(max_forward_mps=0.10, max_yaw_rate_rad_s=0.20, max_duration_s=60.,
    call_timeout_s=2., stop_timeout_s=12., observation_max_age_s=1.5,
    stopped_linear_mps=0.02, stopped_angular_rad_s=0.02)
CONTRACT = {'distance_m': 1., 'longitudinal_tolerance_m': .15, 'lateral_abort_m': .15,
    'absolute_abort_m': 1.50, 'stopped_dwell_s': 3., 'limits': asdict(LIMITS),
    'preparation': 'GUIDED_ARM_AFTER_STATIONARY_V1', 'finalization': 'DISARM_AFTER_OBSERVED_STOP_V1',
    'control_timeout_s': 60., 'close_reserve_s': 30., 'simulation_only': True}


def check(ok, reason):
    if not ok:
        raise RoverControlError(reason)


def declarations(scope):
    check(scope.get('action') == 'start' and scope.get('target') == target.NAME
          and scope.get('control_contract') == CONTRACT, 'Exact demo control START scope required')
    prefixes = {'policy': 'AUTHORIZE_ROVER_DEMO_SITL_POLICY',
        'motion': 'AUTHORIZE_ROVER_SITL_TRIAL', 'stop': 'AUTHORIZE_ROVER_DEMO_STOP_DISARM',
        'restore': 'AUTHORIZE_ROVER_DEMO_RESTORE_POLICY'}
    return {role: prefix + ' ' + scope['operator_id'] + ' ' + fingerprint({'role': role, 'start_scope': scope})
            for role, prefix in prefixes.items()}


def validate_declarations(scope, supplied):
    check(supplied == declarations(scope), 'Independent policy, motion, stop and restoration declarations required')


def validate_live(scope, identity, *, now=None):
    """Actual reservation, process, generation and isolation; no historical lookup fallback."""
    now = time.monotonic() if now is None else now
    target.policies()
    check(datetime.now(timezone.utc) < datetime.fromisoformat(scope['expires_at_utc'])
          and 0 <= now-scope['issued_monotonic'] <= target.TTL, 'Demo declarations expired')
    check(target.files() == scope['snapshot']['binding'], 'Demo protected sources/configuration changed')
    check(scope.get('control_contract') == CONTRACT, 'Demo control contract changed')
    guard = target.life.locks.infrastructure_restriction()
    check(isinstance(guard, dict) and guard.get('kind') == 'SIMULATION_LIFECYCLE'
          and guard.get('target') == target.NAME and guard.get('owner_id') == scope.get('owner_id')
          and guard.get('action') == 'start' and guard.get('state') == 'EXECUTING'
          and guard.get('profile') == 'rover_only'
          and guard.get('scope') == scope and guard.get('process') == target.life.locks.process_identity(),
          'Missing, closed, foreign or different-process demo reservation')
    check(all(target.life.locks.restriction(v) is None for v in ('v1', 'v2', 'v3'))
          and target.life.locks.sequence_restriction() is None, 'Conflicting protected reservation')
    check(scope.get('host_boot_id') == target.life.locks.process_identity()['boot_id'], 'Demo host boot changed')
    check(0 <= now - guard.get('started_monotonic', -1) < 300., 'Demo execution deadline expired')
    check(guard.get('runtime_identity') == identity, 'Runtime identity differs from current lease')
    before = scope['snapshot']['identity']
    check(identity['name'] == '/' + target.NAME and identity['image_id'] == target.IMAGE
          and all(before[k] == identity[k] for k in ('engine_id','container_id','image_id','name','created_at'))
          and identity['state']['Running'] is True and identity['state']['Pid'] > 0
          and identity['state']['StartedAt'] != before['state']['StartedAt'], 'Demo identity/generation not authorized')
    check(target.metadata() == identity, 'Demo isolation or running generation changed')
    return guard


# One full validate_live (docker inspect ~0.45 s) is reused for at most this long inside the SAME active grant
# context. Without it a single command ran it three times (adapter, motion_allowed, fence) before being written,
# exhausting the 2 s call budget and the worker's 3 s host-silence watchdog (25/11 7a389c28). 
AUTHORITY_REVALIDATE_S = 1.0


def active_authority(interface='v3'):
    current = _ACTIVE.get()
    if current is None:
        return False
    check(interface == 'v3', 'Demo cannot authorize aerial or physical controls')
    last = current.get('validated_monotonic')
    if last is None or not 0 <= time.monotonic() - last <= AUTHORITY_REVALIDATE_S:
        current['validated_monotonic'] = None
        validate_live(current['scope'], current['identity'])
        current['validated_monotonic'] = time.monotonic()
    return True


def session_authority(session):
    current=_ACTIVE.get()
    if current is None or session is not current.get('session'):
        return False
    return active_authority()


def phase_authority(phase, session=None):
    if session is None or not session_authority(session):
        return False
    check(_ACTIVE.get()['phase'] == phase, 'Demo command outside authorized control phase')
    return True


def motion_allowed():
    if not active_authority():
        return False
    current = _ACTIVE.get()
    guard = target.life.locks.infrastructure_restriction()
    from ros2_gazebo.rover_sitl_trial_policy import demo_trial_enabled
    return (demo_trial_enabled(current['scope']) and current['enabled'] and current['phase'] in ('PREPARING', 'RUNNING')
            and time.monotonic()-guard['started_monotonic'] < 225.)


@contextmanager
def temporary_policy(scope, identity, supplied):
    """Single-use owning call only. Exception/process exit cannot leave a global flag enabled."""
    check(_ACTIVE.get() is None, 'Nested demo policy grant forbidden')
    validate_declarations(scope, supplied)
    guard = validate_live(scope, identity)
    # Exclusive durable consumption under the already held lifecycle mutexes.
    path = target.life.locks.LOCK_ROOT.parent/'simulation_lifecycle'/scope['owner_id']/'motion-intent.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x') as stream:
        import json, os
        json.dump({'scope_sha256': fingerprint(scope), 'declarations': supplied}, stream)
        stream.flush(); os.fsync(stream.fileno())
    context = {'scope': scope, 'identity': identity, 'phase': 'PREPARING', 'enabled': True}
    token = _ACTIVE.set(context)
    from ros2_gazebo.rover_sitl_trial_policy import demo_trial_grant
    try:
        with demo_trial_grant(scope,identity,supplied):
            yield context
    finally:
        context['enabled'] = False
        _ACTIVE.reset(token)
        target.policies()


def goal_from_observation(obs):
    heading = projected_ground_heading(obs.orientation_xyzw)['heading_rad']
    x, y = obs.position_m[:2]
    return NavigationGoal(x_m=x + math.cos(heading), y_m=y + math.sin(heading), yaw_rad=heading,
        frame='odom', unit='m', transform='IDENTITY_SAME_ACCREDITED_FRAME', tolerance_m=.15,
        yaw_tolerance_rad=.15, dwell_s=3., command_hz=2., timeout_s=60., no_progress_s=15.,
        progress_m=.02, progress_rad=.02, max_samples=256)


class Envelope:
    def __init__(self, anchor, heading=None):
        # heading=None: the one-metre trial (facing direction). A route leg passes the bearing from its ACTUAL
        # start to its waypoint, so lateral/absolute limits stay the approved ones, measured per leg.
        self.anchor = anchor
        self.heading = projected_ground_heading(anchor.orientation_xyzw)['heading_rad'] if heading is None else heading
        self.samples = []
        self.path_m = 0.

    def check(self, obs):
        x, y = obs.position_m[:2]
        dx, dy = x-self.anchor.position_m[0], y-self.anchor.position_m[1]
        c, s = math.cos(self.heading), math.sin(self.heading)
        along, lateral = c*dx+s*dy, -s*dx+c*dy
        speed = math.sqrt(sum(v*v for v in obs.linear_mps))
        check(all(math.isfinite(v) for v in (x,y,along,lateral,speed)), 'Invalid demo odometry')
        check(abs(lateral) <= .15 and math.hypot(dx,dy) <= 1.5, 'Demo lateral/distance limit')
        check(speed <= .10 + 1e-9, 'Demo measured speed limit; no automatic escalation')
        if self.samples:
            previous=self.samples[-1]
            self.path_m += math.hypot(x-previous['x'],y-previous['y'])
        row={'x':x,'y':y,'along_m':along,'lateral_m':lateral,'speed_mps':speed,
             'received_monotonic_s':obs.motion_received_monotonic_s}
        self.samples.append(row)
        return row


def run(scope, identity, supplied, *, binding_evidence, metrics, autopilot_failsafe):
    """Called only within the new protected START, never on an old/closed reservation.

    Current measured binding/cadence/autopilot facts are mandatory. The existing
    pipe adapter is the default backend; tests supply an offline adapter.
    """
    from ros2_gazebo import rover_first_navigation as nav, rover_autopilot_failsafe as failsafe
    from ros2_gazebo.rover_motion_binding import require_current
    from ros2_gazebo.reconciliation_environment import active_execution_identity
    environment = active_execution_identity({**identity, 'status':'ACTIVE'}, identity['container_boot_id'])
    boot = scope['host_boot_id']; owner = scope['owner_id']
    validate_live(scope, identity)
    validate_declarations(scope, supplied)
    binding = require_current(binding_evidence, lifecycle_id=owner, environment_execution=environment, host_boot_id=boot)
    window=binding_evidence.get('freshness',{}).get('host_window',{})
    started=window.get('started_monotonic_ns')
    check(type(started) is int and 0<=time.monotonic_ns()-started<=60*10**9,
          'Demo motion binding is stale or lacks its real acquisition window')
    cadence=nav.cadence_from_metrics(metrics,lifecycle_id=owner,environment_execution=environment,host_boot_id=boot)
    check(cadence.get('source') == 'ros2_gazebo.rover_sim_metrics', 'Measured current cadence required')
    check(cadence.get('lifecycle_id') == owner and cadence.get('container_id') == identity['container_id'],
          'Cadence belongs to another demo execution')
    timing = nav.control_timing(cadence, lifecycle_id=owner, limits=LIMITS,
        goal={**nav.GOAL_PARAMETERS,'tolerance_m':.15,'dwell_s':3.,'timeout_s':60.,'progress_m':.02}, forward_m=1.)
    check(timing['status']=='VIABLE' and timing['limits'].max_forward_mps<=.10,
          'Measured control timing is not viable for the one-metre contract')
    if 'route_contract' in scope:  # the route budget was derived from this minimum RTF
        check(cadence['rtf']>=scope['route_contract']['min_rtf'],'Measured RTF below the route budget assumption')
    assessment=failsafe.assess(autopilot_failsafe, limits=asdict(LIMITS),
        goal={'tolerance_m':.15}, forward_m=1., max_distance_m=1.5, worker_watchdog_s=3.,
        timing=timing, lifecycle_id=owner, environment_execution=environment, host_boot_id=boot)
    check(assessment['status']=='VERIFIED_WITHIN_ENVELOPE',
          'Independent autopilot stop not verified: '+','.join(assessment['reasons']))
    from ros2_gazebo.rover_pipe_session import demo_adapter_factory
    adapter_factory=demo_adapter_factory(scope,identity,binding_evidence,environment,LIMITS)
    with temporary_policy(scope,identity,supplied) as context:
        if 'route_contract' in scope:
            report=_consume_route(context, binding, adapter_factory, scope['route_contract'])
        else:
            report=_consume(context, binding, adapter_factory)
    report['policies_restored']=[True,False,False]
    return report


def _consume(context, binding, adapter_factory):
    from ros2_gazebo.rover_ground_executor import NavigationPreparationSafety
    report={'status':'UNCONFIRMED','movement_success':False}
    adapter=core=None
    try:
        events=[]
        adapter=adapter_factory(events.append)
        report['events']=events
        core=RoverControlCore(LIMITS,adapter=adapter,clock=adapter.clock)
        core.fresh_initial_pair=True  # never validate the cached anchor sample after a new wait (25/11 a646a571)
        adapter.probe(timeout_s=LIMITS.call_timeout_s)
        anchor=core._observe(LIMITS.call_timeout_s)
        core._validate_motion(anchor)
        goal=goal_from_observation(anchor)
        envelope=Envelope(anchor)
        safety=NavigationPreparationSafety(fingerprint(asdict(binding)),'odom',.2)
        prepared=core.prepare_guided_armed(safety=safety,timeout_s=20.)
        report['preparation']=prepared
        check(prepared['status']=='GUIDED_ARMED_STATIONARY_OBSERVED','GUIDED/ARM not confirmed')
        context['phase']='RUNNING'
        report['navigation']=core.navigate(goal,trial_envelope=envelope)
        stop=report['navigation'].get('stop')
        context['phase']='STOPPING'
        check(stop and stop.get('status')=='STATIONARY_OBSERVED','Demo stop not observed')
        started=adapter.clock.monotonic();previous=None;first_receipt=None
        while True:
            check(adapter.clock.monotonic()-started<10.,'Demo stationary dwell deadline')
            obs=core._observe(LIMITS.call_timeout_s);core._validate_motion(obs)
            if previous is not None:core._progress(previous,obs,motion=True)
            check(obs.mode==4 and not unexpected_flying(obs),'Demo HOLD not maintained')
            envelope.check(obs);previous=obs
            if first_receipt is None:first_receipt=obs.motion_received_monotonic_s
            if obs.motion_received_monotonic_s-first_receipt>=3.:break
            adapter.clock.sleep(.1)
        report['stopped_dwell_s']=obs.motion_received_monotonic_s-first_receipt
        context['phase']='FINALIZING'
        report['finalization']=core.finalize_disarmed(stop,timeout_s=10.)
        last=envelope.samples[-1]
        report.update(path_distance_m=envelope.path_m,net_displacement_m=math.hypot(
            last['x']-anchor.position_m[0],last['y']-anchor.position_m[1]),samples=envelope.samples)
        report['movement_success']=(report['navigation'].get('status')=='STOP_OBSERVED'
            and .85<=last['along_m']<=1.15 and abs(last['lateral_m'])<=.15
            and report['finalization']['status']=='DISARMED_STATIONARY_OBSERVED')
        report['status']='CONTROL_COMPLETE_PENDING_PROTECTED_CLOSE' if report['movement_success'] else 'FAILED'
    except Exception as exc:
        report['error']=type(exc).__name__+': '+str(exc)
    finally:
        try:
            if core is not None and report.get('finalization',{}).get('status')!='DISARMED_STATIONARY_OBSERVED':
                context['phase']='STOPPING'
                stop=core.stop(force_zero=True);report['abort_stop']=stop
                if 'finalization' not in report: # never replay a disarm whose result is already known/uncertain
                    context['phase']='FINALIZING'
                    report['abort_disarm']=core.finalize_disarmed(stop,timeout_s=10.)
        except Exception as exc:
            report.update(status='UNCONFIRMED',movement_success=False,stop_error=type(exc).__name__)
        finally:
            if adapter is not None:
                try:adapter.session.close()
                except Exception as exc:report.update(status='UNCONFIRMED',movement_success=False,close_error=type(exc).__name__)
            report['diagnostics']=core.diagnostics if core is not None else []
    return report



def route_goal(waypoint, *, final, timeout_s):
    """One route waypoint as the SAME goal shape as the one-metre goal (tolerances, rate, progress unchanged)."""
    return NavigationGoal(x_m=waypoint['x_m'], y_m=waypoint['y_m'], yaw_rad=waypoint['yaw_rad'],
        frame='odom', unit='m', transform='IDENTITY_SAME_ACCREDITED_FRAME', tolerance_m=.15,
        yaw_tolerance_rad=.15, dwell_s=3. if final else ROUTE_INTERMEDIATE_DWELL_S, command_hz=2.,
        timeout_s=timeout_s, no_progress_s=15., progress_m=.02, progress_rad=.02, max_samples=256)


ROUTE_INTERMEDIATE_DWELL_S = 1.0


def _consume_route(context, binding, adapter_factory, route_contract):
    """Sequential GUIDED goals of a validated .plan route (ros2_gazebo.rover_plan_route). Same core, same stop/HOLD/
    DISARM finalization as the one-metre trial; GUIDED/ARM once; intermediate waypoints are confirmed stationary
    inside tolerance (no HOLD), the final one stops with HOLD. Any failure: stop + verified disarm path."""
    import math
    from ros2_gazebo.rover_ground_executor import NavigationPreparationSafety
    route=route_contract['route'];leg_timeout=route_contract['leg_timeout_s']
    report={'status':'UNCONFIRMED','movement_success':False,'kind':'PLAN_ROUTE_GUIDED_SEQUENCE',
            'plan_sha256':route['plan_sha256'],'route_sha256':route['route_sha256'],'legs':[]}
    adapter=core=None
    try:
        events=[]
        adapter=adapter_factory(events.append)
        report['events']=events
        core=RoverControlCore(LIMITS,adapter=adapter,clock=adapter.clock)
        core.fresh_initial_pair=True
        adapter.probe(timeout_s=LIMITS.call_timeout_s)
        anchor=core._observe(LIMITS.call_timeout_s)
        core._validate_motion(anchor)
        sx,sy=route['start_xy']
        start_error=math.hypot(anchor.position_m[0]-sx,anchor.position_m[1]-sy)
        report['start']={'observed_xy':list(anchor.position_m[:2]),'declared_xy':[sx,sy],'error_m':start_error}
        check(start_error<=.15,'Route start differs from the accredited start pose')
        safety=NavigationPreparationSafety(fingerprint(asdict(binding)),'odom',.2)
        prepared=core.prepare_guided_armed(safety=safety,timeout_s=20.)
        report['preparation']=prepared
        check(prepared['status']=='GUIDED_ARMED_STATIONARY_OBSERVED','GUIDED/ARM not confirmed')
        context['phase']='RUNNING'
        current=anchor;stop=None
        for n,wp in enumerate(route['waypoints']):
            final=bool(wp['final'])
            leg_start=core._observe(LIMITS.call_timeout_s) if n else current
            bearing=math.atan2(wp['y_m']-leg_start.position_m[1],wp['x_m']-leg_start.position_m[0])
            envelope=Envelope(leg_start,heading=bearing)
            nav=core.navigate(route_goal(wp,final=final,timeout_s=leg_timeout),trial_envelope=envelope,hold_at_goal=final)
            last=envelope.samples[-1] if envelope.samples else None
            leg={'leg':n+1,'waypoint':{k:wp[k] for k in ('item_index','x_m','y_m','yaw_rad')},'status':nav['status'],
                 'goal_outcome':nav['goal_outcome'],'error_evidence':nav.get('error_evidence'),
                 'start_xy':list(leg_start.position_m[:2]),'path_m':envelope.path_m,
                 'max_speed_mps':max((s['speed_mps'] for s in envelope.samples),default=None),
                 'max_lateral_m':max((abs(s['lateral_m']) for s in envelope.samples),default=None),
                 'samples':envelope.samples}
            if nav['observation_samples']:
                end=nav['observation_samples'][-1]['position_m']
                leg['arrival_xy']=list(end[:2]);leg['arrival_error_m']=math.hypot(end[0]-wp['x_m'],end[1]-wp['y_m'])
            report['legs'].append(leg)
            expected='STOP_OBSERVED' if final else 'ARRIVED_STATIONARY_GUIDED'
            check(nav['status']==expected,f'Leg {n+1} not confirmed: {nav["status"]}')
            if final:stop=nav.get('stop')
        context['phase']='STOPPING'
        check(stop and stop.get('status')=='STATIONARY_OBSERVED','Route final stop not observed')
        started=adapter.clock.monotonic();previous=None;first_receipt=None
        while True:
            check(adapter.clock.monotonic()-started<10.,'Route stationary dwell deadline')
            obs=core._observe(LIMITS.call_timeout_s);core._validate_motion(obs)
            if previous is not None:core._progress(previous,obs,motion=True)
            check(obs.mode==4 and not unexpected_flying(obs),'Route HOLD not maintained')
            previous=obs
            if first_receipt is None:first_receipt=obs.motion_received_monotonic_s
            if obs.motion_received_monotonic_s-first_receipt>=3.:break
            adapter.clock.sleep(.1)
        report['stopped_dwell_s']=obs.motion_received_monotonic_s-first_receipt
        context['phase']='FINALIZING'
        report['finalization']=core.finalize_disarmed(stop,timeout_s=10.)
        final_wp=route['waypoints'][-1]
        report['final_error_m']=math.hypot(obs.position_m[0]-final_wp['x_m'],obs.position_m[1]-final_wp['y_m'])
        report['path_distance_m']=sum(l['path_m'] for l in report['legs'])
        report['movement_success']=(all(l['status']==('STOP_OBSERVED' if i+1==len(report['legs']) else 'ARRIVED_STATIONARY_GUIDED')
                                        for i,l in enumerate(report['legs'])) and len(report['legs'])==len(route['waypoints'])
                                    and report['final_error_m']<=.15
                                    and report['finalization']['status']=='DISARMED_STATIONARY_OBSERVED')
        report['status']='CONTROL_COMPLETE_PENDING_PROTECTED_CLOSE' if report['movement_success'] else 'FAILED'
    except Exception as exc:
        report['error']=type(exc).__name__+': '+str(exc)
    finally:
        try:
            if core is not None and report.get('finalization',{}).get('status')!='DISARMED_STATIONARY_OBSERVED':
                context['phase']='STOPPING'
                stop=core.stop(force_zero=True);report['abort_stop']=stop
                if 'finalization' not in report:
                    context['phase']='FINALIZING'
                    report['abort_disarm']=core.finalize_disarmed(stop,timeout_s=10.)
        except Exception as exc:
            report.update(status='UNCONFIRMED',movement_success=False,stop_error=type(exc).__name__)
        finally:
            if adapter is not None:
                try:adapter.session.close()
                except Exception as exc:report.update(status='UNCONFIRMED',movement_success=False,close_error=type(exc).__name__)
            report['diagnostics']=core.diagnostics if core is not None else []
    return report


def read_execution(lifecycle_id):
    """Read-only bridge for existing binding/metrics collectors during this START."""
    guard=target.life.locks.infrastructure_restriction()
    check(isinstance(guard,dict) and guard.get('owner_id')==lifecycle_id,
          'Collector has no matching current demo reservation')
    scope=guard.get('scope',{});identity=guard.get('runtime_identity')
    check(isinstance(identity,dict),'Demo runtime identity absent')
    if 'parameter_contract' in scope and 'control_contract' not in scope:
        # Parameter-only START (GUID_TIMEOUT transaction): its own exact lease/expiry/generation fence.
        from ros2_gazebo.rover_guid_timeout import fence
        fence(scope,identity)
    else:
        validate_live(scope,identity)
    from ros2_gazebo.reconciliation_environment import active_execution_identity
    return active_execution_identity({**identity,'status':'ACTIVE'},identity['container_boot_id'])


def collection_fence(lifecycle_id, environment_execution, host_boot_id):
    check(read_execution(lifecycle_id)==environment_execution
          and host_boot_id==environment_execution.get('container_boot_id'),
          'Demo collection identity/start/boot changed')
