"""Recover only owned, journaled experiment directories whose original owner is gone."""
import json
import os
from pathlib import Path
import shutil
import time


def identity(pid):
    try: return Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[19]
    except (FileNotFoundError,PermissionError): return None


def reap(root,min_age_s=30):
    removed=[]
    for path in Path(root).glob('tfg-analysis-*'):
        if path.is_symlink() or not path.is_dir() or path.stat().st_uid!=os.getuid(): continue
        marker=path/'owner.json'
        if marker.is_symlink() or not marker.is_file() or marker.stat().st_size>2048: continue
        try: owner=json.loads(marker.read_text())
        except (ValueError,OSError): continue
        if owner.get('uid')!=os.getuid() or time.time()-owner.get('created',time.time())<min_age_s: continue
        pid=owner.get('pid')
        if type(pid) is not int or identity(pid)==owner.get('start_ticks'): continue
        shutil.rmtree(path);removed.append(path.name)
    return removed
