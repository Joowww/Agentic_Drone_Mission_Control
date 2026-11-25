import sys
import hashlib,json,os,subprocess,sys
from pathlib import Path
sys.path.insert(0,'/demo/config/diagnostic_helpers')
import selection
cfg=json.loads(Path('/demo/config/diagnostic-selection.json').read_text())
# Test the actual bootstrap with process creation/exec replaced by recording doubles.
import runpy,types
config=json.loads(Path('/demo/config/diagnostic-selection.json').read_text())
for destination,digest in config.get('sdk_dependencies_sha256',{}).items():
    dest=Path(destination);assert str(dest).startswith('/root/ardu_ws/install/')
    contents=(Path('/sdk_lib')/dest.name).read_bytes();assert hashlib.sha256(contents).hexdigest()==digest
    dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(contents)
owner='22222222-2222-4222-8222-222222222222'
runtime=Path('/evidence/runtime')/owner;runtime.mkdir(parents=True)
os.environ.update(TFG_DEMO_SESSION=owner,TFG_DEMO_RUNTIME=str(runtime),ROS_DOMAIN_ID='87',FASTRTPS_DEFAULT_PROFILES_FILE='/demo/config/fastdds-loopback.xml',FASTDDS_DEFAULT_PROFILES_FILE='/demo/config/fastdds-loopback.xml')
called=[]
class InterceptExec(Exception):pass
original_popen=subprocess.Popen;original_exec=os.execvpe
# Only monitor/capture process starts are intercepted; readelf remains a real offline check.
def mock_popen(args,*a,**kw):
    if args[0]==sys.executable and (args[1].endswith('monitor.py') or args[1].endswith('diagnostic_capture.py')):
        called.append((args,kw.get('env',{})));return types.SimpleNamespace()
    return original_popen(args,*a,**kw)
def mock_exec(command,args,env):
    called.append((args,env));raise InterceptExec()
subprocess.Popen=mock_popen;os.execvpe=mock_exec
try:
    namespace=runpy.run_path('/demo/config/diagnostic_runtime.py',run_name='offline_bootstrap_test')
    try:namespace['bootstrap']()
    except InterceptExec:pass
finally:subprocess.Popen=original_popen;os.execvpe=original_exec
assert len(called)==2,called
assert called[-1][0][:2]==['ros2','launch']
value=selection.descriptor(config['manifest'],owner)
prefix=value['prefix']
assert called[-1][1]['TFG_XRCE_TRACE']=='1'
assert called[-1][1]['AMENT_PREFIX_PATH'].startswith(prefix+':')
assert called[-1][1]['GZ_SIM_SYSTEM_PLUGIN_PATH'].startswith(prefix+'/lib:')
assert called[-1][1]['TFG_DEMO_DIAGNOSTIC_PREFIX']==prefix
selection.verify_overlay(value)
env=called[-1][1];env['LD_LIBRARY_PATH']='/sdk_lib:'+env.get('LD_LIBRARY_PATH','')
checked={}
for key in selection.artifact_names(cfg['manifest']):
    p=Path(cfg['manifest'][key+'_path'])
    check=subprocess.run(['ldd','-r',str(p)],capture_output=True,text=True,env=env)
    text=check.stdout+check.stderr
    assert check.returncode==0 and 'not found' not in text and 'undefined symbol:' not in text,(key,text)
    checked[key]={'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'ldd_r':'passed'}
p=Path('/demo/config/native/rover_observation_receiver')
check=subprocess.run(['ldd','-r',str(p)],capture_output=True,text=True,env=env)
assert check.returncode==0 and 'not found' not in check.stdout+check.stderr and 'undefined symbol:' not in check.stdout+check.stderr,check.stdout+check.stderr
checked['receiver']={'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'ldd_r':'passed'}
probe=subprocess.run([str(p),'--offline-invalid-arguments'],capture_output=True,text=True,env=env,timeout=5)
assert probe.returncode==2 and 'reason=DELIBERATE stage=ARGUMENTS' in probe.stderr and probe.stdout=='', (probe.returncode,probe.stdout,probe.stderr)
print('REAL_RECEIVER_NON_OPERATIVE_PRECHECK',probe.stderr.strip())

worker=Path('/demo/config/native/rover_guid_timeout_worker')
linked=subprocess.run(['ldd','-r',str(worker)],capture_output=True,text=True,env=env)
assert linked.returncode==0 and 'not found' not in linked.stdout+linked.stderr and 'undefined symbol:' not in linked.stdout+linked.stderr
for args in [[],['--session-id',owner,'--action','set4'],['--session-id',owner,'--action','set2']]:
    denied=subprocess.run([str(worker),*args],capture_output=True,text=True,env=env,timeout=5)
    assert denied.returncode==2 and not denied.stdout,(args,denied.returncode,denied.stdout)
checked['parameter_worker']={'sha256':hashlib.sha256(worker.read_bytes()).hexdigest(),'ldd_r':'passed','unauthorized_or_wrong_action':'rejected'}

Path('/export').mkdir();Path('/export/verification.json').write_text(json.dumps({'selection_sha256':hashlib.sha256(Path('/demo/config/diagnostic-selection.json').read_bytes()).hexdigest(),'bootstrap_sha256':hashlib.sha256(Path('/demo/config/diagnostic_runtime.py').read_bytes()).hexdigest(),'offline_only':True,'operational_processes_started':False,'receiver_binary_executed':True,'receiver_expected_exit_code':probe.returncode,'receiver_terminal':probe.stderr.strip(),'ros_initialized':False,'overlay_verified':True,'bootstrap_processes_mocked':True,'domain':87,'checked':checked},indent=2)+'\n')
print(json.dumps(checked,indent=2))
