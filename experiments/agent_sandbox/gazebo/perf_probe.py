"""Read-only Linux /proc CPU/RSS sampling; offline Gazebo RTF from recorded JSONL stats.

Supply explicit PIDs: no process discovery, signals, container operations or flight commands.
CPU 100% is one fully occupied core. RTF uses deltas of Gazebo sim_time / real_time, excluding pauses.
"""
from __future__ import annotations
import argparse
import csv
import json
import os
from pathlib import Path
import statistics
import time


def sample(pid):
    p=Path('/proc')/str(pid)
    if p.stat().st_uid!=os.getuid():raise ValueError('only same-user process sampling allowed')
    # comm can contain spaces/parentheses; fields following the last ')' start at field 3.
    fields=(p/'stat').read_text().rsplit(')',1)[1].split()
    return dict(pid=pid,start_ticks=int(fields[19]),cpu_s=(int(fields[11])+int(fields[12]))/os.sysconf('SC_CLK_TCK'),
                rss_kib=int(fields[21])*os.sysconf('SC_PAGE_SIZE')/1024)


def _seconds(value):
    if isinstance(value,(int,float)):return float(value)
    return value['sec']+value.get('nsec',0)/1e9


def rtf(records):
    values=[];skipped=0
    for a,b in zip(records,records[1:]):
        real=_seconds(b['real_time'])-_seconds(a['real_time']);sim=_seconds(b['sim_time'])-_seconds(a['sim_time'])
        if real<=0 or sim<=0 or b.get('paused',False):skipped+=1;continue
        values.append(sim/real)
    return dict(samples=len(values),skipped_intervals=skipped,median=statistics.median(values)if values else None,
                minimum=min(values)if values else None,maximum=max(values)if values else None,
                source='recorded Gazebo real_time and sim_time; no extrapolation')


def measure(pids,out,*,duration_s=10,interval_s=.5,stats=None):
    if not pids or not 0<duration_s<=600 or not .05<=interval_s<=10:raise ValueError('bounded explicit sampling required')
    out=Path(out);out.mkdir(parents=True,exist_ok=False);rows=[];previous={};errors=[]
    start=time.monotonic()
    while time.monotonic()-start<duration_s:
        now=time.monotonic()
        for pid in pids:
            try:row=sample(pid)
            except (OSError,ValueError) as exc:
                errors.append(dict(pid=pid,error=type(exc).__name__));continue
            old=previous.get(pid)
            if old and old['start_ticks']!=row['start_ticks']:
                errors.append(dict(pid=pid,error='PID_REUSED'));continue
            row.update(time_s=now-start,cpu_percent=100*(row['cpu_s']-old['cpu_s'])/(now-old['at']) if old else None)
            previous[pid]=dict(row,at=now);rows.append(row)
        time.sleep(min(interval_s,max(0,duration_s-(time.monotonic()-start))))
    with (out/'resources.csv').open('w',newline='')as f:
        w=csv.DictWriter(f,fieldnames=['time_s','pid','start_ticks','cpu_s','cpu_percent','rss_kib']);w.writeheader();w.writerows(rows)
    summary=dict(schema='tfg.gazebo.performance/1',duration_s=time.monotonic()-start,pids=pids,samples=len(rows),errors=errors,
        peak_rss_kib=max((r['rss_kib']for r in rows),default=None),
        rtf=rtf([json.loads(l)for l in Path(stats).read_text().splitlines()if l.strip()]) if stats else None,
        rtf_note='absent unless actual captured Gazebo stats provided; CPU/RSS sampling alone does not measure RTF')
    (out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n');return summary


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--pid',type=int,action='append',required=True)
    p.add_argument('--out',type=Path,required=True);p.add_argument('--duration-s',type=float,default=10)
    p.add_argument('--interval-s',type=float,default=.5);p.add_argument('--stats-jsonl',type=Path);a=p.parse_args()
    print(json.dumps(measure(a.pid,a.out,duration_s=a.duration_s,interval_s=a.interval_s,stats=a.stats_jsonl)))


if __name__=='__main__':main()
