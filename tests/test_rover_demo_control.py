"""Synthetic offline tests only: no Docker, ROS nodes or SITL are started."""
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import math
from types import SimpleNamespace
import pytest

from mission_control.persistence.artifact_store import fingerprint
from ros2_gazebo import rover_demo_control as demo, rover_demo_target as target
from ros2_gazebo import rover_control as control, rover_ros2_adapter as ros
from ros2_gazebo import rover_sitl_trial_policy as policy, rover_ground_executor as ground
from tests.test_rover_control import Clock, observation
from tests.test_rover_navigation import BIND


@pytest.fixture
def live(monkeypatch,tmp_path):
    # Control mechanics with the passive policy explicitly promoted; the shipped closed state is tested separately.
    monkeypatch.setattr(target.life,'PASSIVE_SCOPE_POLICY_ENABLED',True)
    process={'pid':42,'boot_id':'synthetic-boot'}
    before={'engine_id':'engine','container_id':'a'*64,'image_id':target.IMAGE,
        'name':'/'+target.NAME,'created_at':'2026-11-24T10:00:00Z',
        'state':{'Status':'exited','Running':False,'Paused':False,'Restarting':False,'Dead':False,'Pid':0,'StartedAt':'2026-11-24T10:00:00Z'},'container_boot_id':None}
    identity=deepcopy(before);identity['state']={'Status':'running','Running':True,'Paused':False,'Restarting':False,'Dead':False,'Pid':50,'StartedAt':'2026-11-24T10:01:00Z'}
    identity['container_boot_id']='synthetic-boot'
    scope={'action':'start','target':target.NAME,'owner_id':'test-session','operator_id':'joelm',
        'host_boot_id':'synthetic-boot','issued_monotonic':90.,
        'expires_at_utc':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),
        'snapshot':{'identity':before,'binding':{'sources':'synthetic'}},'control_contract':deepcopy(demo.CONTRACT)}
    guard={'kind':'SIMULATION_LIFECYCLE','target':target.NAME,'owner_id':'test-session','action':'start',
        'state':'EXECUTING','profile':'rover_only','scope':scope,'process':process,'started_monotonic':95.,'runtime_identity':identity}
    monkeypatch.setattr(target.life.locks,'LOCK_ROOT',tmp_path/'locks')
    monkeypatch.setattr(target.life.locks,'infrastructure_restriction',lambda:guard)
    monkeypatch.setattr(target.life.locks,'restriction',lambda v=None:None if v else guard)
    monkeypatch.setattr(target.life.locks,'sequence_restriction',lambda:None)
    monkeypatch.setattr(target.life.locks,'process_identity',lambda:process)
    monkeypatch.setattr(target,'files',lambda:{'sources':'synthetic'})
    monkeypatch.setattr(target,'metadata',lambda:identity)
    monkeypatch.setattr(demo.time,'monotonic',lambda:100.)
    return scope,identity,guard


def test_only_current_demo_and_exact_generation_allowed(live):
    scope,identity,guard=live
    assert demo.validate_live(scope,identity)==guard


@pytest.mark.parametrize('bad',['target','owner','closed','process','expired','generation','image','boot','sources','conflicting'])
def test_foreign_closed_or_changed_reservations_rejected(live,monkeypatch,bad):
    scope,identity,guard=live
    if bad=='target':guard['target']='other-container'
    elif bad=='owner':guard['owner_id']='old-session'
    elif bad=='closed':guard['state']='FINISHED'
    elif bad=='process':guard['process']={'pid':43,'boot_id':'synthetic-boot'}
    elif bad=='expired':guard['started_monotonic']=-201.
    elif bad=='generation':identity['state']['StartedAt']=scope['snapshot']['identity']['state']['StartedAt']
    elif bad=='image':identity['image_id']='sha256:'+'b'*64
    elif bad=='boot':scope['host_boot_id']='wrong'
    elif bad=='sources':monkeypatch.setattr(target,'files',lambda:{'sources':'changed'})
    else:monkeypatch.setattr(target.life.locks,'restriction',lambda v=None:{'owner_id':'foreign'})
    with pytest.raises(control.RoverControlError):demo.validate_live(scope,identity)


