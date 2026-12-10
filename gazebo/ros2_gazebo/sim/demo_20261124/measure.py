"""Offline metrics only. A passing measurement never grants an execution permission."""
import json,math,sys

def measure(rows):
    points=[r for r in rows if r.get('kind')=='odometry']
    if len(points)<3:return {'measured':False,'reason':'Insufficient odometry'}
    for p in points:
        if not all(isinstance(p.get(k),(int,float)) and math.isfinite(p[k]) for k in ('monotonic','x','y','speed','yaw')):
            raise ValueError('Nonfinite or incomplete odometry')
    frames={(p.get('frame'),p.get('child_frame')) for p in points}
    gaps=[b['monotonic']-a['monotonic'] for a,b in zip(points,points[1:])]
    if len(frames)!=1 or any(not x for x in next(iter(frames))) or any(g<=0 or g>0.25 for g in gaps):
        return {'measured':False,'reason':'Changed/unknown frame or stale/out-of-order odometry'}
    first,last=points[0],points[-1]
    initial=[p for p in points if p['monotonic']<=first['monotonic']+1]
    final=[p for p in points if p['monotonic']>=last['monotonic']-1]
    x0=sum(p['x'] for p in initial)/len(initial);y0=sum(p['y'] for p in initial)/len(initial)
    dx=last['x']-x0;dy=last['y']-y0
    yaw=first['yaw'];goal=(x0+math.cos(yaw),y0+math.sin(yaw))
    error=math.hypot(last['x']-goal[0],last['y']-goal[1])
    path=sum(math.hypot(b['x']-a['x'],b['y']-a['y']) for a,b in zip(points,points[1:]))
    stopped=(last['monotonic']-final[0]['monotonic']>=0.9 and all(0<=p['speed']<0.05 for p in final))
    stationary=(initial[-1]['monotonic']-first['monotonic']>=0.9 and all(0<=p['speed']<0.05 for p in initial))
    return {'measured':True,'initial_xy':[x0,y0],'final_xy':[last['x'],last['y']],
            'goal_xy':list(goal),'displacement_m':math.hypot(dx,dy),'path_length_m':path,
            'goal_error_m':error,'final_speed_mps':last['speed'],'stopped':stopped,
            'measurement_pass':stationary and stopped and error<=0.15 and 0.85<=math.hypot(dx,dy)<=1.15,
            'note':'Odometry evidence only; correlate with Gazebo pose, MAVLink and authorized trial boundaries.'}
if __name__=='__main__':
    with open(sys.argv[1]) as f:print(json.dumps(measure([json.loads(x) for x in f if x.strip()]),indent=2))
