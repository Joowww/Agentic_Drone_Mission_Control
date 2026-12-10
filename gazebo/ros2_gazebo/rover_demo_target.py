"""Single isolated demo target adapter for the existing protected lifecycle.
No controls on import. Creation, passive START and STOP use the existing global
mutexes and lifecycle reservation. Movement is never accepted by this adapter.
"""
import hashlib
import json
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID,uuid4

from ros2_gazebo import simulation_lifecycle as life, recovery_environment as prep

NAME='tfg-rover-demo-20261124'
IMAGE='sha256:01826bb6390fa763a03b6cc0e16230f8252dc1fa1f16a1e62109b929d27b2e32'
IMAGE_REFERENCE='tfg-rover-demo-harmonic-deps@sha256:01826bb6390fa763a03b6cc0e16230f8252dc1fa1f16a1e62109b929d27b2e32'
FOLDER=life.locks.PROJECT_ROOT/'gazebo/ros2_gazebo/sim/demo_20261124'
EVIDENCE=Path('/home/joelm/TFG/rover_demo_evidence/20261124')
WORKSPACE=Path('/home/joelm/TFG/ardupilot_ros2_ws')
TTL=3600
ACTIONS={'create','recreate','start','stop'}
BASE_IMAGE=IMAGE  # configuration-only recreation of the current stopped demo


def check(ok,reason):
    if not ok:raise life.locks.VehicleBusy(reason)


def cli(args,timeout=10):
    value=subprocess.run(['docker',*args],capture_output=True,text=True,timeout=timeout,check=False)
    check(value.returncode==0,'Demo Docker operation failed: '+args[0])
    return value.stdout


def policies():
    from ros2_gazebo import rover_sitl_trial_policy as trial,rover_ground_executor as ground
    check((life.PASSIVE_SCOPE_POLICY_ENABLED,trial.SITL_TRIAL_POLICY_ENABLED,
           ground.OPERATIONAL_ROVER_ENABLED)==(True,False,False),'Demo requires unchanged True/False/False policies')


def files():
    proposal=json.loads((FOLDER/'proposal.json').read_bytes())
    check(proposal['name']==NAME and proposal['ros_domain_id']==87,'Wrong demo proposal')
    for name,digest in proposal['artifacts_sha256'].items():
        check(Path(name).name==name,'Unsafe proposal path')
        check(hashlib.sha256((FOLDER/name).read_bytes()).hexdigest()==digest,'Demo artifact changed: '+name)
    for name,digest in proposal.get('image_build',{}).get('artifacts_sha256',{}).items():
        check(Path(name).name==name,'Unsafe image build path')
        check(hashlib.sha256((FOLDER/'image'/name).read_bytes()).hexdigest()==digest,'Image build recipe changed')
    for path,digest in proposal['reused_component_sha256'].items():
        check(Path(path).is_relative_to(WORKSPACE),'Unexpected SDK path')
        check(hashlib.sha256(Path(path).read_bytes()).hexdigest()==digest,'Reused SDK component changed')
    names=('gazebo/ros2_gazebo/rover_demo_target.py','gazebo/ros2_gazebo/simulation_lifecycle.py','gazebo/ros2_gazebo/vehicle_execution_lock.py',
           'gazebo/ros2_gazebo/recovery_environment.py','gazebo/ros2_gazebo/rover_ground_executor.py','gazebo/ros2_gazebo/rover_sitl_trial_policy.py',
           'gazebo/ros2_gazebo/rover_demo_control.py','gazebo/ros2_gazebo/rover_control.py','gazebo/ros2_gazebo/rover_ros2_adapter.py','gazebo/ros2_gazebo/rover_pipe_session.py',
           'gazebo/ros2_gazebo/rover_motion_binding.py','gazebo/ros2_gazebo/rover_sim_metrics.py','gazebo/ros2_gazebo/rover_pipe_worker.py',
           'gazebo/ros2_gazebo/rover_first_navigation.py','gazebo/ros2_gazebo/rover_autopilot_failsafe.py','gazebo/ros2_gazebo/rover_guid_timeout.py',
           'gazebo/ros2_gazebo/rover_demo_inputs.py','gazebo/ros2_gazebo/rover_demo_session.py','gazebo/ros2_gazebo/rover_plan_route.py')
    return {'proposal_sha256':hashlib.sha256((FOLDER/'proposal.json').read_bytes()).hexdigest(),
            'sources':{n:hashlib.sha256((life.locks.PROJECT_ROOT/n).read_bytes()).hexdigest() for n in names}}