@pytest.mark.parametrize('role',['policy','motion','stop','restore'])
def test_each_declaration_is_independently_required(live,role):
    scope,identity,_=live;supplied=demo.declarations(scope);supplied.pop(role)
    with pytest.raises(control.RoverControlError):
        with demo.temporary_policy(scope,identity,supplied):pytest.fail('must not enable')
    assert demo._ACTIVE.get() is None


@pytest.mark.parametrize('interrupt',[False,True])
def test_scoped_policy_restores_without_writing_flags_and_cannot_replay(live,interrupt):
    scope,identity,_=live
    assert policy.SITL_TRIAL_POLICY_ENABLED is False and ground.OPERATIONAL_ROVER_ENABLED is False
    with pytest.raises(RuntimeError) if interrupt else nullcontext():
        with demo.temporary_policy(scope,identity,demo.declarations(scope)):
            assert demo.motion_allowed()
            assert policy.SITL_TRIAL_POLICY_ENABLED is False
            if interrupt:raise RuntimeError('synthetic failure')
    assert demo._ACTIVE.get() is None and not demo.motion_allowed()
    assert policy.SITL_TRIAL_POLICY_ENABLED is False and ground.OPERATIONAL_ROVER_ENABLED is False
    with pytest.raises(FileExistsError):
        with demo.temporary_policy(scope,identity,demo.declarations(scope)):pass


def test_original_consumer_does_not_borrow_demo_authority(live,monkeypatch):
    scope,identity,_=live;session=object()
    def original(interface):raise control.RoverControlError('original policy still closed')
    monkeypatch.setattr(ros,'assert_execution_authority',original)
    with demo.temporary_policy(scope,identity,demo.declarations(scope)) as context:
        context['session']=session
        with pytest.raises(control.RoverControlError,match='original policy'):
            ros.Ros2RoverAdapter(object())._authority()
        assert ros.Ros2RoverAdapter(session)._authority() is None


@pytest.mark.parametrize('angle',[0.,math.pi/2,math.pi,-math.pi/2,.713])
def test_goal_uses_measured_orientation(angle):
    obs=observation(Clock(),1,position_m=(2.,-3.,0.),orientation_xyzw=(0.,0.,math.sin(angle/2),math.cos(angle/2)))
    goal=demo.goal_from_observation(obs)
    assert goal.x_m==pytest.approx(2.+math.cos(angle))
    assert goal.y_m==pytest.approx(-3.+math.sin(angle))
    assert goal.tolerance_m==.15 and goal.dwell_s==3.


@pytest.mark.parametrize('position,speed',[((0.,.151,0.),0.),((1.501,0.,0.),0.),((0.,0.,0.),.101)])
def test_envelope_rejects_lateral_distance_and_measured_speed(position,speed):
    clock=Clock();anchor=observation(clock,1)
    with pytest.raises(control.RoverControlError):
        demo.Envelope(anchor).check(observation(clock,2,position_m=position,linear_mps=(speed,0.,0.)))


