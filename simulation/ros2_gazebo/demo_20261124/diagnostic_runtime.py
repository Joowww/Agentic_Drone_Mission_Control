"""Container-side bootstrap, invoked only by a new authorized diagnostic START."""
import hashlib,json,os,subprocess,sys,time
from pathlib import Path
from uuid import UUID
ROOT=Path('/demo/config')
sys.path.insert(0,str(ROOT/'diagnostic_helpers'))

def executable_precheck(prefix,runtime):
    check={'effective_uid':os.geteuid(),'prefix':str(prefix),
           'mount_noexec':bool(os.statvfs(prefix).f_flag & os.ST_NOEXEC),
           'agent_x_ok':os.access(prefix/'lib/micro_ros_agent/micro_ros_agent',os.X_OK,effective_ids=True),
           'bridge_x_ok':os.access(prefix/'lib/ros_gz_bridge/parameter_bridge',os.X_OK,effective_ids=True)}
    (runtime/'diagnostic-exec-check.json').write_text(json.dumps(check,indent=2)+'\n')
    if check['mount_noexec'] or not check['agent_x_ok'] or not check['bridge_x_ok']:
        raise RuntimeError('Diagnostic overlay is not executable with the effective UID; no launch attempted')
    return check

def bootstrap():
    import selection,monitor
    owner=os.environ['TFG_DEMO_SESSION'];assert str(UUID(owner))==owner
    runtime=Path(os.environ['TFG_DEMO_RUNTIME']);assert runtime==Path('/evidence/runtime')/owner
    config=json.loads((ROOT/'diagnostic-selection.json').read_text())
    assert config['domain']==87 and os.environ['ROS_DOMAIN_ID']=='87'
    assert os.environ.get('FASTRTPS_DEFAULT_PROFILES_FILE')==str(ROOT/'fastdds-loopback.xml')
    assert os.environ.get('FASTDDS_DEFAULT_PROFILES_FILE')==str(ROOT/'fastdds-loopback.xml')
    for name,digest in config['artifacts_sha256'].items():
        assert not Path(name).is_absolute() and '..' not in Path(name).parts
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest
    inputs=Path('/tmp/tfg_demo_native_inputs');inputs.mkdir(mode=0o700,exist_ok=False)
    for key in selection.artifact_names(config['manifest']):
        source=ROOT/'native'/(key+'.elf');dest=Path(config['manifest'][key+'_path'])
        assert dest==inputs/(key+'.elf')
        dest.write_bytes(source.read_bytes());dest.chmod(0o500 if key in ('wrapper','bridge') else 0o400)
    for name,digest in config.get('sdk_dependencies_sha256',{}).items():
        assert hashlib.sha256(Path(name).read_bytes()).hexdigest()==digest
    value=selection.descriptor(config['manifest'],owner)
    selection.prepare_overlay(value) # real ELF, source, ownership and linkage checks
    prefix=Path(value['prefix'])
    executable=prefix/'lib/micro_ros_agent/micro_ros_agent'
    executable_precheck(prefix,runtime)
    selection.atomic_record(prefix/'launch.json',{'process':monitor.process(os.getpid())})
    selection.atomic_record('/tmp/tfg_demo.diagnostic.json',{'lifecycle_id':owner,'prefix':str(prefix)})
    logfile=runtime/'launch.log';logfile.touch(exist_ok=True)
    Path('/tmp/tfg_demo.log').symlink_to(logfile) # private container /tmp; exclusive new generation
    env,_=selection.configure({**os.environ,selection.ENV:json.dumps(value),'TFG_SIM_PROJECT':'Agentic_Drone_Mission_Control'})
    env['TFG_DEMO_DIAGNOSTIC_PREFIX']=str(prefix)
    with (runtime/'diagnostic-capture.log').open('wb') as log:
        subprocess.Popen([sys.executable,str(ROOT/'diagnostic_capture.py')],env=env,stdout=log,stderr=log)
    os.execvpe('ros2',['ros2','launch','--debug',str(ROOT/'rover_demo.launch.py'),'gui:=false','rviz:=false'],env)

if __name__=='__main__':bootstrap()