def configuration():
    value=json.loads(cli(['compose','-f',str(FOLDER/'compose.yaml'),'config','--format','json']))
    service=value['services']['rover']
    check(set(value['services'])=={'rover'} and service['container_name']==NAME and service['image']==IMAGE_REFERENCE,
          'Unexpected demo service/image')
    check(not service.get('ports') and not service.get('devices') and not service.get('privileged')
          and not service.get('cap_add') and service.get('read_only') is True
          and service.get('restart')=='no' and set(service['cap_drop'])=={'ALL'}
          and service.get('security_opt')==['no-new-privileges:true'],'Demo isolation changed')
    check(set(service['networks'])=={'demo'} and value['networks']['demo']['internal'] is True
          and value['networks']['demo']['name']==NAME,'Demo network changed')
    mounts={(v['target'],v['source'],v.get('read_only',False)) for v in service['volumes']}
    check(mounts=={('/root/ardu_ws',str(WORKSPACE),True),('/demo/config',str(FOLDER),True),
                  ('/evidence',str(EVIDENCE),False)},'Demo mount set changed')
    check(service['environment']['ROS_DOMAIN_ID']=='87' and service['environment']['ROS_LOCALHOST_ONLY']=='1'
          and service['environment']['GZ_PARTITION']==NAME and service['environment']['GZ_IP']=='127.0.0.1',
          'Demo DDS/Gazebo configuration changed')
    check(set(service.get('tmpfs',[]))=={'/tmp:rw,nosuid,nodev,size=512m','/demo/home:rw,nosuid,nodev,size=256m',
          '/tmp/tfg_diagnostic_agents:rw,exec,nosuid,nodev,size=64m,mode=0700'},'Unreviewed demo tmpfs/exec scope')
    check(service['entrypoint']==['/bin/sleep'] and service['command']==['infinity'],'Demo boot must be idle')
    return value


def metadata(expected_image=None):
    values=json.loads(cli(['inspect','--type','container',NAME]))
    check(len(values)==1,'Ambiguous demo container')
    v=values[0];config=v['Config'];host=v['HostConfig'];net=v['NetworkSettings']
    check(v['Name']=='/'+NAME and v['Image']==(expected_image or IMAGE) and isinstance(v.get('Id'),str)
          and len(v['Id'])==64 and all(c in '0123456789abcdef' for c in v['Id']),'Demo identity/image differs')
    check(config.get('Labels',{}).get('com.docker.compose.project')==NAME
          and config.get('Labels',{}).get('com.docker.compose.service')=='rover','Demo labels differ')
    check(host['ReadonlyRootfs'] is True and not host['Privileged'] and not host.get('Devices')
          and not host.get('DeviceRequests') and not host.get('CapAdd') and not host.get('PortBindings')
          and host.get('PidMode','')=='' and host.get('IpcMode')!='host'
          and host['RestartPolicy']['Name']=='no' and set(host['CapDrop'])=={'ALL'}
          and 'no-new-privileges:true' in host['SecurityOpt'],'Live demo isolation differs')
    check(set(net['Networks'])=={NAME} and host['NetworkMode']==NAME,'Demo joined another network')
    network=json.loads(cli(['network','inspect',NAME]))[0]
    check(network['Name']==NAME and network['Internal'] is True and network['Driver']=='bridge','Demo network not internal')
    check(set(network.get('Containers',{}))<={v['Id']},'Foreign endpoint on demo network')
    expected={('/root/ardu_ws',str(WORKSPACE),False),('/demo/config',str(FOLDER),False),('/evidence',str(EVIDENCE),True)}
    check({(m['Destination'],m['Source'],m['RW']) for m in v['Mounts'] if m['Type']=='bind'}==expected,
          'Live demo bind mounts differ')
    check(all(m['Type'] in ('bind','tmpfs') for m in v['Mounts']),'Unexpected live demo mount')
    settings=dict(x.split('=',1) for x in config['Env'])
    check(settings.get('ROS_DOMAIN_ID')=='87' and settings.get('ROS_LOCALHOST_ONLY')=='1'
          and settings.get('GZ_PARTITION')==NAME and settings.get('GZ_IP')=='127.0.0.1','Live domain differs')
    check(v['Path']=='/bin/sleep' and v['Args']==['infinity'],'Unexpected container boot command')
    engine=json.loads(cli(['info','--format','{{json .ID}}']))
    check(isinstance(engine,str) and engine,'Unknown Docker engine')
    boot=None
    if v['State']['Running']:
        boot=cli(['exec',v['Id'],'cat','/proc/sys/kernel/random/boot_id']).strip()
        check(bool(boot),'Unknown demo boot')
    again=json.loads(cli(['inspect','--type','container',NAME]))[0]
    check(all(again[k]==v[k] for k in ('Id','Image','Name','Created','State','Config','HostConfig','Mounts')),
          'Demo identity/generation changed during observation')
    return {'engine_id':engine,'container_id':v['Id'],'image_id':v['Image'],'name':v['Name'],
            'created_at':v['Created'],'state':v['State'],'container_boot_id':boot,
            'configuration_sha256':prep.digest({'config':config,'host':host,'mounts':v['Mounts'],
                                               'network_id':network['Id']})}


def authorization(scope):
    return 'AUTHORIZE_ROVER_DEMO_'+scope['action'].upper()+' '+scope['operator_id']+' '+prep.digest(scope)