class SyntheticAdapter:
    def __init__(self,failure=None):
        self.clock=Clock();self.x=self.y=self.v=0.;self.mode=0;self.armed=False
        self.commands=[];self.closed=False;self.i=0;self.failure=failure;self.failed=False;self.session=self
        self.clock.sleep=self.sleep
    def sleep(self,dt):
        self.x+=self.v*dt;self.clock.now+=dt
    def probe(self,**kw):return {}
    def observe(self,**kw):
        self.sleep(.2);self.i+=1
        changes={}
        if self.v>0 and self.failure and not self.failed:
            self.failed=True
            if self.failure=='stale':changes['motion_received_monotonic_s']=self.clock.now-10
            if self.failure=='telemetry':changes['received_monotonic_s']=self.clock.now-10
            if self.failure=='distance':self.x=1.6
        return observation(self.clock,self.i,position_m=(self.x,self.y,0.),mode=self.mode,armed=self.armed,
            linear_mps=(self.v,0.,0.),observation_provenance_sha256=fingerprint(__import__('dataclasses').asdict(BIND)),
            pose_covariance=(0.,)*36,twist_covariance=(0.,)*36,**changes)
    current=observe
    def exchange(self,command,**kw):
        self.commands.append(command);p=command['payload']
        if command['endpoint']==ros.MODE:
            self.mode=p['mode'];self.v=0.;return control.Reply(True,0,{'status':True,'curr_mode':self.mode})
        if command['endpoint']==ros.DISARM:
            self.armed=p['arm'];return control.Reply(True,0,{'result':True})
        self.v=p['twist']['linear']['x'];assert self.v<=.10
        return control.Reply(True,0)
    def close(self):self.closed=True


@pytest.mark.parametrize('failure',[None,'stale','telemetry','distance'])
def test_existing_core_moves_only_synthetic_model_then_stops_and_disarms(failure):
    adapter=SyntheticAdapter(failure);context={'phase':'PREPARING'}
    result=demo._consume(context,BIND,lambda journal:adapter)
    assert adapter.closed and adapter.mode==4 and adapter.armed is False
    assert any(c['endpoint']==ros.DISARM and c['payload']['arm'] for c in adapter.commands)
    assert adapter.commands[-1]=={'kind':'service','endpoint':ros.DISARM,'type':'ardupilot_msgs/srv/ArmMotors','payload':{'arm':False}}
    if failure is None:
        assert result['movement_success'],result
        assert .85<=result['net_displacement_m']<=1.15
        assert result['samples'][-1]['speed_mps']==0.
        assert result['stopped_dwell_s']>=3.
        assert result['samples'][-1]['received_monotonic_s']-result['samples'][-2]['received_monotonic_s']>0
    else:assert not result['movement_success']


def test_policy_closed_prevents_private_worker_spawn(monkeypatch):
    from ros2_gazebo.rover_pipe_session import demo_adapter_factory
    def forbidden(*a,**k):pytest.fail('no worker may spawn')
    factory=demo_adapter_factory({}, {'container_id':'a'*64}, {}, {}, demo.LIMITS,popen=forbidden)
    with pytest.raises(control.RoverControlError):factory(lambda event:None)


def test_passive_scope_cannot_be_promoted_or_authorize_other_target(live):
    scope,_,_=live
    other=deepcopy(scope);other['target']='not-allowed'
    with pytest.raises(control.RoverControlError):demo.declarations(other)
    other=deepcopy(scope);other.pop('control_contract')
    with pytest.raises(control.RoverControlError):demo.declarations(other)


def test_authority_never_spills_into_original_or_other_transports(live,monkeypatch):
    scope,identity,_=live
    def denied(*args):raise control.RoverControlError('original authority still required')
    monkeypatch.setattr(ros,'assert_execution_authority',denied)
    own=object();other=object()
    with demo.temporary_policy(scope,identity,demo.declarations(scope)) as ctx:
        ctx['session']=own
        ros.Ros2RoverAdapter(own)._authority()
        with pytest.raises(control.RoverControlError):ros.Ros2RoverAdapter(other)._authority()
        assert policy.demo_trial_enabled(scope)
        assert not policy.demo_trial_enabled({**scope,'owner_id':'another'})
    assert not policy.demo_trial_enabled(scope)


def test_live_reservation_loss_revokes_commands_immediately(live):
    scope,identity,guard=live
    with demo.temporary_policy(scope,identity,demo.declarations(scope)):
        guard['state']='FINISHED'
        with pytest.raises(control.RoverControlError):demo.motion_allowed()
    assert not policy.demo_trial_enabled(scope) and demo._ACTIVE.get() is None


