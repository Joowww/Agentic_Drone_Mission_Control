import hashlib,json,os,re,shutil,subprocess
from pathlib import Path
out=Path('/export');out.mkdir()
record={'ros_distro':os.environ.get('ROS_DISTRO'),'simulation_started':False,'ros_initialized':False,'checks':{}}
assert record['ros_distro']=='humble'
for name in ('rover_observation_receiver','rover_observation_contract_test','rover_guid_timeout_worker'):
    binary=Path('/build')/name
    check=subprocess.run(['ldd','-r',str(binary)],capture_output=True,text=True)
    text=check.stdout+check.stderr
    assert check.returncode==0 and 'not found' not in text and 'undefined symbol:' not in text,text
    (out/(name+'.ldd.txt')).write_text(text)
    deps=sorted(set(re.findall(r'(?:=>\s+|^\s*)(/[^\s]+)',text,re.M)))
    record['checks'][name]={'sha256':hashlib.sha256(binary.read_bytes()).hexdigest(),
        'dependencies':{x:hashlib.sha256(Path(x).read_bytes()).hexdigest() for x in deps if Path(x).is_file()},'ldd_r':'passed'}
    shutil.copy2(binary,out/name)
result=subprocess.run(['/build/rover_observation_contract_test'],capture_output=True,text=True,check=True,env={**os.environ,'ROS_DOMAIN_ID':'87'})
record['contract_test']=json.loads(result.stdout.strip().splitlines()[-1]);assert record['contract_test']['ros_initialized'] is False
(out/'contract-test.stdout').write_text(result.stdout)
record['source_sha256']={str(x.relative_to('/src')):hashlib.sha256(x.read_bytes()).hexdigest() for x in Path('/src/tools').rglob('*') if x.is_file() and x.suffix in ('.cpp','.hpp','.txt')}
(out/'verification.json').write_text(json.dumps(record,indent=2)+'\n')
print(json.dumps({k:v for k,v in record.items() if k!='checks' and k!='source_sha256'},indent=2))