def passive_payload(owner,*,diagnostic=False,diagnostic_timeout_s=150):
    check(str(UUID(owner))==owner,'Canonical demo execution ID required')
    runtime='/evidence/runtime/'+owner
    payload='set -e; export TFG_DEMO_RUNTIME='+runtime+'; '
    payload+='python3 -B /demo/config/check_runtime.py "$TFG_DEMO_RUNTIME"; '
    for name,relative in (('ROS_LOG_DIR','ros'),('TMPDIR','tmp'),('HOME','home'),
                          ('MPLCONFIGDIR','matplotlib'),('XDG_CACHE_HOME','cache'),('ROS_HOME','ros-home')):
        payload+='export '+name+'="$TFG_DEMO_RUNTIME/'+relative+'"; '
    payload+='source /opt/ros/humble/setup.bash; source /root/ardu_ws/install/setup.bash; '
    payload+='export PATH=/root/ardu_ws/src/ardupilot/build/sitl/bin:$PATH; '
    if diagnostic:
        payload+='export FASTRTPS_DEFAULT_PROFILES_FILE=/demo/config/fastdds-loopback.xml; '
        payload+='export FASTDDS_DEFAULT_PROFILES_FILE=/demo/config/fastdds-loopback.xml; '
    payload+='python3 -B /demo/config/observe.py > "$TFG_DEMO_RUNTIME/observer.log" 2>&1 & '
    if diagnostic:
        payload+='export TFG_DEMO_SESSION='+owner+'; export TFG_SIM_PROJECT=Agentic_Drone_Mission_Control; '
        check(type(diagnostic_timeout_s) is int and 150<=diagnostic_timeout_s<=270,'Diagnostic launch budget outside 150..270 s')
        payload+='exec timeout --signal=INT --kill-after=10s '+str(diagnostic_timeout_s)+'s python3 -B /demo/config/diagnostic_runtime.py > "$TFG_DEMO_RUNTIME/launch.log" 2>&1'
    else:
        payload+='exec timeout --signal=INT --kill-after=10s 240s ros2 launch --debug /demo/config/rover_demo.launch.py gui:=false rviz:=false > "$TFG_DEMO_RUNTIME/launch.log" 2>&1'
    return payload


def wait_passive_capture(process,scope,timeout):
    """End only this diagnostic once its bounded read-only capture is complete."""
    deadline=time.monotonic()+timeout
    result=EVIDENCE/'runtime'/scope['owner_id']/'diagnostic-result.json'
    while process.poll() is None and time.monotonic()<deadline:
        if 'diagnostic_sha256' in scope and result.is_file():
            try:
                if result.stat().st_size<=65536:
                    value=json.loads(result.read_bytes())
                    if value.get('status')=='INCOMPLETE' and value.get('eligible_for_motion_admission') is False:
                        return  # caller's existing finally revalidates generation and closes
            except (OSError,ValueError):pass
        try:process.wait(timeout=min(1.,max(.01,deadline-time.monotonic())))
        except subprocess.TimeoutExpired:pass


def snapshot(action):
    check(action in ACTIONS,'Demo operation not allowed')
    policies();binding=files();config=configuration()
    previous_close=None
    if action=='create':
        check(not cli(['ps','-a','--no-trunc','--filter','name=^/'+NAME+'$','--format','{{.ID}}']).strip(),
              'Demo container already exists')
        check(not cli(['network','ls','--filter','name=^'+NAME+'$','--format','{{.ID}}']).strip(),
              'Demo network already exists')
        check(not EVIDENCE.exists(),'Demo evidence directory must be new')
        check(json.loads(cli(['image','inspect',IMAGE]))[0]['Id']==IMAGE,'Pinned image unavailable')
        identity=None
    elif action=='recreate':
        identity=metadata(expected_image=BASE_IMAGE)
        check(identity['state']['Status']=='exited' and identity['state']['Pid']==0
              and not identity['state']['Running'],'Recreation requires the exact old demo stopped')
        check(EVIDENCE.is_dir(),'Existing demo evidence must be preserved')
        check(json.loads(cli(['image','inspect',IMAGE]))[0]['Id']==IMAGE,'Derived image unavailable')
    else:
        identity=metadata()
        check(identity['state']['Status'] in (('created','exited') if action=='start' else ('running',)),
              'Demo lifecycle state incompatible')
        if action=='start' and identity['state']['Status']=='exited':
            # last-close.json is written by the protected closes themselves (25/11); the manual annotation
            # functional-result.json remains the fallback for closes made before that.
            pointer=EVIDENCE/'last-close.json'
            annotation=json.loads((pointer if pointer.exists() else EVIDENCE/'functional-result.json').read_bytes())
            path=Path(annotation['operation_path'])
            check(path.resolve().is_relative_to((life.locks.LOCK_ROOT.parent/'simulation_lifecycle').resolve()),
                  'Previous demo close record outside lifecycle store')
            raw=life._prelaunch_bytes(path);closed=json.loads(raw)
            closed_identity=(closed.get('identity') if closed.get('outcome')=='CLOSED_INCOMPLETE'
                             else (closed.get('close_facts') or {}).get('container'))
            check(closed.get('target')==NAME and closed.get('action')=='start' and closed.get('state')=='FINISHED'
                  and closed.get('outcome') in ('CLOSED_INCOMPLETE','CLOSED_AFTER_UNCONFIRMED','CLOSED_AFTER_INCIDENT')
                  and closed_identity==identity,
                  'Exact previous protected demo closure required for retry')
            previous_close={'path':str(path),'sha256':hashlib.sha256(raw).hexdigest()}
    return {'binding':binding,'compose_sha256':prep.digest(config),'identity':identity,'previous_close':previous_close}