def test_old_original_policy_evaluator_still_refuses_disabled_policy():
    scope=policy.trial_scope(environment_execution={},host_boot_id='b',lifecycle_id='l',profile='rover_only',
        mission_sha256='a'*64,goal_sha256='b'*64,binding_evidence_sha256='c'*64)
    current={k:scope[k] for k in ['environment_execution','host_boot_id','lifecycle_id','profile','binding_evidence_sha256']}
    result=policy.evaluate(scope,policy.expected_authorization(scope),current)
    assert 'SITL_TRIAL_POLICY_DISABLED' in result['reasons']


def test_demo_collectors_reject_closed_or_other_session_without_queries(live):
    scope,identity,guard=live
    guard['state']='FINISHED'
    with pytest.raises(control.RoverControlError):demo.read_execution(scope['owner_id'])
    with pytest.raises(control.RoverControlError):demo.read_execution('another-session')


def test_metric_reader_cannot_launder_a_fake_finished_start(live):
    from ros2_gazebo.rover_sim_metrics import _active_profile
    scope,identity,guard=live
    fake={**guard,'state':'FINISHED'}
    with pytest.raises((RuntimeError,ValueError,control.RoverControlError)):
        _active_profile(scope['owner_id'],'rover_01',lambda owner:fake)


def test_passive_start_rejects_control_bundle_before_docker(monkeypatch):
    import time
    scope={'schema':'tfg.rover-demo-lifecycle/1','action':'start','target':target.NAME,'operator_id':'joelm',
        'movement_authorized':False,'max_duration_s':300,'host_boot_id':'b',
        'issued_monotonic':time.monotonic(),'expires_at_utc':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()}
    monkeypatch.setattr(target.life.locks,'process_identity',lambda:{'boot_id':'b'})
    with pytest.raises(target.life.locks.VehicleBusy,match='Passive START'):
        target.execute('start',scope,target.authorization(scope),trial={})


@pytest.mark.parametrize('yaw',[0.,math.pi/2,math.pi,-math.pi/2,math.pi/4,-2.4])
def test_goal_is_one_metre_from_measured_orientation(yaw):
    obs=observation(Clock(),1,position_m=(2.,-3.,0.),orientation_xyzw=(0.,0.,math.sin(yaw/2),math.cos(yaw/2)))
    goal=demo.goal_from_observation(obs)
    assert goal.x_m==pytest.approx(2.+math.cos(yaw))
    assert goal.y_m==pytest.approx(-3.+math.sin(yaw))
    assert goal.tolerance_m==.15 and demo.LIMITS.max_forward_mps==.1


@pytest.mark.parametrize('change',[{'position_m':(0.,.151,0.)},{'position_m':(1.501,0.,0.)},
    {'linear_mps':(.101,0.,0.)}])
def test_hard_lateral_absolute_and_speed_limits(change):
    anchor=observation(Clock(),1)
    with pytest.raises(control.RoverControlError):demo.Envelope(anchor).check(replace(anchor,**change))


@pytest.mark.parametrize('failure',['mode','arm','disarm'])
def test_state_transition_failure_aborts_without_success(failure):
    adapter=SyntheticAdapter()
    original=adapter.exchange
    def exchange(command,**kw):
        if command['endpoint']==ros.MODE and command['payload']['mode']==15 and failure=='mode':
            adapter.commands.append(command)
            return control.Reply(True,0,{'status':False,'curr_mode':0})
        if command['endpoint']==ros.DISARM and command['payload']['arm']==(failure=='arm') and failure in ('arm','disarm'):
            adapter.commands.append(command)
            return control.Reply(True,0,{'result':False})
        return original(command,**kw)
    adapter.exchange=exchange
    result=demo._consume({'phase':'PREPARING'},BIND,lambda journal:adapter)
    assert not result['movement_success'] and adapter.closed and adapter.mode==4
    if failure in ('mode','arm'):
        assert not any(c['endpoint']==ros.VELOCITY and c['payload']['twist']['linear']['x']>0 for c in adapter.commands)
    else:assert adapter.armed # rejection must never be reported as a verified disarm


