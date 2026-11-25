"""Actual write probes with the effective UID, before any ROS/Gazebo launch."""
import json,os,sys
from pathlib import Path

def prepare_runtime(path,base=Path('/evidence/runtime')):
    path=Path(path);base=Path(base)
    if not path.is_absolute() or not path.resolve().is_relative_to(base.resolve()) or path.resolve()==base.resolve():
        raise ValueError('Runtime must be a new child of /evidence/runtime')
    path.mkdir(exist_ok=False)
    for relative in ('ros','tmp','home','matplotlib','cache','ros-home'):
        (path/relative).mkdir()
    for directory in (path,*(p for p in path.iterdir() if p.is_dir())):
        probe=directory/'.write-probe'
        with probe.open('xb') as output:
            output.write(b'write-check');output.flush();os.fsync(output.fileno())
        probe.unlink()
    result={'runtime':str(path),'effective_uid':os.geteuid(),'effective_gid':os.getegid(),'write_check':'passed'}
    with (path/'runtime-check.json').open('x') as output:json.dump(result,output,indent=2)
    return result
if __name__=='__main__':print(json.dumps(prepare_runtime(sys.argv[1])))