OWED=EVIDENCE/'restoration-owed.json'


def route_contract(plan_bytes):
    """Route scope of a validated .plan (ros2_gazebo.rover_plan_route) with budgets derived from the route and the
    minimum accepted RTF; the approved per-leg envelope (rover_demo_control.CONTRACT) is NOT changed."""
    from ros2_gazebo import rover_plan_route as pr
    from ros2_gazebo.rover_demo_control import LIMITS,ROUTE_INTERMEDIATE_DWELL_S
    route=pr.plan_to_route(plan_bytes,start_xy=ROUTE_START_XY)
    control=pr.control_budget_s(route,max_forward_mps=LIMITS.max_forward_mps,max_yaw_rate_rad_s=LIMITS.max_yaw_rate_rad_s,
                                rtf=ROUTE_MIN_RTF,dwell_intermediate_s=ROUTE_INTERMEDIATE_DWELL_S,dwell_final_s=3.)
    # Measured 25/11: START -> control ready ~52 s; close ~10 s. motion_allowed() ends at 225 s after START.
    check(ROUTE_PREP_S+control<=220.,'Route does not fit the 225 s motion window of one START')
    leg=pr.leg_timeout_s(route,max_forward_mps=LIMITS.max_forward_mps,max_yaw_rate_rad_s=LIMITS.max_yaw_rate_rad_s,
                         rtf=ROUTE_MIN_RTF,cap_s=LIMITS.max_duration_s)
    return {'route':route,'plan_sha256':route['plan_sha256'],'leg_timeout_s':leg,'min_rtf':ROUTE_MIN_RTF,
            'control_budget_s':round(control,1),'trial_deadline_s':round(ROUTE_PREP_S+control+10.,1),
            'launch_timeout_s':270}


ROUTE_START_XY=(0.0,-3.0)   # rover_demo.launch.py POSITION; the live start is re-checked within 0.15 m
ROUTE_MIN_RTF=0.5
ROUTE_PREP_S=60.


def prepare(action,operator='joelm',*,control_trial=False,diagnostic=False,parameter_trial=False,restore_trial=False,
            route_plan=None):
    check(operator and not any(x.isspace() for x in operator),'Operator required')
    check(route_plan is None or (action=='start' and control_trial and parameter_trial and diagnostic),
          'A route needs the combined motion START')
    if OWED.exists():
        # The shared EEPROM may hold GUID_TIMEOUT=2: only a START that ends by restoring 3 is admissible
        # (restore-only, or the combined motion START, whose held() accepts 2 and restores 3 in finally).
        # Operator rule (25/11): no ground mission while a restoration is owed. Only the restore-only START.
        check(action=='start' and diagnostic and restore_trial and not control_trial and not parameter_trial,
              'GUID_TIMEOUT restoration owed: only a restore-only START can be prepared')
    else:
        check(not restore_trial,'No restoration is owed')
    with prep._mutexes():
        check(action!='stop','STOP is bound to the exact START session')
        protected=prep._admission();facts=snapshot(action);now=datetime.now(timezone.utc)
        scope={'schema':'tfg.rover-demo-lifecycle/1','action':action,'target':NAME,'operator_id':operator,
               'owner_id':str(uuid4()),'host_boot_id':life.locks.process_identity()['boot_id'],
               'issued_monotonic':time.monotonic(),'expires_at_utc':(now+timedelta(seconds=TTL)).isoformat(),
               'protected_state_sha256':protected,'snapshot':facts,'max_duration_s':300,'movement_authorized':False}
    if diagnostic:
        check(action=='start','Diagnostics require a new START')
        config=json.loads((FOLDER/'diagnostic-selection.json').read_bytes())
        for name,digest in config['artifacts_sha256'].items():
            path=FOLDER/name
            check(path.resolve().is_relative_to(FOLDER.resolve()) and hashlib.sha256(path.read_bytes()).hexdigest()==digest,'Diagnostic artifact changed')
        check(all(config['manifest'][k]==facts['identity'][k] for k in ('engine_id','container_id','image_id')),'Diagnostic selection belongs to another container/image')
        scope['diagnostic_sha256']=hashlib.sha256((FOLDER/'diagnostic-selection.json').read_bytes()).hexdigest()
    if parameter_trial:
        # Parameter-only diagnostic START, or the COMBINED motion START (GUID_TIMEOUT held at 2 during control).
        check(action=='start' and diagnostic,'Parameter trial requires a diagnostic START')
        from ros2_gazebo.rover_guid_timeout import CONTRACT
        import copy
        scope['parameter_contract']=copy.deepcopy(CONTRACT)
    if OWED.exists():
        scope['restoration_owed_sha256']=hashlib.sha256(OWED.read_bytes()).hexdigest()
    if restore_trial:
        from ros2_gazebo.rover_guid_timeout import RESTORE_CONTRACT
        import copy
        scope['restore_contract']=copy.deepcopy(RESTORE_CONTRACT)
    if route_plan is not None:
        scope['route_contract']=route_contract(route_plan)
    if control_trial:
        check(action=='start','Control trial requires a new START')
        from ros2_gazebo.rover_demo_control import CONTRACT
        import copy
        scope['control_contract']=copy.deepcopy(CONTRACT)
    return {'status':'AWAITING_AUTHORIZATION','scope':scope,'required_authorization':authorization(scope)}


