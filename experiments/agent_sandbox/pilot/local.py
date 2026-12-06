"""Controlled local executor with immutable staging, wait4 metrics and per-job cleanup."""
import os
import base64
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import uuid
from experiments.agent_sandbox.pilot.janitor import identity, reap
from experiments.agent_sandbox.pilot.validator import MAX_BYTES, canonical, digest, strict_json

ROOT=Path(__file__).parent


def read_copy(directory,relative):
    # Open every directory component relative to already-open descriptors; no symlinks, FIFOs or traversal.
    parts=Path(relative).parts
    if not parts or Path(relative).is_absolute() or any(x in ("..",".") for x in parts): raise ValueError("relative immutable input required")
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            nxt=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd);os.close(fd);fd=nxt
        filefd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
        try:
            before=os.fstat(filefd)
            if not stat.S_ISREG(before.st_mode) or before.st_size>MAX_BYTES: raise ValueError("regular bounded file required")
            with os.fdopen(os.dup(filefd),'rb') as stream: data=stream.read(MAX_BYTES+1)
            after=os.fstat(filefd)
            if len(data)>MAX_BYTES or (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
                raise ValueError("input changed or exceeds limit")
            return data
        finally: os.close(filefd)
    finally: os.close(fd)


class LocalExecutor:
    name="local-landlock-seccomp"
    def __init__(self,run_root):
        self.run_root=Path(run_root).resolve();self.run_root.mkdir(parents=True,exist_ok=True,mode=0o700)

    def run(self,request,*,cancel=None,_test_mode="validate"):
        if not isinstance(request,dict): request={}
        started=time.perf_counter(); identifier='local-'+uuid.uuid4().hex
        result=dict(schema="tfg.sandbox.response/1",status="TOOL_ERROR",sandbox_id=identifier,
                    authorized_for_execution=False,metrics={},errors=[],evidences=[],plan_hash=request.get('plan_hash'))
        def finish_early(code):
            result.update(status='REJECTED',errors=[code],duration_s=time.perf_counter()-started,cleanup_confirmed=True)
            result['output_hash']=digest(canonical(result));return result
        timeout=request.get('timeout_s',2)
        if type(timeout) not in (int,float) or not .05<=timeout<=10:
            return finish_early('TIME_LIMIT')
        try: payload=canonical(request)
        except (ValueError,TypeError,RecursionError): return finish_early('REQUEST_ENCODING')
        if len(payload)>MAX_BYTES*2: return finish_early('REQUEST_TOO_LARGE')
        reap(self.run_root)
        proc=None; usage=None; root=None
        try:
            with tempfile.TemporaryDirectory(prefix='tfg-analysis-',dir=self.run_root) as tmp:
                root=Path(tmp)
                (root/'owner.json').write_bytes(canonical(dict(pid=os.getpid(),uid=os.getuid(),created=time.time(),start_ticks=identity(os.getpid()))))
                (root/'request.json').write_bytes(payload);(root/'request.json').chmod(0o400)
                shutil.copyfile(ROOT/'validator.py',root/'validator.py');(root/'validator.py').chmod(0o400)
                (root/'result.json').touch(mode=0o600)
                init=time.perf_counter()
                with (root/'stdout').open('wb') as stdout,(root/'stderr').open('wb') as stderr:
                    proc=subprocess.Popen(['/usr/bin/python3','-I','-S','-B',str(ROOT/'worker.py'),str(root),_test_mode],
                         stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,close_fds=True,
                         cwd=root,env={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8","HOME":"/nonexistent","PYTHONHASHSEED":"0"},
                         start_new_session=True)
                    while True:
                        pid,status,usage=os.wait4(proc.pid,os.WNOHANG)
                        if pid:
                            proc.returncode=os.waitstatus_to_exitcode(status);break
                        if (cancel and cancel.is_set()) or time.perf_counter()-started>timeout:
                            os.killpg(proc.pid,signal.SIGKILL)
                            _,status,usage=os.wait4(proc.pid,0);proc.returncode=os.waitstatus_to_exitcode(status)
                            result['status']='TOOL_ERROR' if cancel and cancel.is_set() else 'TIMEOUT'
                            result['errors']=['CANCELLED' if cancel and cancel.is_set() else 'WALL_TIMEOUT'];break
                        time.sleep(.005)
                result['metrics']['process_elapsed_s']=time.perf_counter()-init
                if not result['errors']:
                    if proc.returncode==78:
                        result['status']='SANDBOX_UNAVAILABLE';result['errors']=['CONFINEMENT_SETUP_FAILED']; result['setup_error']=(root/'stderr').read_text()[:512]
                    elif proc.returncode!=0:
                        result['errors']=['WORKER_FAILED'];result['metrics']['returncode']=proc.returncode
                    else:
                        try:
                            output=strict_json((root/'result.json').read_bytes())
                            if _test_mode=='probe': result['probe']=output
                            elif (output.get('plan_hash') is not None and output.get('plan_hash')!=digest(base64.b64decode(request.get('input_b64','')))):
                                result['errors']=['OUTPUT_INPUT_HASH_MISMATCH']
                            elif output.get('status') not in ('VALIDATED','REJECTED') or output.get('authorized_for_execution') is not False or (output.get('status')=='VALIDATED' and output.get('plan_hash')!=request.get('plan_hash')):
                                result['errors']=['OUTPUT_SCHEMA']
                            else:
                                result['status']=output['status'];result['analysis']=output;result['errors']=output['errors']
                                result['evidences']=[{'kind':'ANALYSIS_JSON','sha256':digest(canonical(output))}, {'kind':'KERNEL_POLICY','sha256':digest(canonical(output['isolation']))}]
                                result['metrics']['initialization_s']=output['worker_ready_monotonic_s']-init
                                result['metrics']['validation_s']=output['worker_validation_s']
                        except (ValueError,UnicodeError,AttributeError): result['errors']=['PARTIAL_OR_INVALID_OUTPUT']
        except BaseException:
            if proc and proc.returncode is None:
                try: os.killpg(proc.pid,signal.SIGKILL);proc.wait()
                except ProcessLookupError: pass
            raise
        finally:
            result['duration_s']=time.perf_counter()-started
            result['cleanup_confirmed']=root is None or not root.exists()
            if usage:
                result['metrics'].update(cpu_s=usage.ru_utime+usage.ru_stime,peak_rss_kib=usage.ru_maxrss)
        result['output_hash']=digest(canonical(result))
        return result
