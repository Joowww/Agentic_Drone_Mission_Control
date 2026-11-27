"""Evidence dossiers with checked references and explicit gaps. Never synthesize historical events."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path

REPO=Path(__file__).resolve().parents[3]
OLD=Path('evaluation/functional_integration_20261127')
STAGES=('request','interpretation','plan','mcp_analysis','validation','decision','execution','telemetry','report')


def digest(raw):return hashlib.sha256(raw).hexdigest()


class Evidence:
    def __init__(self,repo=REPO):self.repo=repo

    def ref(self,path,*,pointer=None,meaning=None):
        path=Path(path);p=path if path.is_absolute()else self.repo/path
        raw=p.read_bytes()
        record=dict(path=str(path),sha256=digest(raw),bytes=len(raw),pointer=pointer,meaning=meaning)
        if pointer is not None:
            obj=json.loads(raw)
            for key in pointer.strip('/').split('/')if pointer else []:
                obj=obj[int(key)]if isinstance(obj,list)else obj[key.replace('~1','/').replace('~0','~')]
            # Preserve exact referenced values, do not interpret undocumented state names.
            record['value']=obj
        return record


def stage(status,refs=(),note=None):return dict(status=status,evidence=list(refs),note=note)


def missing(note='No recorded evidence found in the selected immutable bundle.'):
    return stage('NOT_RECORDED',note=note)


def build(out,coordination_root,repo=REPO):
    if out.exists():raise FileExistsError('new lineage directory required')
    out.mkdir(parents=True);e=Evidence(repo);runs=[]
    historical=Path('evaluation/rover_ai_plan_hermes_eetac_20261125')
    route=Path('evaluation/rover_plan_route_start_20261126T065054Z/route-record.json')
    r=json.loads((repo/route).read_bytes());proof=OLD/'recorded-plan-proof/proof.json'
    rover=dict(execution_id=r['lifecycle_id'],id_provenance='native lifecycle_id',mission_id=r['mission_id'],
        kind='RECORDED_GAZEBO_ROVER',state=r['verdict'],state_authority=e.ref(route,pointer='/verdict'),
        caveat='PLAN_MISSION_COMPLETED is preserved separately from lifecycle closure outcome; neither is rewritten.',
        stages={
          'request':stage('OBSERVED',[e.ref(historical/'mission/request.json')]),
          'interpretation':stage('PARTIAL',[e.ref(historical/'execution/report.json',pointer='/ai')],
                                'Recorded AI provenance; no missing model messages or token usage inferred.'),
          'plan':stage('OBSERVED',[e.ref(historical/'mission/rover.plan'),e.ref(historical/'mission/manifest.json')]),
          'mcp_analysis':stage('POSTHOC',[e.ref(proof)],'Later read-only analysis of matching plan hash; NOT an original pre-execution MCP validation.'),
          'validation':stage('OBSERVED',[e.ref(historical/'mission/proposal.json'),e.ref(historical/'mission/langgraph-trace.jsonl')]),
          'decision':stage('OBSERVED',[e.ref(historical/'mission/decisions.json')]),
          'execution':stage('OBSERVED',[e.ref(route),e.ref(historical/'execution/report.json')]),
          'telemetry':stage('OBSERVED',[e.ref(OLD/'telemetry/rover/metrics.json')],'Export references original immutable trace SHA; GPS and odometry retain distinct rates.'),
          'report':stage('OBSERVED',[e.ref(historical/'execution/report.json')])})
    execution=json.loads((repo/historical/'execution/report.json').read_bytes())
    rover['original_execution_vehicles']=execution['vehicles']
    rover['links']=[dict(source='plan',target='execution',basis='recorded plan_sha256',plan_sha256=r['plan_sha256']),
                    dict(source='plan',target='mcp_analysis',basis='matching byte hash; analysis occurred AFTER execution',causal_preflight=False)]
    runs.append(rover)
    incident=Path('evaluation/safeflight_gui_flight_20261126_P1P4/INCIDENT.md')
    metrics=OLD/'telemetry/copter/metrics.json';cm=json.loads((repo/metrics).read_bytes())
    runs.append(dict(execution_id='tlog-sha256:'+cm['source']['source_sha256']+':window-1360-1420',
        id_provenance='derived dossier ID, no native execution UUID recorded',kind='RECORDED_ARDUCOPTER_SITL',
        state='INTERRUPTED_WITHOUT_LAND_DISARM',state_authority=e.ref(incident),final_armed=cm['final_armed'],
        stages=dict(request=missing('No original operator request text recorded.'),interpretation=missing(),
            plan=stage('PARTIAL',[e.ref(metrics,pointer='/planned_waypoints_wgs84')],'Observed GUIDED setpoints, not a QGC plan.'),
            mcp_analysis=missing('No evidence of MCP analysis for this flight.'),validation=missing('Incident report is not a logged preflight validation chain.'),
            decision=stage('PARTIAL',[e.ref(incident)],'Documented history; no structured supervisor decision log.'),
            execution=stage('OBSERVED',[e.ref(incident)]),telemetry=stage('OBSERVED',[e.ref(metrics)]),
            report=stage('OBSERVED',[e.ref(incident)])),
        links=[dict(source='plan',target='telemetry',basis='setpoints and observations from the same hash-verified TLOG window')]))
    auto=Path('evaluation/safeflight_sitl_20261126T194805Z_full/results.json');a=json.loads((repo/auto).read_bytes())
    idx=lambda text:next(i for i,s in enumerate(a['steps'])if s['step']==text)
    land=idx('F5 landed and disarmed (autopilot)');validation=idx('F0 isolation: link proves ArduPilot SITL, local senders only, one autopilot')
    arrivals=idx('F2 drawn 3-point trajectory followed to the end')
    runs.append(dict(execution_id='harness-sha256:'+digest((repo/auto).read_bytes())+':phase-F',
        id_provenance='derived ID for phase F; whole report also includes separate T and L flights',
        kind='RECORDED_ARDUCOPTER_SITL_HARNESS',state='LAND_DISARM_CONFIRMED_IN_HARNESS_REPORT',
        state_authority=e.ref(auto,pointer=f'/steps/{land}'),final_armed=a['flight_metrics']['final_armed'],
        caveat='Harness telemetry summaries, not a raw MAVLink trace. LAND/DISARM does not demonstrate the unresolved GCS failsafe.',
        stages=dict(request=stage('PARTIAL',[e.ref(auto,pointer='/phase')],'Harness configuration, not an operator natural-language request.'),
          interpretation=missing(),plan=stage('PARTIAL',[e.ref(auto,pointer=f'/steps/{arrivals}')],'Named three-point route and observed arrivals; original planned target coordinates absent.'),
          mcp_analysis=missing('This automatic harness did not record an MCP planning analysis.'),
          validation=stage('OBSERVED',[e.ref(auto,pointer=f'/steps/{validation}')]),
          decision=stage('PARTIAL',[e.ref(auto,pointer='/guard_audit')],'Recorded control guard decisions; no inferred mapping between different clocks.'),
          execution=stage('OBSERVED',[e.ref(auto,pointer=f'/steps/{land}')]),
          telemetry=stage('SUMMARY_ONLY',[e.ref(auto,pointer='/flight_metrics')],'No raw flight telemetry in this selected bundle.'),
          report=stage('OBSERVED',[e.ref(auto)])),links=[]))
    coordination_root=Path(coordination_root)
    if not coordination_root.is_absolute():coordination_root=repo/coordination_root
    case=next(c for c in json.loads((coordination_root/'results.json').read_bytes())if c['case']=='complete')
    run_path=Path(case['run_dir'])/'run.json';run_path=run_path if run_path.is_absolute()else repo/run_path
    run=json.loads(run_path.read_bytes());mission=OLD/'mcp/mission'
    def relative(p):
        try:return p.relative_to(repo)
        except ValueError:return p
    multi=dict(execution_id=run['execution_id'],id_provenance='native execution_id',mission_id=run['mission_id'],
        kind='SIMULATED_ADAPTER',state=run['global'],state_authority=e.ref(relative(run_path),pointer='/global'),
        stages=dict(request=stage('OBSERVED',[e.ref(mission/'request.json')]),
          interpretation=stage('OBSERVED',[e.ref(mission/'proposal.json',pointer='/intent')],'Deterministic recorded interpretation; no model call claimed.'),
          plan=stage('OBSERVED',[e.ref(mission/'manifest.json')]),
          mcp_analysis=stage('OBSERVED',[e.ref(OLD/'mcp/demo.json',pointer='/planning/experimental_analysis')],'Previously recorded MCP analysis for the same mission and byte hashes, not a new call in this run.'),
          validation=stage('OBSERVED',[e.ref(mission/'proposal.json',pointer='/vehicle_validation')]),
          decision=stage('OBSERVED',[e.ref(relative(run_path),pointer='/decisions')]),
          execution=stage('OBSERVED',[e.ref(relative(run_path))]),
          telemetry=stage('OBSERVED',[e.ref(relative(run_path.parent/f'{vid}.trace.jsonl'))for vid in run['vehicles']],
                          'Kinematic samples at 1 Hz; no measured aircraft sensors.'),
          report=stage('OBSERVED',[e.ref(relative(run_path))])),
        links=[dict(source='plan',target='execution',basis='per-vehicle plan SHA and mission_id',
                    hashes={k:v['plan_sha256']for k,v in run['vehicles'].items()})for _ in [0]])
    request=json.loads((repo/mission/'request.json').read_bytes())
    proposal=json.loads((repo/mission/'proposal.json').read_bytes())
    manifest=json.loads((repo/mission/'manifest.json').read_bytes())
    mcp=json.loads((repo/OLD/'mcp/demo.json').read_bytes())['planning']
    plan_hashes={v['vehicle_id']:v['plan']['sha256']for v in manifest['vehicles']}
    analysis_hashes={v['vehicle_id']:v['plan_hash']for v in mcp['experimental_analysis']}
    intent_bytes=json.dumps(proposal['intent'],sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
    multi['binding_checks']=dict(request_text=request['text']==proposal['text'],
        interpretation_hash=digest(intent_bytes)==manifest['intent_sha256'],
        mission_identity=manifest['mission_id']==proposal['mission_id']==mcp['mission_id']==run['mission_id'],
        analysis_plan_hashes=plan_hashes==analysis_hashes,
        execution_plan_hashes=plan_hashes=={k:v['plan_sha256']for k,v in run['vehicles'].items()},
        telemetry_hashes=all(digest((run_path.parent/name).read_bytes())==value for name,value in run['files_sha256'].items()))
    multi['recorded_order_note']='Primary supervisor validation preceded the experimental MCP analysis. Document relations below are not newly inferred historical events.'
    multi['links'] += [dict(source=a,target=b,basis=basis,kind='DOCUMENT_RELATION')for a,b,basis in [
        ('request','interpretation','identical recorded request text'),
        ('interpretation','plan','manifest intent SHA-256'),
        ('plan','validation','manifest/proposal vehicle validation, same mission_id'),
        ('validation','mcp_analysis','same per-vehicle plan hashes; primary validation occurred first'),
        ('mcp_analysis','decision','same mission/plan; no approval is inferred from analysis'),
        ('decision','execution','recorded approval IDs and vehicle hashes in execution decisions'),
        ('execution','telemetry','trace hashes in run.json'),
        ('telemetry','report','same run.json and exact recorded telemetry hashes')]]
    if not all(multi['binding_checks'].values()):raise ValueError('inconsistent mission lineage bindings')
    runs.append(multi)
    for run in runs:
        run['dossier_id']='dossier-'+digest(run['execution_id'].encode())[:16]
        run['coverage']={status:sum(s['status']==status for s in run['stages'].values())
                         for status in ('OBSERVED','PARTIAL','POSTHOC','SUMMARY_ONLY','NOT_RECORDED')}
        (out/(run['dossier_id']+'.json')).write_text(json.dumps(run,indent=2,sort_keys=True)+'\n')
    index=dict(schema='tfg.mission-lineage/1',stages=STAGES,runs=runs,
               interpretation='Retrospective evidence index, NOT new historical events. Available stages and missing links remain explicit; states are preserved from each source.')
    (out/'index.json').write_text(json.dumps(index,indent=2,sort_keys=True)+'\n')
    lines=['# Trazabilidad de evidencias','',index['interpretation'],'','| Ejecución | Estado | '+' | '.join(STAGES)+' |',
           '|---|---|'+'---|'*len(STAGES)]
    for run in runs:lines.append('| '+run['kind']+' | '+run['state']+' | '+' | '.join(run['stages'][s]['status']for s in STAGES)+' |')
    lines+=['','POSTHOC no se cuenta como validación previa. SUMMARY_ONLY no representa telemetría cruda. PARTIAL no demuestra causalidad completa.',
            '', 'El multivehículo enlaza la cadena documental completa por misión/hash, con datos SIMULATED_ADAPTER. Las cadenas históricas mantienen sus huecos.']
    (out/'README.md').write_text('\n'.join(lines)+'\n');return index


def verify(index,repo=REPO):
    issues=[]
    for run in index['runs']:
        if run.get('binding_checks')and not all(run['binding_checks'].values()):issues.append('mission binding mismatch')
        if set(run['stages'])!=set(STAGES):issues.append('stage set')
        for stage_name,s in run['stages'].items():
            if s['status']=='NOT_RECORDED' and s['evidence']:issues.append('invented evidence for gap')
            for ref in s['evidence']+[run['state_authority']]:
                p=Path(ref['path']);p=p if p.is_absolute()else repo/p
                if not p.is_file()or digest(p.read_bytes())!=ref['sha256']:issues.append(str(p))
                if ref.get('pointer')is not None:
                    observed=Evidence(repo).ref(ref['path'],pointer=ref['pointer'])['value']
                    if observed!=ref['value']:issues.append('pointer value mismatch')
    return issues


def main():
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('--coordination',type=Path,required=True);a=p.parse_args()
    r=build(a.out,a.coordination);problems=verify(r)
    print(json.dumps(dict(executions=len(r['runs']),integrity_errors=problems)))
    raise SystemExit(bool(problems))


if __name__=='__main__':main()
