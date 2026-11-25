"""Bounded passive capture only. Never creates ARM/mode/velocity clients."""
import json,os,shutil,subprocess,time,traceback,sys
from pathlib import Path

def launch_ready(runtime,owner):
    try:text=(runtime/'launch.log').read_text(errors='replace')
    except OSError:return False
    if len(text)>64*1024*1024:raise RuntimeError('Diagnostic readiness log exceeds existing scan budget')
    if 'AP: ArduPilot Ready' not in text:return False
    for line in text.splitlines():
        if 'TFG_MODEL_TRACE ' not in line:continue
        try:event=json.loads(line.split('TFG_MODEL_TRACE ',1)[1])
        except ValueError:continue
        if event.get('event')=='configured' and event.get('lifecycle_id')==owner:return True
    return False

def process_snapshot(runtime,state,label):
    """Evidence only: snapshot known monitor-bound processes before shutdown."""
    rows=[]
    for role in ('agent','identity_bridge','model_source','monitor'):
        expected=state.get(role) or {};pid=expected.get('pid')
        if not isinstance(pid,int) or pid<=0:continue
        row={'role':role,'expected_pid':pid,'expected_start_ticks':expected.get('start_ticks')}
        try:
            raw=Path('/proc')/str(pid)/'stat';text=raw.read_text();fields=text.rpartition(')')[2].split()
            row.update(raw_stat=text,state=fields[0],start_ticks=int(fields[19]),
                       generation_matches=int(fields[19])==int(expected['start_ticks']))
        except (OSError,ValueError,IndexError,KeyError) as error:row['error']=type(error).__name__
        rows.append(row)
    (runtime/('diagnostic-processes-'+label+'.json')).write_text(json.dumps(
        {'wall_unix_ns':time.time_ns(),'monotonic_ns':time.monotonic_ns(),'processes':rows,
         'evidence_only':True,'eligible_for_motion_admission':False},indent=2)+'\n')


def capture():
    root=Path('/demo/config');runtime=Path(os.environ['TFG_DEMO_RUNTIME'])
    prefix=Path(os.environ['TFG_DEMO_DIAGNOSTIC_PREFIX']);owner=os.environ['TFG_DEMO_SESSION']
    result={'status':'NOT_EXECUTED','eligible_for_motion_admission':False,'movement_authorized':False}
    try:
        deadline=time.monotonic()+75
        while not launch_ready(runtime,owner):
            if time.monotonic()>=deadline:raise TimeoutError('ArduPilot/model not ready within diagnostic preparation budget')
            time.sleep(.1)
        with (runtime/'diagnostic-monitor.log').open('wb') as log:
            subprocess.Popen([sys.executable,str(prefix/'monitor.py'),str(prefix)],env=os.environ.copy(),stdout=log,stderr=log)
        while True:
            if time.monotonic()>=deadline:raise TimeoutError('Verified diagnostic monitor not ready')
            try:state=json.loads((prefix/'capture/monitor.json').read_text())
            except (OSError,ValueError):time.sleep(.1);continue
            if state.get('phase')=='OBSERVING' and not state.get('errors'):
                if (state.get('identity_bridge') or {}).get('verified_overlay_library') and (state.get('model_source') or {}).get('verified_overlay_library'):break
            time.sleep(.1)
        process_snapshot(runtime,state,'before-rpc')
        with (runtime/'native-rpc.jsonl').open('wb') as journal,(runtime/'native-rpc.stderr').open('wb') as stderr:
            process=subprocess.Popen([str(root/'native/rover_observation_receiver'),'--session-id',owner,'--rpc-metadata'],stdin=subprocess.PIPE,stdout=journal,stderr=stderr,env=os.environ.copy())
            try:code=process.wait(timeout=50)
            except subprocess.TimeoutExpired:
                process.stdin.write(b'C');process.stdin.flush()
                code=process.wait(timeout=5)
            finally:process.stdin.close()
        process_snapshot(runtime,state,'after-rpc')
        result.update(status='INCOMPLETE',capture_completed=code==0,native_returncode=code,reason='Native capture must be correlated before any provenance verdict')
    except Exception:
        result.update(status='INCOMPLETE',traceback=traceback.format_exc())
    finally:
        for name in ('trace.log','monitor.json','sockets.jsonl'):
            source=prefix/'capture'/name
            if source.is_file():shutil.copyfile(source,runtime/('diagnostic-'+name))
        (runtime/'diagnostic-result.json').write_text(json.dumps(result,indent=2)+'\n')

if __name__=='__main__':capture()