def execute(action,scope,declaration,*,trial=None,parameter_trial=None):
    """Only called by run_lifecycle; default/original destination never uses this route."""
    check(isinstance(scope,dict) and action in ('create','recreate','start') and scope.get('action')==action
          and scope.get('target')==NAME and scope.get('schema')=='tfg.rover-demo-lifecycle/1'
          and scope.get('movement_authorized') is False and scope.get('max_duration_s')==300,
          'Exact demo action/scope required')
    check(declaration==authorization(scope),'Exact demo authorization required')
    check(scope['host_boot_id']==life.locks.process_identity()['boot_id']
          and 0<=time.monotonic()-scope['issued_monotonic']<=TTL
          and datetime.now(timezone.utc)<datetime.fromisoformat(scope['expires_at_utc']),'Demo authorization expired')
    if 'diagnostic_sha256' in scope:
        check(('control_contract' in scope and trial is not None) or ('control_contract' not in scope and trial is None),'Passive diagnostic scope cannot be promoted to control')
        check(hashlib.sha256((FOLDER/'diagnostic-selection.json').read_bytes()).hexdigest()==scope['diagnostic_sha256'],'Diagnostic selection changed')
        config=json.loads((FOLDER/'diagnostic-selection.json').read_bytes())
        for name,digest in config['artifacts_sha256'].items():
            path=FOLDER/name
            check(path.resolve().is_relative_to(FOLDER.resolve()) and hashlib.sha256(path.read_bytes()).hexdigest()==digest,'Diagnostic bytes changed')
    restore_only='restore_contract' in scope
    check(not OWED.exists() or (restore_only and scope.get('restoration_owed_sha256')==hashlib.sha256(OWED.read_bytes()).hexdigest()),
          'GUID_TIMEOUT restoration owed: only the exact restore-only START may run')
    combined='parameter_contract' in scope and 'control_contract' in scope
    if restore_only:
        from ros2_gazebo.rover_guid_timeout import declarations as parameter_declarations
        check(trial is None and action=='start' and 'diagnostic_sha256' in scope and isinstance(parameter_trial,dict)
              and set(parameter_trial)=={'declarations','prepare_inputs'} and callable(parameter_trial['prepare_inputs'])
              and parameter_trial['declarations']==parameter_declarations(scope),'Exact restore-only grant and inputs required')
    elif combined:
        from ros2_gazebo.rover_guid_timeout import declarations as parameter_declarations
        from ros2_gazebo.rover_demo_control import validate_declarations
        check(parameter_trial is None and action=='start' and 'diagnostic_sha256' in scope and isinstance(trial,dict)
              and set(trial)=={'declarations','parameter_declarations','prepare_inputs'}
              and callable(trial['prepare_inputs']),'Explicit combined motion inputs required')
        validate_declarations(scope,trial['declarations'])
        check(trial['parameter_declarations']==parameter_declarations(scope),'Independent GUID_TIMEOUT permissions required')
    elif 'parameter_contract' in scope:
        from ros2_gazebo.rover_guid_timeout import declarations as parameter_declarations
        check(trial is None and action=='start' and 'diagnostic_sha256' in scope and isinstance(parameter_trial,dict)
              and set(parameter_trial)=={'declarations','prepare_inputs'}
              and callable(parameter_trial['prepare_inputs']),'Explicit parameter transaction inputs required')
        check(parameter_trial['declarations']==parameter_declarations(scope),'Independent parameter permissions required')
    elif not restore_only:check(parameter_trial is None,'Passive START cannot change parameters')
    if 'control_contract' in scope and not combined:
        from ros2_gazebo.rover_demo_control import validate_declarations
        check(action=='start' and isinstance(trial,dict) and set(trial)=={'declarations','prepare_inputs'}
              and callable(trial['prepare_inputs']),'Explicit current-trial input provider required')
        validate_declarations(scope,trial['declarations'])
    elif not combined:
        check(trial is None,'Passive START cannot be promoted to movement')
    with prep._mutexes():
        check(prep._admission()==scope['protected_state_sha256'],'Global protected state changed')
        check(snapshot(action)==scope['snapshot'],'Demo identity/configuration changed')
        root=life.locks.LOCK_ROOT.parent/'simulation_lifecycle'/scope['owner_id']
        root.mkdir(mode=0o700) # exclusive one-shot claim
        lease=life.locks.LOCK_ROOT/'lifecycle.json'
        record={'kind':'SIMULATION_LIFECYCLE','owner_id':scope['owner_id'],'state':'EXECUTING',
                'profile':'rover_only','target':NAME,'scope':scope,'action':action,
                'process':life.locks.process_identity(),'movement_authorized':False}
        life.locks.atomic_json(lease,record);life.locks.atomic_json(root/'operation.json',record)
        try:
            if action in ('create','recreate'):
                if action=='create':
                    EVIDENCE.mkdir(parents=True,exist_ok=False)
                else:
                    check(metadata(expected_image=BASE_IMAGE)==scope['snapshot']['identity'],
                          'Old demo identity changed before replacement')
                    # No force, no volume deletion, no network removal; running/foreign targets fail closed.
                    cli(['rm',scope['snapshot']['identity']['container_id']])
                cli(['compose','-f',str(FOLDER/'compose.yaml'),'create','--no-build','--pull','never','rover'],timeout=60)
                observed=metadata();check(observed['state']['Status']=='created','Creation not confirmed idle')
                actual=json.loads(cli(['inspect','--type','container',observed['container_id']]))[0]['HostConfig'].get('Tmpfs',{})
                check(actual.get('/tmp/tfg_diagnostic_agents')=='rw,exec,nosuid,nodev,size=64m,mode=0700','Private diagnostic exec mount not confirmed')
                outcome='RECREATED' if action=='recreate' else 'CREATED'
            else:
                # Passive observation only; same-session stop is mandatory, never a movement permit.
                cid=scope['snapshot']['identity']['container_id'];started=time.monotonic()
                cli(['start',cid],timeout=20);observed=metadata()
                check(observed['state']['Running'] and observed['state']['StartedAt']
                      !=scope['snapshot']['identity']['state']['StartedAt'],'New demo execution not confirmed')
                if trial is not None or parameter_trial is not None:
                    record.update(runtime_identity=observed,started_monotonic=started)
                    life.locks.atomic_json(lease,record);life.locks.atomic_json(root/'operation.json',record)
                payload=passive_payload(scope['owner_id'],diagnostic='diagnostic_sha256' in scope,
                    diagnostic_timeout_s=(scope.get('route_contract') or {}).get('launch_timeout_s',150))
                process=None
                try:
                    process=subprocess.Popen(['docker','exec',cid,'bash','--noprofile','--norc','-c',payload])
                    if restore_only:
                        from ros2_gazebo.rover_guid_timeout import run_restore
                        from ros2_gazebo.rover_control import synchronous_deadline
                        inputs=None
                        try:
                            with synchronous_deadline(90.):
                                inputs=parameter_trial['prepare_inputs'](scope,observed)
                        except Exception as exc:
                            parameter_result={'status':'NOT_STARTED','parameter_writes':False,'movement_authorized':False,
                                              'reason':type(exc).__name__+': '+str(exc)[:500]}
                        if inputs is not None:
                            with synchronous_deadline(60.):
                                parameter_result=run_restore(scope,observed,parameter_trial['declarations'],**inputs)
                        life.locks.atomic_json(root/'parameter-result.json',parameter_result)
                    elif parameter_trial is not None:
                        from ros2_gazebo.rover_guid_timeout import run as parameter_run
                        from ros2_gazebo.rover_control import synchronous_deadline
                        inputs=None
                        try:
                            with synchronous_deadline(90.):
                                inputs=parameter_trial['prepare_inputs'](scope,observed)
                        except Exception as exc:
                            # Read-only preparation failed BEFORE any parameter write: record it and take the
                            # normal verified STOP/close below instead of leaving an uncertain reservation.
                            parameter_result={'status':'NOT_STARTED','parameter_writes':False,'movement_authorized':False,
                                              'reason':type(exc).__name__+': '+str(exc)[:500]}
                        if inputs is not None:
                            check(time.monotonic()-started<120,'Insufficient parameter/restore/close time')
                            with synchronous_deadline(90.):
                                parameter_result=parameter_run(scope,observed,parameter_trial['declarations'],**inputs)
                        life.locks.atomic_json(root/'parameter-result.json',parameter_result)
                    elif combined:
                        # prepare_inputs runs the WHOLE combined trial (GUID held at 2 -> fresh binding/metrics ->
                        # socket admission -> rover_demo_control.run -> restore 3); it returns the trial report.
                        from ros2_gazebo.rover_control import synchronous_deadline
                        # It returns a report for every outcome it can attribute (NOT_STARTED before any write or
                        # motion); anything it raises keeps the lease UNCONFIRMED after the verified STOP below.
                        with synchronous_deadline(float((scope.get('route_contract') or {}).get('trial_deadline_s',135.))):
                            result=trial['prepare_inputs'](scope,observed,trial)
                        life.locks.atomic_json(root/'trial-result.json',result)
                    elif trial is not None:
                        from ros2_gazebo.rover_demo_control import run
                        from ros2_gazebo.rover_control import synchronous_deadline
                        inputs=None
                        try:
                            with synchronous_deadline(110.):
                                inputs=trial['prepare_inputs'](scope,observed) # read-only, current session only
                        except Exception as exc:
                            # No policy, ARM or motion happened yet: verified STOP/close, outcome FAILED.
                            result={'status':'NOT_STARTED','movement_success':False,
                                    'error':type(exc).__name__+': '+str(exc)[:500]}
                        if inputs is not None:
                            check(time.monotonic()-started<120,'Insufficient remaining trial/close budget')
                            with synchronous_deadline(120.):
                                result=run(scope,observed,trial['declarations'],**inputs)
                        life.locks.atomic_json(root/'trial-result.json',result)
                    else:
                        wait_passive_capture(process,scope,max(1,255-(time.monotonic()-started)))
                finally:
                    fresh=metadata()
                    check(all(fresh[k]==observed[k] for k in ('engine_id','container_id','created_at','configuration_sha256','container_boot_id'))
                          and fresh['state']['StartedAt']==observed['state']['StartedAt'],'Demo generation changed; refuse signalling')
                    cli(['stop','--time','10',cid],timeout=20)
                    final=metadata();check(not final['state']['Running'] and final['state']['Pid']==0,'Demo stop unconfirmed')
                    if process is not None:process.wait(timeout=5)
                check(time.monotonic()-started<=300,'Demo exceeded authorized duration')
                observed=final;outcome='CLOSED_INCOMPLETE'
            check(life.locks.restriction()==record,'Demo reservation changed')
            final_fields={}
            if trial is not None:
                result.update(infrastructure_closed=True,container_stopped=True,policies_restored=[True,False,False])
                result['status']='SUCCESS' if result.get('movement_success') else 'FAILED'
                runtime=EVIDENCE/'runtime'/scope['owner_id']
                result['evidence_sha256']={name:hashlib.sha256((runtime/name).read_bytes()).hexdigest()
                    for name in ('launch.log','observer.log','trace.jsonl','runtime-check.json')}
                life.locks.atomic_json(root/'trial-result.json',result)
                life.locks.atomic_json(EVIDENCE/('control-result-'+scope['owner_id']+'.json'),result)
                final_fields['trial_result_sha256']=hashlib.sha256((root/'trial-result.json').read_bytes()).hexdigest()
            policies();complete={**record,**final_fields,'state':'FINISHED','outcome':outcome,'identity':observed,
                                  'finished_at':life.locks.utc_now()}
            life.locks.atomic_json(root/'operation.json',complete);lease.unlink()
            if OWED.exists() and scope.get('restoration_owed_sha256'):
                guid=EVIDENCE/'host-transcripts'/scope['owner_id']/'guid-timeout-result.json'
                verified=guid.exists() and json.loads(guid.read_bytes()).get('restored') is True
                if verified:OWED.replace(EVIDENCE/('restoration-owed.cleared-'+scope['owner_id']+'.json'))
            if action=='start':life.locks.atomic_json(EVIDENCE/'last-close.json',{'operation_path':str(root/'operation.json'),
                'owner_id':scope['owner_id'],'outcome':outcome})
            return {'status':outcome,'success':True,'operation_path':str(root/'operation.json'),'identity':observed,
                    'movement_authorized':False}
        except BaseException as exc:
            uncertain={**record,'state':'UNCONFIRMED','reason':type(exc).__name__}
            life.locks.atomic_json(root/'operation.json',uncertain)
            if life.locks.restriction()==record:life.locks.atomic_json(lease,uncertain)
            raise