def test_real_identity_shape_allows_only_rover_metrics(live):
    from ros2_gazebo.rover_sim_metrics import _active_profile
    scope,identity,guard=live
    assert _active_profile(scope['owner_id'],'rover_01',lambda owner:guard)=='rover_only'
    with pytest.raises(RuntimeError):_active_profile(scope['owner_id'],'drone_01',lambda owner:guard)


class ArduRoverRealisticAdapter(SyntheticAdapter):
    """Status.flying == armed (Rover.cpp set_likely_flying), 1 m/s^2 velocity tracking, only moves armed+GUIDED.
    Regression 25/11 2df9d3b1: the synthetic model never set flying, so the armed-state abort went unnoticed."""
    def __init__(self,period):
        super().__init__();self.target_v=0.;self.period=period
    def sleep(self,dt):
        steps=max(1,int(dt/.01))
        for _ in range(steps):
            goal=self.target_v if (self.armed and self.mode==15) else 0.
            self.v+=max(-.01,min(.01,goal-self.v));self.x+=self.v*(dt/steps);self.clock.now+=dt/steps
    def observe(self,**kw):
        self.sleep(self.period);self.i+=1
        return observation(self.clock,self.i,position_m=(self.x,self.y,0.),mode=self.mode,armed=self.armed,
            flying=self.armed,linear_mps=(self.v,0.,0.),
            observation_provenance_sha256=fingerprint(__import__('dataclasses').asdict(BIND)),
            pose_covariance=(0.,)*36,twist_covariance=(0.,)*36)
    current=observe
    def exchange(self,command,**kw):
        self.commands.append(command);p=command['payload']
        if command['endpoint']==ros.MODE:
            self.mode=p['mode'];return control.Reply(True,0,{'status':True,'curr_mode':self.mode})
        if command['endpoint']==ros.DISARM:
            self.armed=p['arm'];return control.Reply(True,0,{'result':True})
        self.target_v=p['twist']['linear']['x'];assert self.target_v<=.10
        return control.Reply(True,0)


@pytest.mark.parametrize('period',[.77,1.0,1.4])
def test_one_metre_with_realistic_ardurover_flying_semantics(period):
    adapter=ArduRoverRealisticAdapter(period)
    result=demo._consume({'phase':'PREPARING'},BIND,lambda journal:adapter)
    assert result['movement_success'],result.get('error')
    assert .85<=result['net_displacement_m']<=1.15 and result['stopped_dwell_s']>=3.
    assert result['finalization']['status']=='DISARMED_STATIONARY_OBSERVED' and adapter.armed is False and adapter.mode==4


class FlyingLagAdapter(ArduRoverRealisticAdapter):
    """Real 929e12f7 pattern: after DISARM, Status says armed=False but flying=True for two samples."""
    def __init__(self,period,lag=2):
        super().__init__(period);self.lag_left=None;self.lag=lag
    def observe(self,**kw):
        obs=super().observe(**kw)
        if self.lag_left:
            self.lag_left-=1
            return __import__('dataclasses').replace(obs,flying=True)
        return obs
    def exchange(self,command,**kw):
        reply=super().exchange(command,**kw)
        if command['endpoint']==ros.DISARM and command['payload']['arm'] is False:self.lag_left=self.lag
        return reply


@pytest.mark.parametrize('lag',[1,2,3])
def test_disarm_confirmed_after_real_flying_lag(lag):
    adapter=FlyingLagAdapter(.77,lag)
    result=demo._consume({'phase':'PREPARING'},BIND,lambda journal:adapter)
    assert result['movement_success'],(result.get('error'),result['finalization'].get('error_evidence'))
    assert result['finalization']['status']=='DISARMED_STATIONARY_OBSERVED'
