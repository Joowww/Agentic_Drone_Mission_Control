from pathlib import Path,PurePosixPath
from concurrent.futures import ThreadPoolExecutor
import subprocess,tarfile,io,json,hashlib
work=Path('/tmp/rover-r1-adoption-20261120');cid=json.loads((work/'container-config.json').read_text())['container']['Id'];dest=work/'startup-hooks';dest.mkdir(exist_ok=True);rows={}
def fetch(name):
 r=subprocess.run(['docker','cp',cid+':'+name,'-'],capture_output=True,timeout=15)
 row={'path':name,'returncode':r.returncode}
 if r.returncode:row['diagnostic']=r.stderr.decode(errors='replace')[:200];return row,None
 a=tarfile.open(fileobj=io.BytesIO(r.stdout),mode='r:*');files=[m for m in a.getmembers() if m.isfile()]
 if len(files)!=1 or files[0].size>1024*1024:row['status']='UNSUPPORTED_ARCHIVE';return row,None
 raw=a.extractfile(files[0]).read();target=dest/name.lstrip('/');target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw);row.update(sha256=hashlib.sha256(raw).hexdigest(),size=len(raw));return row,raw
packages=[p.name for p in (work/'startup-index/opt/ros/humble/share/ament_index/resource_index/packages').rglob('*') if p.is_file()]
pending={f'/opt/ros/humble/share/{p}/package.dsv' for p in packages};contents={}
with ThreadPoolExecutor(max_workers=8) as pool:
 for _ in range(12):
  pending-=rows.keys()
  if not pending:break
  current=sorted(pending);pending=set()
  for row,raw in pool.map(fetch,current):
   name=row['path'];rows[name]=row
   if raw is not None:
    contents[name]=raw.decode(errors='replace')
    if name.endswith('.dsv'):
     for line in contents[name].splitlines():
      if line.startswith('source;'):
       target=line.split(';',1)[1]
       if not target.startswith('/'):target='/opt/ros/humble/'+target
       if not str(PurePosixPath(target)).startswith('/opt/ros/humble/'):row['unsupported_source']=target;continue
       pending.add(target)
       if target.endswith(('.sh','.bash')):pending.add(target.rsplit('.',1)[0]+'.dsv')
   elif name.endswith('/package.dsv'):
    pending.update(name[:-3]+ext for ext in ('sh','bash'))
  (work/'startup-hook-progress.json').write_text(json.dumps({'queried':len(rows),'remaining':len(pending)}))
 else:raise RuntimeError('Unexpected recursive hook chain')
# Preserve source text and manifest, never execute the copied generator or scripts.
commands=[]
for name,text in contents.items():
 for n,line in enumerate(text.splitlines(),1):
  if any(token in line.lower() for token in ('ros2 launch','sim_vehicle','ardurover','arducopter','gz sim','gazebo','supervisord','systemctl','nohup','& disown')) and not line.lstrip().startswith('#'):
   commands.append({'path':name,'line':n,'text':line})
report={'read_only':True,'package_count':len(packages),'queried_paths':len(rows),'files_read':len(contents),'records':list(rows.values()),'direct_vehicle_launch_matches':commands,'shell_hook_paths':[name for name in contents if name.endswith(('.sh','.bash'))],'code_executed':False}
(work/'startup-hooks.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({key:report[key] for key in ('package_count','queried_paths','files_read','direct_vehicle_launch_matches')},indent=2))