CLOSE_UNCONFIRMED='AUTHORIZE_ROVER_DEMO_CLOSE_UNCONFIRMED'


def _unconfirmed_close_scope(owner,incident=False):
    """Read-only facts that make an UNCONFIRMED demo lease closable. Raises when anything is uncertain."""
    check(str(UUID(owner))==owner,'Canonical demo session required')
    lease_path=life.locks.LOCK_ROOT/'lifecycle.json'
    root=life.locks.LOCK_ROOT.parent/'simulation_lifecycle'/owner
    lease=json.loads(lease_path.read_bytes());operation=json.loads((root/'operation.json').read_bytes())
    check(lease==operation,'Lease and operation record differ')
    check(lease.get('kind')=='SIMULATION_LIFECYCLE' and lease.get('target')==NAME and lease.get('owner_id')==owner
          and lease.get('state')=='UNCONFIRMED' and lease.get('profile')=='rover_only','Not an UNCONFIRMED demo lease')
    scope=lease['scope']
    check(scope.get('host_boot_id')==life.locks.process_identity()['boot_id'],'Lease from another host boot')
    check(not life.locks.identity_alive(lease.get('process')),'Lease owner process is still alive')
    policies()
    check(all(life.locks.restriction(v) is None for v in ('v1','v2','v3')) and life.locks.sequence_restriction() is None,
          'Another protected reservation is open')
    current=metadata();before=scope['snapshot']['identity']
    check(all(current[k]==before[k] for k in ('engine_id','container_id','image_id','name','created_at')),
          'Demo container identity changed')
    check(current['state']['Running'] is False and current['state']['Pid']==0 and current['state']['Status']=='exited',
          'Demo container is not stopped')
    runtime=lease.get('runtime_identity')
    check(isinstance(runtime,dict) and current['state']['StartedAt']==runtime['state']['StartedAt'],
          'No later start may have happened since the uncertain session')
    check(incident or 'control_contract' not in scope,'A control session needs the incident close')
    parameter={'scope':'parameter_contract' in scope or 'restore_contract' in scope,'restoration_owed':False}
    if parameter['scope']:
        transcripts=EVIDENCE/'host-transcripts'/owner
        result=transcripts/'guid-timeout-result.json'
        if result.exists():
            value=json.loads(result.read_bytes())
            done=value.get('restored') is True or value.get('restoration_not_required') is True
            check(incident or done,'GUID_TIMEOUT restoration owed: use the incident close')
            parameter['restoration_owed']=not done
            parameter['result_sha256']=hashlib.sha256(result.read_bytes()).hexdigest()
        else:
            check(not (transcripts/'guid-timeout-transcript.json').exists(),'Transcript without result: incident')
            parameter['writes']='NONE_RECORDED'
        parameter['note']='EEPROM is SHARED across sessions (/evidence/runtime/2/eeprom.bin): a written value persists to the next START'
    if incident:
        check('control_contract' in scope or parameter['restoration_owed'],'Not an incident: use the ordinary unconfirmed close')
        trial=root/'trial-result.json'
        parameter['trial_result_sha256']=hashlib.sha256(trial.read_bytes()).hexdigest() if trial.exists() else None
        control=transcripts/'control-report.json' if parameter['scope'] else None
        parameter['control_report_sha256']=(hashlib.sha256(control.read_bytes()).hexdigest()
                                            if control is not None and control.exists() else None)
    facts={'schema':'tfg.rover-demo-'+('incident' if incident else 'unconfirmed')+'-close/1','owner_id':owner,'operator_id':scope['operator_id'],
           'lease_sha256':hashlib.sha256(lease_path.read_bytes()).hexdigest(),'container':current,
           'parameter':parameter,'reason':lease.get('reason'),'movement_authorized':False}
    return facts,lease,root


