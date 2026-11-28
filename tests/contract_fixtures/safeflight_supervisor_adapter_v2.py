"""Read-only external state adapter. Never authorises, plans, or sends commands.

Version 2 adds provenance, execution/plan IDs, measurements and progress. External
claims are explicitly labelled and age independently from live MAVLink telemetry.
"""
import copy
from datetime import datetime, timezone
import math
import re
import time


def timestamp(value):
    if not isinstance(value,str):
        raise ValueError('Timestamp externo ISO 8601 obligatorio')
    try:
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        if parsed.tzinfo is None:raise ValueError()
        return parsed.timestamp()
    except ValueError:
        raise ValueError('Timestamp externo requiere fecha, hora y zona') from None


def number(value, minimum=None, maximum=None):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
        raise ValueError('Medida externa no finita')
    if minimum is not None and value<minimum or maximum is not None and value>maximum:
        raise ValueError('Medida externa fuera de rango')
    return value


class SupervisorFleetAdapter:
    def __init__(self, fleet, clock=time.time):
        self.fleet = fleet
        self.external = {}
        self.clock = clock
        self.latest_run = None
        self.latest_timestamp = None
        self.previous_runs = set()

    def ingest(self, snapshot):
        schema=snapshot.get('schema')
        if schema not in ('safeflight.supervisor-view/1','safeflight.supervisor-view/2'):
            raise ValueError('Contrato de estado del supervisor desconocido')
        version2=schema.endswith('/2')
        received=self.clock()
        run,created=snapshot.get('run_id'),None
        if version2:
            if not isinstance(run,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}',run):
                raise ValueError('run_id externo inválido')
            created=timestamp(snapshot.get('timestamp'))
            if created>received+30:
                raise ValueError('Reloj externo adelantado')
            if run in self.previous_runs or self.latest_timestamp is not None and created<=self.latest_timestamp:
                raise ValueError('Snapshot externo repetido o anterior al mostrado')
        if not isinstance(snapshot.get('vehicles'),list) or len(snapshot['vehicles'])>64:
            raise ValueError('Lista externa de vehículos inválida')
        prepared={}
        for item in snapshot['vehicles']:
            key=item['vehicle_id']
            if key not in self.fleet.vehicles and key!='rover':
                raise ValueError('Identidad externa no registrada: '+key)
            if key in prepared:
                raise ValueError('Identidad externa duplicada')
            data=dict(vehicle_id=key,state=str(item.get('state','UNKNOWN'))[:80],
                trajectory=copy.deepcopy(item.get('trajectory',[])),position=copy.deepcopy(item.get('position')),
                source='EXTERNAL_READ_ONLY',run_id=run,source_timestamp=created,received_at=received)
            if not isinstance(data['trajectory'],list) or len(data['trajectory'])>10000:
                raise ValueError('Trayectoria externa inválida')
            for point in data['trajectory']+([data['position']] if data['position'] is not None else []):
                number(point['lat'],-90,90);number(point['lon'],-180,180)
                if point.get('alt') is not None:number(point['alt'])
            if version2:
                updated=timestamp(item.get('timestamp',snapshot['timestamp']))
                if updated>created+1:raise ValueError('Vehículo posterior al snapshot externo')
                data['source_timestamp']=updated
                plan=item.get('plan')
                if plan is not None:
                    if not isinstance(plan,dict) or not isinstance(plan.get('id'),str) or not plan['id'].strip():
                        raise ValueError('Identificación del plan externo inválida')
                    if not isinstance(plan.get('sha256'),str) or not re.fullmatch(r'[0-9a-f]{64}',plan['sha256']):
                        raise ValueError('Hash SHA-256 de plan externo inválido')
                data['plan']=copy.deepcopy(plan)
                progress=item.get('progress')
                if progress is not None:
                    current,total=progress.get('waypoint_index'),progress.get('waypoint_count')
                    if type(current) is not int or type(total) is not int or not 0<=current<=total<=10000:
                        raise ValueError('Progreso externo inválido')
                    if type(progress.get('finished')) is not bool:
                        raise ValueError('Finalización externa inválida')
                    if progress['finished'] and current!=total:
                        raise ValueError('Finalización externa contradice progreso')
                data['progress']=copy.deepcopy(progress)
                for field in ('horizontal_speed_mps','vertical_up_mps','relative_altitude_m'):
                    value=item.get(field)
                    if value is not None:number(value,0 if field=='horizontal_speed_mps' else None)
                    data[field]=value
                mode=item.get('mode')
                if mode is not None and mode not in ('GUIDED','LAND','RTL','AUTO','LOITER','STABILIZE','UNKNOWN'):
                    raise ValueError('Modo externo inválido')
                armed=item.get('armed')
                if armed is not None and type(armed) is not bool:raise ValueError('Armado externo inválido')
                errors=item.get('errors',[])
                if not isinstance(errors,list) or len(errors)>100 or any(not isinstance(e,str) or len(e)>1000 for e in errors):
                    raise ValueError('Errores externos inválidos')
                data.update(mode=mode,armed=armed,errors=copy.deepcopy(errors))
            prepared[key]=data
        # Commit only after validating the entire snapshot. No local session mutates.
        self.external=prepared
        if version2:
            if self.latest_run is not None and run!=self.latest_run:self.previous_runs.add(self.latest_run)
            self.latest_run,self.latest_timestamp=run,created

    def external_view(self,key):
        result=copy.deepcopy(self.external.get(key))
        if result:
            age=self.clock()-(result['source_timestamp'] if result['source_timestamp'] is not None else result['received_at'])
            result.update(age_s=max(0,age),stale=age>5,authenticated_live_telemetry=False)
        return result

    def view(self):
        result=[]
        for key,session in self.fleet.vehicles.items():
            snap=session.manager.snapshot()
            vehicle=session.manager.link.vehicle if session.manager.link else None
            loc=vehicle.location.global_relative_frame if vehicle else None
            result.append(dict(vehicle_id=key,system_id=session.config.system_id,mode=snap.mode,
                armed=snap.armed,connected=snap.connected,control=session.manager.guard.state,
                connection_id=session.connection_id,timestamp=datetime.now(timezone.utc).isoformat(),
                position=dict(lat=loc.lat,lon=loc.lon,relative_altitude_m=loc.alt) if loc else None,
                speed=session.manager.measured_speed(),
                progress=session.manager.trajectory_controller.get_status() if session.manager.trajectory_controller else None,
                error=session.fault or session.manager.last_error,external=self.external_view(key)))
        if 'rover' in self.external:
            result.append(dict(vehicle_id='rover',external=self.external_view('rover')))
        return result
