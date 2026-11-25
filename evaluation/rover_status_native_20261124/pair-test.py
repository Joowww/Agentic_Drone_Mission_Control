import subprocess,json
from pathlib import Path
out={}
for variant in ('restricted','standard'):
    processes={role:subprocess.Popen(['/probe-build/association_probe','/probe/'+variant+'-'+role+'.xml',role],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for role in ('publisher','subscriber')}
    rows={}
    for role,proc in processes.items():
        stdout,stderr=proc.communicate(timeout=20)
        assert proc.returncode==0,(role,stdout,stderr)
        rows[role]=json.loads(stdout.strip().splitlines()[-1])
    out[variant]=rows
Path('/export/cross-process-discovery.json').write_text(json.dumps(out,indent=2)+'\n')
assert all(v['matched']==0 for v in out['restricted'].values()),out
assert all(v['matched']==1 for v in out['standard'].values()),out
print(json.dumps(out))