def inspect_unconfirmed_close(owner):
    with prep._mutexes():
        facts,_,_=_unconfirmed_close_scope(owner)
    digest=prep.digest(facts)
    return {'status':'ELIGIBLE','facts':facts,'scope_sha256':digest,
            'required_authorization':CLOSE_UNCONFIRMED+' '+facts['operator_id']+' '+digest}


def close_unconfirmed(owner,authorization):
    """Release a demo lease left UNCONFIRMED after a VERIFIED stop. Never starts, signals or edits the container."""
    with prep._mutexes():
        facts,lease,root=_unconfirmed_close_scope(owner)
        check(authorization==CLOSE_UNCONFIRMED+' '+facts['operator_id']+' '+prep.digest(facts),
              'Exact unconfirmed-close authorization required (facts changed or wrong grant)')
        final={**lease,'state':'FINISHED','outcome':'CLOSED_AFTER_UNCONFIRMED','close_facts':facts,
               'finished_at':life.locks.utc_now()}
        life.locks.atomic_json(root/'operation.json',final)
        (life.locks.LOCK_ROOT/'lifecycle.json').unlink()
        life.locks.atomic_json(EVIDENCE/'last-close.json',{'operation_path':str(root/'operation.json'),
                               'owner_id':owner,'outcome':'CLOSED_AFTER_UNCONFIRMED'})
    return {'status':'CLOSED_AFTER_UNCONFIRMED','success':True,'operation_path':str(root/'operation.json'),
            'movement_authorized':False}


