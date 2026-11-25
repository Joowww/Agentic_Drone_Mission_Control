"""Build only; never creates or starts the operational demo container."""
import hashlib,json,subprocess,sys
from pathlib import Path
BASE='sha256:5d5de3c69e2af0a4d565e74e4637b26880f574c7db5d8f3f8b90f479983e3d66'
ALIAS='tfg-rover-demo-base:20261124'
folder=Path(__file__).resolve().parent
root=folder.parents[3]
out=root/'evaluation/rover_demo_harmonic_build_20261124';out.mkdir(exist_ok=True)
def inspect(name):return json.loads(subprocess.check_output(['docker','image','inspect',name]))[0]
base=inspect(BASE)
assert base['Id']==BASE
probe=subprocess.run(['docker','image','inspect',ALIAS],capture_output=True)
if probe.returncode==0:assert json.loads(probe.stdout)[0]['Id']==BASE,'Base alias points elsewhere'
else:subprocess.run(['docker','tag',BASE,ALIAS],check=True)
cmd=['docker','buildx','build','--progress=plain','--load','--build-context',
     'sdk=/home/joelm/TFG/ardupilot_ros2_ws','--iidfile',str(out/'image.iid'),
     '-t','tfg-rover-demo-harmonic:20261124',str(folder)]
with (out/'build.log').open('w') as log:result=subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT)
if result.returncode:
 print((out/'build.log').read_text(errors='replace')[-6000:]);sys.exit(result.returncode)
image=inspect((out/'image.iid').read_text().strip())
assert image['RootFS']['Layers'][:len(base['RootFS']['Layers'])]==base['RootFS']['Layers']
record={'image_id':image['Id'],'repo_digests':image.get('RepoDigests',[]),'base_image_id':BASE,
        'context_sha256':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir() if p.is_file()},
        'gazebo_sim_version':'8.15.0','verification':'Dockerfile RUN checks passed; no simulation started'}
(out/'build-result.json').write_text(json.dumps(record,indent=2)+'\n')
print(json.dumps(record,indent=2))