CLOSE_INCIDENT='AUTHORIZE_ROVER_DEMO_CLOSE_INCIDENT'


def inspect_incident_close(owner):
    with prep._mutexes():
        facts,_,_=_unconfirmed_close_scope(owner,incident=True)
    digest=prep.digest(facts)
    return {'status':'ELIGIBLE','facts':facts,'scope_sha256':digest,
            'required_authorization':CLOSE_INCIDENT+' '+facts['operator_id']+' '+digest}


def close_incident(owner,authorization):
    """Release an UNCONFIRMED control/parameter lease after a VERIFIED container stop. If GUID_TIMEOUT restoration is
    owed, write restoration-owed.json: from then on only the restore-only START can be prepared or executed."""
    with prep._mutexes():
        facts,lease,root=_unconfirmed_close_scope(owner,incident=True)
        check(authorization==CLOSE_INCIDENT+' '+facts['operator_id']+' '+prep.digest(facts),
              'Exact incident-close authorization required (facts changed or wrong grant)')
        if facts['parameter'].get('restoration_owed'):
            life.locks.atomic_json(OWED,{'schema':'tfg.rover-demo-restoration-owed/1','owner_id':owner,'parameter':'GUID_TIMEOUT',
                                         'possible_value':2.0,'restore_to':3.0,'eeprom':'/evidence/runtime/2/eeprom.bin (shared)'})
        final={**lease,'state':'FINISHED','outcome':'CLOSED_AFTER_INCIDENT','close_facts':facts,
               'finished_at':life.locks.utc_now()}
        life.locks.atomic_json(root/'operation.json',final)
        (life.locks.LOCK_ROOT/'lifecycle.json').unlink()
        life.locks.atomic_json(EVIDENCE/'last-close.json',{'operation_path':str(root/'operation.json'),
                               'owner_id':owner,'outcome':'CLOSED_AFTER_INCIDENT'})
    return {'status':'CLOSED_AFTER_INCIDENT','success':True,'restoration_owed':facts['parameter'].get('restoration_owed'),
            'operation_path':str(root/'operation.json'),'movement_authorized':False}
