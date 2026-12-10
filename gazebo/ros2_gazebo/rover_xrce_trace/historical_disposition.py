"""Historical diagnostic disposition with explicit, metadata-only project integration.

No start/stop/ROS/control path. Dry-run reads under existing project locks;
apply-reviewed writes a separate audit only. Authorization is a scope declaration,
not authenticated human identity. OfflineDisposition remains a /tmp test harness.
"""
from copy import deepcopy
from contextlib import ExitStack
import hashlib
import json
import os
import stat
from pathlib import Path

from ros2_gazebo.pin_names import pin_path
import time

from ros2_gazebo import vehicle_execution_lock as locks
from .session_precheck import closure_archive_reference, verified_closure_archive, classify_last_session, HISTORICAL_OWNER, FAILED_OWNER, HISTORICAL_MANIFEST, FAILED_MANIFEST

CLASS = 'HISTORICAL_INFRASTRUCTURE_CLOSED_DIAGNOSTICS_INCOMPLETE'
SUCCESSOR_SCHEMA='tfg.diagnostic-disposition/4'
SUCCESSOR_PROTOCOL='EXACT_CONSUMER_SUCCESSOR_V1'
RESOURCE_READER_SUCCESSOR_PROTOCOL='PRESENT_RESOURCE_READER_SUCCESSOR_V1'
RESOURCE_READER_PIN='tools/rover_xrce_trace/present_resources.py'
RESOURCE_READER_LEGACY_SHA256='23550ccfd411ed14aa7b24fe44cf7e2ac80e7a9751c526a6ff0c4c99b1d721c7'
RESOURCE_READER_CURRENT_SHA256='5263992ccfb486f9dbfcc95d9c74c9f9575a1963d4ff22951060988c0627ed22'
RESOURCE_READER_INTRODUCER='d53f508ea312c4cd63d916a31890299ae35a4090'
RESOURCE_READER_REASON='Classify TCP states explicitly; retain TIME_WAIT as unavailable cooldown'
PROCESS_READER_SUCCESSOR_PROTOCOL = 'ROVER_PROCESS_READERS_SUCCESSOR_V2'
PROCESS_READER_V1_REVISIONS = {'simulation/ros2_gazebo/scripts/sim_processes.py': {'from_sha256': '291e9a675e9a41b09e08a1163f27cd2ee59770c11c38434c4214af20c06d144a', 'to_sha256': '1eefbb427ddd7afd0345f4130c60d1837e29498836681120de7925beb19e9a92', 'archive': 'tools/rover_xrce_trace/reader_compat/process_readers_v1/sim_processes.py'}, 'simulation/ros2_gazebo/scripts/start_sim_backend.sh': {'from_sha256': 'a02843cb0bd280b230bb04919253701dab536bd0c91ec31028aef2141f7c2dc7', 'to_sha256': '660e27bfcaa0d6f44874f59ba115b86db580814f5513d3a934356130057257e4', 'archive': 'tools/rover_xrce_trace/reader_compat/process_readers_v1/start_sim_backend.sh'}}
PROCESS_READER_V2_REVISIONS = {'simulation/ros2_gazebo/scripts/sim_processes.py': {'from_sha256': '291e9a675e9a41b09e08a1163f27cd2ee59770c11c38434c4214af20c06d144a', 'to_sha256': 'd4316a861b1b460c71527e9ccb3e8a897fcaac80f568046afa86215545c0f92d', 'archive': 'tools/rover_xrce_trace/reader_compat/process_readers_v1/sim_processes.py'}, 'simulation/ros2_gazebo/scripts/start_sim_backend.sh': {'from_sha256': 'a02843cb0bd280b230bb04919253701dab536bd0c91ec31028aef2141f7c2dc7', 'to_sha256': '660e27bfcaa0d6f44874f59ba115b86db580814f5513d3a934356130057257e4', 'archive': 'tools/rover_xrce_trace/reader_compat/process_readers_v1/start_sim_backend.sh'}}
PROCESS_READER_REVISIONS = {'simulation/ros2_gazebo/scripts/sim_processes.py': {'from_sha256': '291e9a675e9a41b09e08a1163f27cd2ee59770c11c38434c4214af20c06d144a', 'to_sha256': 'cd06f0208e9d5dfab74863b0934598a74d7766bfc69e2be6a4fcd1a2d2e3e6e2', 'archive': 'tools/rover_xrce_trace/reader_compat/process_readers_v1/sim_processes.py'}, 'simulation/ros2_gazebo/scripts/start_sim_backend.sh': {'from_sha256': 'a02843cb0bd280b230bb04919253701dab536bd0c91ec31028aef2141f7c2dc7', 'to_sha256': 'e39abc647798e784b95b2f22cde3894abfa5e393bff5281d51c568678c9af44e', 'archive': 'tools/rover_xrce_trace/reader_compat/process_readers_v1/start_sim_backend.sh'}}
# A host reboot necessarily changes these execution facts and nothing else.
# Persistent container identity, history, proof, effects and flags stay exact.
BOOT_SUCCESSOR_PROTOCOL='HOST_BOOT_RECOVERY_SUCCESSOR_V1'
BOOT_FIELDS=('host_boot_id','environment_execution','resource_context','reader_hashes')
# Besides the consumer pin, only the profile catalogue may be revised (new profiles).
# Process/resource/backend readers stay fixed. Every revision needs a new exact authorization.
REVISABLE_PINS=('tools/rover_xrce_trace/historical_disposition.py','tools/simulation_profiles.py')
SUCCESSOR_PIN='tools/rover_xrce_trace/historical_disposition.py'
# Reviewed predecessor implementation, not a descriptor/UUID exemption.
SUCCESSOR_FROM='0b9ba1a91a3c09fa0a6d379051a5872e5eb6079c305263af33e26f3d27afed24'
FRESHNESS_READER_PIN='tools/rover_xrce_trace/present_recovery.py'  # historical pin key
FRESHNESS_READER_V1='89cf799cf21817103c16f8361b2f4f51ee33b9e841a7f9ca06c1516ee3fdcfd9'
FRESHNESS_READER_V2='4fbf840b0207341e92186fe17e2b3d1d593b4737d553de62d6042139ac4aa672'


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def _dependency_bytes(path):
    """A byte binding, never permission failure/symlink interpreted as absence."""
    before=os.lstat(path)
    if not stat.S_ISREG(before.st_mode):raise ValueError('Unsafe preparation dependency')
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW),'rb') as f:
        raw=f.read();during=os.fstat(f.fileno())
    after=os.lstat(path);key=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
    if key(before)!=key(during) or key(before)!=key(after) or len(raw)!=before.st_size:
        raise ValueError('Preparation dependency changed during read')
    return raw


def _dependency_directory(path):
    if not os.path.lexists(path):return None
    before=os.lstat(path)
    if not stat.S_ISDIR(before.st_mode):raise ValueError('Unsafe preparation directory')
    with os.scandir(path) as entries:names=sorted(e.name for e in entries)
    after=os.lstat(path)
    if (before.st_dev,before.st_ino,before.st_mtime_ns)!=(after.st_dev,after.st_ino,after.st_mtime_ns):
        raise ValueError('Preparation directory changed while enumerating')
    return names


def _preparation_binding(store,prior,protected,reader_pins):
    """Retain verified immutable facts, with complete byte/directory dependencies."""
    from .present_recovery import host_clock_context
    original={k:v for k,v in prior.items() if k not in ('consumer_successor','consumer_chain')}
    if prior.get('status') not in ('NOT_ATTEMPTED','DISPOSED_DIAGNOSTICALLY_INCOMPLETE'):
        raise ValueError('Historical preparation is uncertain')
    locations=([(store.root,original),*[(store.root/'revisions'/r['scope_sha256'],r) for r in prior.get('consumer_chain',[])]]
               if prior['status']!='NOT_ATTEMPTED' else [])
    files={str(path):hashlib.sha256(raw).hexdigest() for path,raw in protected.items()}
    directories={}
    for folder,record in locations:
        directories[str(folder)]=_dependency_directory(folder)
        for name,expected in [('intent.json',record),('originals.json',record['scope'])]:
            path=folder/name;raw=_dependency_bytes(path)
            if json.loads(raw)!=expected:raise ValueError('Validated audit changed before binding')
            files[str(path)]=hashlib.sha256(raw).hexdigest()
    directories[str(store.root/'revisions')]=_dependency_directory(store.root/'revisions')
    if not locations:directories[str(store.root)]=_dependency_directory(store.root)
    return {'files':files,'directories':directories,'reader_pins':reader_pins,'clock_context':host_clock_context()}


def _validate_preparation(binding):
    from .present_recovery import reader_hashes,host_clock_context
    if binding['clock_context']!=host_clock_context():raise ValueError('Preparation host/clock identity changed')
    if binding['reader_pins']!=reader_hashes():raise ValueError('Prepared reader sources changed')
    for path,sha in binding['files'].items():
        if hashlib.sha256(_dependency_bytes(path)).hexdigest()!=sha:raise ValueError('Prepared protected/audit bytes changed')
    for path,names in binding['directories'].items():
        if _dependency_directory(path)!=names:raise ValueError('Prepared audit directory changed')


def _guard_final_commit(current,report,clock):
    from .present_recovery import FINAL_HOST_WINDOW,host_clock_context
    window=current.get('host_acquisition',{})
    if window.get('basis')!=FINAL_HOST_WINDOW:return # historical V1 path retains its original contract
    _validate_preparation(current['_preparation_binding'])
    end=clock();age=end-window['started_monotonic']
    if (host_clock_context()!=window['clock_context'] or not 0<=age<=3
            or report.get('status')!='DRY_RUN_ELIGIBLE'):
        raise ValueError('Final acquisition expired/changed before persistence')
    report['current_review'].update(commit_checked_monotonic=end,commit_window_s=age)


def dry_run(records, current=None, *, now=None, clock=None):
    """Pure assessment; no locks/files/processes created, even when evidence fails."""
    if records.get('recovery_basis'):
        from .present_recovery import BASIS,review
        if records['recovery_basis']!=BASIS:
            return {'status':'BLOCKED','reason':'Unknown recovery basis','opening_authorized':False}
        report=review(records,current or {},now=now,clock=clock)
        if current and current.get('consumer_predecessor') is not None:
            return _successor_report(report,current,now=now,clock=clock)
        return report
    now = (clock or time.monotonic)() if now is None else now
    required = {'target','start_operation','stop_operation','environment_reference',
                'environment','inventory','selection','launch','monitor'}
    current = current or {}
    observed = current.get('environment_observation')
    missing = sorted(required - records.keys())
    state = observed.get('status', 'UNKNOWN') if isinstance(observed, dict) else None
    if missing or (state is not None and state != 'ACTIVE'):
        reason = ('Current environment is ' + state + '; inventory unavailable'
                  if state is not None and state != 'ACTIVE' else
                  'Incomplete current records: ' + ', '.join(missing))
        return {'status':'BLOCKED', 'reason':reason,
                'classification':{'status':'BLOCKED','reason':reason},
                'conditions':{'reader_complete':False}, 'unknown_fields':missing,
                'current':current, 'environment_status':state or 'UNKNOWN',
                'opening_authorized':False,'movement_authorized':False,
                'source_association_verified':False}
    classification = classify_last_session(**records)
    conditions = {'historical_proof': classification.get('pointer_classification') == CLASS}
    current = current or {}
    conditions.update({
        'fresh_observation': (type(current.get('observed_monotonic')) in (int,float)
                              and 0 <= now-current['observed_monotonic'] <= 3),
        'reader_complete': current.get('complete') is True,
        'no_restrictions': current.get('restriction', 'UNKNOWN') is None,
        'no_guards': current.get('guards') == {},
        'no_other_sessions': current.get('other_sessions') == [],
        'no_host_processes': current.get('host_processes') == [],
        'host_identity_known': bool(current.get('host_boot_id')),
    })
    from .session_precheck import PROTECTED_FAILED_LAYOUT, OPERATIONAL_LAYOUT, FUNCTION_SESSION_LAYOUT
    if (isinstance(records.get('historical_evidence'),dict)
            and records['historical_evidence'].get('layout') in {PROTECTED_FAILED_LAYOUT,OPERATIONAL_LAYOUT,FUNCTION_SESSION_LAYOUT}
            and classification.get('pointer_classification')==CLASS):
        # This archive proves recorded cleanup, not historical resource freshness.
        # Never offer a V2 scope that could not be consumed by its own verifier.
        return {'status':'BLOCKED','conditions':conditions,'classification':classification,
                'scope':None,'scope_sha256':None,'required_review_protocol':'CURRENT_RESOURCE_REVIEW_V1',
                'opening_authorized':False,'movement_authorized':False,'source_association_verified':False}
    # Classification independently checks container processes, boot, environment,
    # descriptor and operation identities. Observation provenance remains a reader duty.
    generic=isinstance(records.get('historical_evidence'),dict) and records['historical_evidence'].get('kind')=='VERIFIED_CLOSURE_ARCHIVE_V2'
    if generic:
        payload={'protocol':'CLOSURE_DISPOSITION_V2','historical':{k:deepcopy(records[k]) for k in
            ('target','start_operation','stop_operation','environment_reference','selection','launch','monitor')},
            'proof':deepcopy(records['historical_evidence'])}
    else:
        payload = deepcopy({k:v for k,v in records.items() if k!='historical_evidence'})
        payload['historical_manifest_sha256'] = FAILED_MANIFEST if records['target']['descriptor']['lifecycle_id']==FAILED_OWNER else HISTORICAL_MANIFEST
        payload['current'] = {k:v for k,v in current.items() if k not in ('observed_monotonic','sources','environment_observation')}
    return {'status':'DRY_RUN_ELIGIBLE' if all(conditions.values()) else 'BLOCKED',
            'conditions':conditions,'unknown_fields':[k for k in (
                'observed_monotonic','complete','restriction','guards','other_sessions',
                'host_processes','host_boot_id') if k not in current],
            'classification':classification, 'scope_sha256':digest(payload),
            'scope':payload,'current_execution_fingerprint':digest({'environment':records.get('environment'),'boot':records.get('inventory',{}).get('boot_id'),'current':{k:v for k,v in current.items() if k not in ('observed_monotonic','sources','environment_observation')}}),'movement_authorized':False,'source_association_verified':False,
            'opening_authorized':False}


def _verified_resource_reader_transition():
    """Bind the one reviewed reader change to exact old/new source bytes."""
    root=Path(__file__).resolve().parents[3]
    legacy=root/'gazebo/ros2_gazebo/rover_xrce_trace/reader_compat/present_resources_v1.py'
    current=root/pin_path(RESOURCE_READER_PIN)
    try:
        legacy_sha=hashlib.sha256(legacy.read_bytes()).hexdigest()
        current_sha=hashlib.sha256(current.read_bytes()).hexdigest()
    except OSError as exc:
        raise ValueError('Present-resource reader source bytes are unavailable') from exc
    if legacy_sha!=RESOURCE_READER_LEGACY_SHA256 or current_sha!=RESOURCE_READER_CURRENT_SHA256:
        raise ValueError('Present-resource reader source bytes are not the reviewed versions')
    return {'protocol':RESOURCE_READER_SUCCESSOR_PROTOCOL,
            'pin':RESOURCE_READER_PIN,
            'from_sha256':legacy_sha,'to_sha256':current_sha,
            'introduced_by_commit':RESOURCE_READER_INTRODUCER,
            'reason':RESOURCE_READER_REASON,
            'compatibility':'Historical schema /1 and wire schema /2 remain explicitly readable'}


RELOCATION_TABLE='gazebo/ros2_gazebo/rover_xrce_trace/reader_compat/relocation_2026_12_10/revisions.json'


def _verified_relocation_transition():
    """Reviewed package move: each reader's pre-move bytes are archived and must
    hash to from_sha256, and its current bytes must hash to to_sha256. Nothing else
    may differ; any other change still needs its own reviewed transition."""
    root=Path(__file__).resolve().parents[3]
    try:
        table=json.loads((root/RELOCATION_TABLE).read_bytes())
        rows=table['readers']
        for key,row in rows.items():
            if (row['path']!=pin_path(key) or
                    hashlib.sha256((root/row['archive']).read_bytes()).hexdigest()!=row['from_sha256'] or
                    hashlib.sha256((root/row['path']).read_bytes()).hexdigest()!=row['to_sha256']):
                raise ValueError('Relocation reader bytes are not the reviewed pair')
    except (OSError,KeyError,TypeError,json.JSONDecodeError) as exc:
        raise ValueError('Relocation transition sources unavailable') from exc
    return table


def _restore_pre_move_hashes(value,mapping):
    """Replace relocated reader hashes by the pre-move hashes a historical link recorded."""
    if isinstance(value,dict):return {k:_restore_pre_move_hashes(v,mapping) for k,v in value.items()}
    if isinstance(value,list):return [_restore_pre_move_hashes(v,mapping) for v in value]
    return mapping.get(value,value) if isinstance(value,str) else value


def _verified_process_reader_transition(root=None, *, before=None, after=None):
    """Exact ORIGINAL->V1, ORIGINAL->V2 and R1->V2 links; no generic pin waiver."""
    root = Path(root) if root is not None else Path(__file__).resolve().parents[3]
    helper = 'simulation/ros2_gazebo/scripts/sim_processes.py'
    start = 'simulation/ros2_gazebo/scripts/start_sim_backend.sh'
    original = {name: row['from_sha256'] for name, row in PROCESS_READER_V1_REVISIONS.items()}
    r1 = {name: row['to_sha256'] for name, row in PROCESS_READER_V1_REVISIONS.items()}
    v2 = {name: row['to_sha256'] for name, row in PROCESS_READER_V2_REVISIONS.items()}
    current = {name: row['to_sha256'] for name, row in PROCESS_READER_REVISIONS.items()}
    before = original if before is None else {name: before.get(name) for name in original}
    after = current if after is None else {name: after.get(name) for name in original}
    # Verify preserved originals AND the adopted R1 bytes independently of live V2.
    for name, row in PROCESS_READER_V1_REVISIONS.items():
        archive = 'tools/rover_xrce_trace/reader_compat/process_readers_r1/' + Path(name).name
        try:
            valid = (hashlib.sha256((root/pin_path(row['archive'])).read_bytes()).hexdigest() == row['from_sha256']
                     and hashlib.sha256((root/pin_path(archive)).read_bytes()).hexdigest() == row['to_sha256'])
        except OSError as exc:
            raise ValueError('Process-reader transition sources unavailable') from exc
        if not valid:
            raise ValueError('Process-reader transition source bytes are not the reviewed pair')
    if before == original and after == r1:
        revisions = deepcopy(PROCESS_READER_V1_REVISIONS)
        protocol = 'ROVER_PROCESS_READERS_SUCCESSOR_V1'
        reason = 'Bind passive START/STOP to owner, exact container execution and process generations; no automatic passive cleanup'
    elif after == v2 and before in (original,r1):
        for name,sha in v2.items():
            archive=root/pin_path('tools/rover_xrce_trace/reader_compat/process_readers_v2/'+Path(name).name)
            if hashlib.sha256(archive.read_bytes()).hexdigest()!=sha:
                raise ValueError('Archived V2 process-reader bytes are not the reviewed pair')
        revisions=deepcopy(PROCESS_READER_V2_REVISIONS)
        if before==r1:
            revisions={helper:{'from_sha256':r1[helper],'to_sha256':v2[helper],
                'archive':'tools/rover_xrce_trace/reader_compat/process_readers_r1/sim_processes.py'}}
        protocol=PROCESS_READER_SUCCESSOR_PROTOCOL
        reason='Pure diagnostic classification, captured passive imports and validated STOP contract/AST'
    elif after == current and before in (original, r1, v2):
        for name, digest_ in current.items():
            if hashlib.sha256((root/pin_path(name)).read_bytes()).hexdigest() != digest_:
                raise ValueError('Process-reader transition source bytes are not the reviewed pair')
        revisions = deepcopy(PROCESS_READER_REVISIONS)
        if before in (r1,v2):
            archive_dir='process_readers_r1' if before==r1 else 'process_readers_v2'
            revisions={name:{'from_sha256':before[name],'to_sha256':current[name],
                'archive':'tools/rover_xrce_trace/reader_compat/'+archive_dir+'/'+Path(name).name}
                for name in current if before[name]!=current[name]}
            for row in revisions.values():
                if hashlib.sha256((root/pin_path(row['archive'])).read_bytes()).hexdigest()!=row['from_sha256']:
                    raise ValueError('Process-reader predecessor bytes are not the reviewed pair')
        protocol = PROCESS_READER_SUCCESSOR_PROTOCOL
        reason = 'Private session deployment of captured helpers and launch; unchanged ownership and STOP wire contract'
    else:
        raise ValueError('Process-reader transition hashes differ or pair is incomplete')
    proof = {'protocol': protocol, 'reason': reason, 'reader_revisions': revisions,
             'authorization': 'Existing exact AUTHORIZE_DIAGNOSTIC_DISPOSITION owner scope-sha256 required',
             'opening_authorized': False, 'movement_authorized': False}
    if before == r1 and after == v2:
        proof['unchanged_readers'] = {start: r1[start]}
    return proof


def _verified_freshness_transition(old,base):
    from .present_recovery import HOST_WINDOW,FINAL_HOST_WINDOW
    root=Path(__file__).resolve().parents[3]
    archived=root/'gazebo/ros2_gazebo/rover_xrce_trace/reader_compat/present_recovery_window_v1.py'
    if (hashlib.sha256(archived.read_bytes()).hexdigest()!=FRESHNESS_READER_V1 or
            hashlib.sha256((root/pin_path(FRESHNESS_READER_PIN)).read_bytes()).hexdigest()!=FRESHNESS_READER_V2):
        raise ValueError('Freshness reader bytes differ from reviewed revisions')
    before=old['reader_hashes'].get(FRESHNESS_READER_PIN);after=base['reader_hashes'].get(FRESHNESS_READER_PIN)
    pair=(old.get('freshness_basis'),base.get('freshness_basis'))
    if (after!=FRESHNESS_READER_V2 or before not in (FRESHNESS_READER_V1,FRESHNESS_READER_V2)
            or pair not in ((HOST_WINDOW,HOST_WINDOW),(HOST_WINDOW,FINAL_HOST_WINDOW))
            or pair==(HOST_WINDOW,HOST_WINDOW) and before==after):
        raise ValueError('Unreviewed freshness reader/protocol transition')
    return {'protocol':'FINAL_COMPLETE_ACQUISITION_UPGRADE_V1','pin':FRESHNESS_READER_PIN,
            'from_sha256':before,'to_sha256':after,'from_basis':pair[0],'to_basis':pair[1],
            'limit_s':3,'opening_authorized':False,'movement_authorized':False}


def _successor_link(parent, candidate):
    """Exact transition from the original audit or from the current chain tip.

    Same boot: only the reviewed reader pin may change (V1). New host boot: only
    BOOT_FIELDS may change, bound to that boot; the reader pin may stay or change.
    """
    from uuid import UUID
    audit=parent['audit'];owner=audit['owner_id']
    root=audit.get('schema')=='tfg.diagnostic-disposition/3'
    old={k:v for k,v in audit['scope'].items() if k!='consumer_revision'}
    if (audit.get('schema') not in ('tfg.diagnostic-disposition/3',SUCCESSOR_SCHEMA) or
            audit.get('status')!='DISPOSED_DIAGNOSTICALLY_INCOMPLETE' or
            str(UUID(owner))!=owner or audit['scope_sha256']!=digest(audit['scope']) or
            audit.get('authorization')!=f"AUTHORIZE_DIAGNOSTIC_DISPOSITION {owner} {audit['scope_sha256']}" or
            any(audit.get(k) is not False for k in ('opening_authorized','movement_authorized','source_association_verified')) or
            old.get('protocol')!='CURRENT_RESOURCE_REVIEW_V1' or root==('consumer_revision' in audit['scope']) or
            old['historical']['target']['descriptor']['lifecycle_id']!=owner):
        raise ValueError('Invalid successor predecessor audit/authorization')
    hashes=parent['audit_file_hashes']
    def sha(value):return isinstance(value,str) and len(value)==64 and all(c in '0123456789abcdef' for c in value)
    if set(hashes)!={'intent.json','originals.json'} or not all(sha(v) for v in hashes.values()):
        raise ValueError('Incomplete predecessor byte hashes')
    base={k:v for k,v in candidate.items() if k!='consumer_revision'}
    if set(base)!=set(old):
        raise ValueError('Successor changes scope beyond the permitted reader pin')
    changed={k for k,v in old.items() if base[k]!=v}
    before=old['reader_hashes'];after=base['reader_hashes'];recorded=before;recorded_after=after
    relocation=None;relocated_after={}
    if isinstance(before,dict) and isinstance(after,dict):
        # A recorded pre-move hash is read as its relocated equivalent on both sides,
        # then the unchanged reviewed-transition rules apply to the result.
        rows=_verified_relocation_transition()
        def relocated(hashes):
            return {k:(rows['readers'][k]['to_sha256'] if k in rows['readers'] and v==rows['readers'][k]['from_sha256'] else v)
                    for k,v in hashes.items()}
        moved=sorted(k for k,row in rows['readers'].items()
                     if before.get(k)==row['from_sha256'] and after.get(k)==row['to_sha256'])
        if moved:
            relocation={'protocol':rows['protocol'],'reason':rows['reason'],
                        'reader_revisions':{k:rows['readers'][k] for k in moved}}
        relocated_after={row['to_sha256']:row['from_sha256'] for k,row in rows['readers'].items()
                         if after.get(k)==row['from_sha256']}
        before=relocated(before);after=relocated(after)
        old={**old,'reader_hashes':before};base={**base,'reader_hashes':after}
    pins={k for k,v in before.items() if after.get(k)!=v} if isinstance(after,dict) else None
    permitted_pins=set(REVISABLE_PINS)
    timing_transition=None
    if isinstance(pins,set) and (FRESHNESS_READER_PIN in pins or 'freshness_basis' in changed):
        timing_transition=_verified_freshness_transition(old,base)
        permitted_pins.add(FRESHNESS_READER_PIN)
    if isinstance(pins,set) and RESOURCE_READER_PIN in pins:
        permitted_pins.add(RESOURCE_READER_PIN)
    process_transition = None
    if isinstance(pins, set) and pins & set(PROCESS_READER_REVISIONS):
        process_transition = _verified_process_reader_transition(before=before, after=after)
        for name, revision in process_transition['reader_revisions'].items():
            if (before.get(name) != revision['from_sha256'] or after.get(name) != revision['to_sha256']):
                raise ValueError('Process-reader transition hashes differ or pair is incomplete')
        permitted_pins.update(process_transition['reader_revisions'])
    if (not isinstance(before,dict) or not isinstance(after,dict) or set(before)!=set(after) or
            not isinstance(pins,set) or not pins<=permitted_pins or
            root and before.get(SUCCESSOR_PIN)!=SUCCESSOR_FROM or
            not all(sha(after[k]) for k in pins|{SUCCESSOR_PIN})):
        raise ValueError('Incompatible successor reader versions/pins')
    resource_transition=None
    if RESOURCE_READER_PIN in pins:
        resource_transition=_verified_resource_reader_transition()
        if (before.get(RESOURCE_READER_PIN)!=resource_transition['from_sha256'] or
                after.get(RESOURCE_READER_PIN)!=resource_transition['to_sha256']):
            raise ValueError('Present-resource reader transition hashes differ')
    link={'protocol':(RESOURCE_READER_SUCCESSOR_PROTOCOL if resource_transition else process_transition['protocol'] if process_transition else SUCCESSOR_PROTOCOL),
          'owner_id':owner,
          'predecessor_scope_sha256':audit['scope_sha256'],
          'predecessor_authorization':audit['authorization'],
          'audit_file_hashes':hashes,'pin':SUCCESSOR_PIN,
          'before_sha256':recorded[SUCCESSOR_PIN],'after_sha256':recorded_after[SUCCESSOR_PIN]}
    if resource_transition:
        link['reader_transition']=resource_transition
    if process_transition:
        link['process_reader_transition']=process_transition
    if timing_transition:link['freshness_transition']=timing_transition
    if relocation:link['relocation_transition']=relocation
    if pins-{SUCCESSOR_PIN}:
        link['reader_revision']={k:{'before_sha256':recorded[k],'after_sha256':recorded_after[k]} for k in sorted(pins)}
    if 'host_boot_id' not in changed:
        permitted_changes={'reader_hashes'}|({'freshness_basis'} if timing_transition else set())
        if not changed<=permitted_changes or not pins and not timing_transition and not relocation:
            raise ValueError('Successor changes scope beyond the permitted reader pin')
    else:
        # Compose only the byte-verified freshness upgrade already checked above.
        permitted_changes=set(BOOT_FIELDS)|({'freshness_basis'} if timing_transition else set())
        if not changed<=permitted_changes:
            raise ValueError('Boot successor changes scope beyond execution context')
        boot=base['host_boot_id'];old_env=old['environment_execution'];env=base['environment_execution']
        old_ctx=old['resource_context'];ctx=base['resource_context']
        if (not isinstance(boot,str) or not boot or not isinstance(env,dict) or not isinstance(ctx,dict) or
                set(env)!=set(old_env)!={'persistent_identity','container_started_at','container_boot_id'} or
                env['persistent_identity']!=old_env['persistent_identity'] or env['container_boot_id']!=boot or
                not isinstance(env['container_started_at'],str) or env['container_started_at']==old_env['container_started_at'] or
                set(ctx)!=set(old_ctx) or ctx.get('boot_id')!=boot or
                any(not isinstance(v,str) or not v for v in ctx.values())):
            raise ValueError('Boot successor identity/execution/context not bound to the new boot')
        if not resource_transition and not process_transition:
            link['protocol']=BOOT_SUCCESSOR_PROTOCOL
        link['boot_transition']={
            'from_host_boot_id':old['host_boot_id'],'to_host_boot_id':boot,
            'from_container_started_at':old_env['container_started_at'],
            'to_container_started_at':env['container_started_at']}
    if relocated_after:
        # A link recorded before the move names the readers by their pre-move hashes.
        relocation_entry=link.pop('relocation_transition',None)
        link=_restore_pre_move_hashes(link,relocated_after)
        if relocation_entry is not None:link['relocation_transition']=relocation_entry
    if 'consumer_revision' in candidate and candidate['consumer_revision']!=link:
        raise ValueError('Successor predecessor link changed')
    return link


def _successor_report(report,current,*,now=None,clock=None):
    if report.get('status')!='DRY_RUN_ELIGIBLE':return report
    try:
        link=_successor_link(current['consumer_predecessor'],report['scope'])
        report['scope']={**report['scope'],'consumer_revision':link}
        report['scope_sha256']=digest(report['scope'])
        report['current_execution_fingerprint']=report['scope_sha256']
        # Include transition validation in the SAME original acquisition window.
        from .present_recovery import host_clock_context
        window=current['host_acquisition'];context=host_clock_context()
        end=(clock or time.monotonic)() if now is None else now
        import math
        ok=(type(end) in (int,float) and math.isfinite(end) and
            context==window['clock_context']==window['received_clock_context'] and
            window['received_monotonic']<=end and 0<=end-window['started_monotonic']<=3)
        report['conditions']['fresh_observation'] &= ok
        report['current_review'].update(assessed_monotonic=end,host_window_s=end-window['started_monotonic'])
        if not report['conditions']['fresh_observation']:
            report.update(status='BLOCKED',reason='Successor review expired or clock context changed')
        return report
    except (KeyError,ValueError,TypeError) as exc:
        return {**report,'status':'BLOCKED','reason':str(exc),'scope':None,'scope_sha256':None}


class OfflineDisposition:
    """Durability/concurrency prototype restricted to /tmp; never touches runtime."""
    def __init__(self, root, *, clock=time.monotonic, write=locks.atomic_json, owner=HISTORICAL_OWNER):
        from uuid import UUID
        if str(UUID(owner))!=owner:raise ValueError('Canonical descriptor owner required')
        self.owner=owner
        self.root=Path(root)
        if self.root.is_symlink() or not self.root.resolve().is_relative_to(Path('/tmp')):
            raise ValueError('Offline sandbox must be below /tmp; real application not implemented')
        self.clock,self.write=clock,write
        self.lock_root=self.root

    def _query_store(self,root):
        """Read-only, including absent state; never completes interrupted intent."""
        if root.is_symlink() or any((root/n).is_symlink() for n in ('intent.json','originals.json','persistence_failed')):
            return {'status':'APPLYING_UNCONFIRMED'}
        if (root/'persistence_failed').exists():return {'status':'APPLYING_UNCONFIRMED'}
        path=root/'intent.json'
        if not path.exists():return {'status':'NOT_ATTEMPTED'}
        try:
            value=json.loads(path.read_bytes())
            if not isinstance(value,dict):raise ValueError('Malformed disposition record')
            if value.get('status') != 'DISPOSED_DIAGNOSTICALLY_INCOMPLETE':
                return {**value,'status':'APPLYING_UNCONFIRMED'}
            if not isinstance(value.get('scope'),dict):raise ValueError('Malformed disposition scope')
            if value['scope_sha256']!=digest(value['scope']):raise ValueError('Scope corrupt')
            if (value.get('owner_id')!=self.owner or
                value.get('authorization')!=f"AUTHORIZE_DIAGNOSTIC_DISPOSITION {self.owner} {value['scope_sha256']}" or
                any(value.get(k) is not False for k in ('movement_authorized','source_association_verified','opening_authorized'))):
                raise ValueError('Disposition scope/flags/authorization contradictory')
            if value.get('schema')=='tfg.diagnostic-disposition/2':verified_closure_archive(value['scope']['proof'])
            if value.get('schema')=='tfg.diagnostic-disposition/3':
                from .present_recovery import BASIS
                from .session_precheck import recorded_cleanup_archive
                if value['scope'].get('protocol')!=BASIS or recorded_cleanup_archive(value['scope']['proof'])['historical']!=value['scope']['historical']:
                    raise ValueError('Present review original/scope changed')
            archive=json.loads((root/'originals.json').read_bytes())
            if archive!=value['scope']:raise ValueError('Archive changed')
            return value
        except (OSError,ValueError,KeyError,TypeError):return {'status':'APPLYING_UNCONFIRMED'}

    def predecessor_binding(self,*,verified_original=None):
        # Internal reuse of an already verified read. Re-read/hash the exact
        # bytes and compare them; do not repeat the full historical archive read.
        original=self._query_store(self.root) if verified_original is None else verified_original
        if original.get('status')!='DISPOSED_DIAGNOSTICALLY_INCOMPLETE':
            raise ValueError('Predecessor not durably complete')
        return self._binding(self.root,original)

    def _binding(self,root,record):
        raw={n:(root/n).read_bytes() for n in ('intent.json','originals.json')}
        if json.loads(raw['intent.json'])!=record or json.loads(raw['originals.json'])!=record['scope']:
            raise ValueError('Predecessor changed while binding bytes')
        return {'audit':record,'audit_file_hashes':{n:hashlib.sha256(v).hexdigest() for n,v in raw.items()}}

    def record_binding(self,record):
        """Byte binding of the original audit or of one stored successor."""
        if record.get('schema')!=SUCCESSOR_SCHEMA:
            return self.predecessor_binding(verified_original=record)
        return self._binding(self.root/'revisions'/record['scope_sha256'],record)

    def chain_bindings(self,prior=None):
        """(tip, predecessor of tip) of the verified chain; (original, None) without successors."""
        prior=self.query() if prior is None else prior
        if prior.get('status')!='DISPOSED_DIAGNOSTICALLY_INCOMPLETE':
            raise ValueError('Predecessor not durably complete')
        original={k:v for k,v in prior.items() if k not in ('consumer_successor','consumer_chain')}
        records=[original,*prior.get('consumer_chain',[])]
        return self.record_binding(records[-1]),(self.record_binding(records[-2]) if len(records)>1 else None)

    def query(self):
        original=self._query_store(self.root);revisions=self.root/'revisions'
        if not os.path.lexists(revisions):return original
        try:
            if original.get('status')!='DISPOSED_DIAGNOSTICALLY_INCOMPLETE' or revisions.is_symlink():
                raise ValueError('Unknown predecessor/revision directory')
            children=list(revisions.iterdir())
            if not children:raise ValueError('Missing or ambiguous successor')
            by_parent={}
            for path in children:
                if (path.is_symlink() or not path.is_dir() or len(path.name)!=64 or
                        any(c not in '0123456789abcdef' for c in path.name)):
                    raise ValueError('Unsafe successor path')
                successor=self._query_store(path)
                if (successor.get('status')!='DISPOSED_DIAGNOSTICALLY_INCOMPLETE' or
                        successor.get('schema')!=SUCCESSOR_SCHEMA or successor['scope_sha256']!=path.name or
                        type(successor.get('offline_only')) is not bool or
                        successor['offline_only'] is not original.get('offline_only')):
                    raise ValueError('Partial/contradictory successor')
                observations=successor.get('application_observations')
                if not isinstance(observations,list) or len(observations)!=2:
                    raise ValueError('Successor lacks two original revalidations')
                for observation_index,observation in enumerate(observations):
                    if not isinstance(observation,dict):raise ValueError('Malformed successor observation')
                    duration=observation.get('host_window_s')
                    conditions=observation.get('current_conditions',{})
                    if (type(duration) not in (int,float) or not 0<=duration<=3 or
                            not isinstance(conditions,dict) or not isinstance(observation.get('resources'),dict) or
                            set(conditions)!=set(successor['scope']['reviewed_outcome']['required_conditions']) or
                            not all(v is True for v in conditions.values()) or
                            observation['resources'].get('reader_hashes')!=successor['scope']['reader_hashes']):
                        raise ValueError('Successor revalidation changed/incomplete')
                    from .present_recovery import FINAL_HOST_WINDOW
                    if successor['scope'].get('freshness_basis')==FINAL_HOST_WINDOW:
                        prep=observation['preparation'];window=observation['host_acquisition']
                        if (window.get('basis')!=FINAL_HOST_WINDOW or prep.get('revalidated') is not True
                                or prep['initial_execution']!=successor['scope']['environment_execution']
                                or prep['clock_context']!=window['clock_context'] or window['clock_context']!=window['received_clock_context']
                                or prep['finished_monotonic']>window['started_monotonic']
                                or type(observation.get('container_init_ticks')) is not int
                                or observation['container_init_ticks']!=prep['initial_generation']['init_ticks']):
                            raise ValueError('Final-acquisition preparation/continuity receipt invalid')
                        if observation_index==1 and (not 0<=observation['commit_window_s']<=3
                                or observation['commit_checked_monotonic']<observation['assessed_monotonic']):
                            raise ValueError('Final acquisition not fresh at persistence')
                if 'consumer_revision' not in successor['scope']:raise ValueError('Missing predecessor link')
                parent_sha=successor['scope']['consumer_revision'].get('predecessor_scope_sha256')
                if parent_sha in by_parent:raise ValueError('Ambiguous successor fork')
                by_parent[parent_sha]=successor
            # One linear chain from the untouched original; every link re-verified
            # against its predecessor's current bytes. Forks/orphans fail closed.
            chain=[];parent=self.predecessor_binding(verified_original=original)
            while parent['audit']['scope_sha256'] in by_parent:
                successor=by_parent.pop(parent['audit']['scope_sha256'])
                _successor_link(parent,successor['scope'])
                chain.append(successor);parent=self.record_binding(successor)
            if by_parent or not chain:raise ValueError('Orphan successor outside the chain')
            return {**original,'consumer_successor':chain[-1],'consumer_chain':chain}
        except (OSError,KeyError,TypeError,ValueError):
            return {'status':'APPLYING_UNCONFIRMED','reason':'Successor incomplete, altered or ambiguous; no fallback'}

    def apply_successor(self,records,reader,*,scope_sha256,authorization):
        """Same locks/two reads/persistence; one new linked successor on the chain tip."""
        if authorization!=f'AUTHORIZE_DIAGNOSTIC_DISPOSITION {self.owner} {scope_sha256}':
            raise ValueError('Exact new successor scope authorization required')
        with ExitStack() as stack:
            for name in ('v1.execution.lock','registry.lock'):
                stack.enter_context(locks.file_mutex(self.lock_root/name,blocking=False))
            prior=self.query()
            if prior.get('status')!='DISPOSED_DIAGNOSTICALLY_INCOMPLETE':
                raise ValueError('Successor predecessor/prior intent uncertain; no replay')
            chain=prior.get('consumer_chain',[])
            if any(s['scope_sha256']==scope_sha256 for s in chain):
                if chain[-1]['scope_sha256']==scope_sha256:return chain[-1]  # completed repeat: query only
                raise ValueError('Superseded successor already applied; no replay')
            parent,_=self.chain_bindings(prior)
            reports=[]
            for _ in range(2):
                current=reader()
                if self.record_binding(parent['audit'])!=parent:
                    raise ValueError('Predecessor changed during revalidation')
                current={**current,'consumer_predecessor':parent}
                report=dry_run(records,current,clock=self.clock)
                if (report.get('status')!='DRY_RUN_ELIGIBLE' or report.get('scope_sha256')!=scope_sha256 or
                        report['scope']['consumer_revision']['owner_id']!=self.owner):
                    raise ValueError('Successor scope changed or current observation invalid')
                reports.append(report)
            if reports[0]['scope']!=reports[1]['scope']:raise ValueError('Successor changed during inspection')
            if (current.get('preparation') and reports[0]['current_review']['preparation']['initial_generation']
                    !=reports[1]['current_review']['preparation']['initial_generation']):
                raise ValueError('Container generation changed between final validations')
            intent={'schema':SUCCESSOR_SCHEMA,'status':'APPLYING','owner_id':self.owner,
                    'scope_sha256':scope_sha256,'scope':reports[0]['scope'],'authorization':authorization,
                    'movement_authorized':False,'source_association_verified':False,'opening_authorized':False,
                    'offline_only':getattr(self,'offline_only',True),
                    'application_observations':[v['current_review'] for v in reports]}
            revisions=self.root/'revisions'
            # Exclusive for the first successor; later ones extend the verified chain.
            # The per-scope directory is always exclusive: an interrupted one blocks replay.
            _guard_final_commit(current,reports[-1],self.clock)
            if not chain:revisions.mkdir(mode=0o700)
            path=revisions/scope_sha256;path.mkdir(mode=0o700)
            for directory in (self.root,revisions):
                fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY)
                try:os.fsync(fd)
                finally:os.close(fd)
            self._persist(path,intent)
            result=self.query()
            if result.get('status')!='DISPOSED_DIAGNOSTICALLY_INCOMPLETE':
                raise ValueError('Successor persistence uncertain; query only')
            return result['consumer_successor']

    def apply(self, records, reader, *, scope_sha256, authorization):
        """Sandbox only; reader invoked under same lock ORDER as protected lifecycle.

        No retry after partial intent. Completed repeats are query-only and do not
        mean that current opening eligibility or identity remains valid.
        """
        expected=f'AUTHORIZE_DIAGNOSTIC_DISPOSITION {self.owner} {scope_sha256}'
        if authorization!=expected:raise ValueError('Exact scope authorization required')
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        with ExitStack() as stack:
            for name in ('v1.execution.lock','registry.lock'):
                stack.enter_context(locks.file_mutex(self.lock_root/name,blocking=False))
            prior=self.query()
            if prior['status']!='NOT_ATTEMPTED':
                if (prior['status']=='DISPOSED_DIAGNOSTICALLY_INCOMPLETE'
                        and prior.get('scope_sha256')==scope_sha256):return prior
                raise ValueError('Prior incompatible or interrupted intent; inspect, never replay')
            current=reader();first=dry_run(records,current,clock=self.clock)
            if (first['status']!='DRY_RUN_ELIGIBLE' or first['scope_sha256']!=scope_sha256
                    or records['target']['descriptor']['lifecycle_id']!=self.owner):
                raise ValueError('Scope changed or observation unknown')
            current=reader();second=dry_run(records,current,clock=self.clock)
            if (second['status']!='DRY_RUN_ELIGIBLE' or second['scope_sha256']!=scope_sha256 or
                    first['scope'].get('protocol') in {'CLOSURE_DISPOSITION_V2','CURRENT_RESOURCE_REVIEW_V1'} and first['current_execution_fingerprint']!=second['current_execution_fingerprint']):
                raise ValueError('Changed during inspection')
            intent={'schema':('tfg.diagnostic-disposition/3' if first['scope'].get('protocol')=='CURRENT_RESOURCE_REVIEW_V1' else 'tfg.diagnostic-disposition/2' if first['scope'].get('protocol')=='CLOSURE_DISPOSITION_V2' else 'tfg.diagnostic-disposition/1'),'status':'APPLYING',
                    'owner_id':self.owner,'scope_sha256':scope_sha256,
                    'scope':first['scope'],'authorization':authorization,
                    'movement_authorized':False,'source_association_verified':False,
                    'opening_authorized':False,'offline_only':getattr(self,'offline_only',True)}
            if intent['schema']=='tfg.diagnostic-disposition/3':
                intent['application_observations']=[first['current_review'],second['current_review']]
                _guard_final_commit(current,second,self.clock)
            self._persist(self.root,intent)
            return self.query()

    def _persist(self,root,intent):
        # Exclusive durable claim precedes all other persistence. Its existence
        # blocks replay even if subsequent archive/atomic-json/fsync fails.
        fd=os.open(root/'intent.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        try:
            with os.fdopen(fd,'w') as stream:
                json.dump(intent,stream,allow_nan=False);stream.flush();os.fsync(stream.fileno())
            parent=os.open(root,os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(parent)
            finally:os.close(parent)
            self.write(root/'originals.json',intent['scope'])
            self.write(root/'intent.json',{**intent,'status':'DISPOSED_DIAGNOSTICALLY_INCOMPLETE'})
        except BaseException:
            try:
                with (root/'persistence_failed').open('x') as failure:
                    failure.write('Persistence outcome uncertain; inspect only\n')
                    failure.flush();os.fsync(failure.fileno())
            except OSError:
                pass
            # Never infer completion from a lost/failed final persistence.
            # Claim remains auditable; caller must query, never resubmit.
            raise




def historical_records(directory):
    """Read real archived records only. Current observations intentionally UNKNOWN."""
    root=Path(directory)
    def read(name):return json.loads((root/name).read_bytes())
    if (root/'post-close-host-state.json').is_file():
        target=read('post-close-host-state.json')['target'];pointer=target['descriptor']
        prefix='container-copies'+pointer['prefix']+'/'
        return dict(target=target,start_operation=read('runtime-copies/start/operation.json'),
            stop_operation=read('runtime-copies/stop/operation.json'),
            environment_reference=read('runtime-copies/start/rover_environment_reference.json'),
            environment={'status':'ACTIVE',**pointer['manifest'],**read('runtime-copies/start/rover_environment_reference.json')['environment'],
                'state':read('container-after.stdout')['state']},historical_evidence=root,
            selection=read(prefix+'selection.json'),launch=read(prefix+'launch.json'),
            monitor=read(prefix+'capture/monitor.json'),inventory=read('post-close-index.json')['inventory'])
    target=read('host_state_after.json')['target'];pointer=target['descriptor']
    prefix='container_after/container_copies'+pointer['prefix']+'/'
    # Supply saved inventory ONLY to assess historical proof, never as current eligibility.
    from .session_precheck import POINTER
    records=dict(target=target,start_operation=read('runtime_copies/start/operation.json'),
        stop_operation=read('runtime_copies/stop/operation.json'),
        environment_reference=read('runtime_copies/start/rover_environment_reference.json'),
        environment=read('environment_after.json'),historical_evidence=root,
        selection=read(prefix+'selection.json'),launch=read(prefix+'launch.json'),
        monitor=read(prefix+'capture/monitor.json'),inventory=dict(owned=[],ambiguous=[],agents=[],
            boot_id=read(prefix+'capture/monitor.json')['monitor']['boot_id'],
            state_files={POINTER:json.dumps({**pointer,'status':'BLOCKED',
                'movement_authorized':False,'source_association_verified':False})}))
    return records


def historical_dry_run(directory):
    # Empty inventory is a historical proof scenario, not a live observation.
    report=dry_run(historical_records(directory))
    report['inventory_basis']='HISTORICAL_PROOF_SCENARIO_NOT_CURRENT_READ'
    return report


EVIDENCE = locks.PROJECT_ROOT/'gazebo/ros2_gazebo/sim/results/rover_xrce_trial_2026_10_24/b9ee5ec5-049d-47cc-b22f-26535b972b5f'


def _local_engine_identity():
    """Same Docker GET /info ID, without CLI startup; local default context only."""
    import http.client
    import socket
    if any(os.environ.get(k) for k in ('DOCKER_HOST','DOCKER_CONTEXT','DOCKER_TLS_VERIFY','DOCKER_CERT_PATH')):
        raise ValueError('Final engine API requires the local default Docker context')
    config=Path(os.environ.get('DOCKER_CONFIG',str(Path.home()/'.docker')))/'config.json'
    def config_bytes():
        try:return config.read_bytes()
        except FileNotFoundError:return b'{}'
    before=config_bytes()
    if json.loads(before).get('currentContext','default') not in ('','default'):
        raise ValueError('Final engine API refuses a non-default Docker context')
    class LocalDocker(http.client.HTTPConnection):
        def connect(self):
            self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            self.sock.settimeout(3)
            self.sock.connect('/var/run/docker.sock')
    client=LocalDocker('localhost',timeout=3)
    try:
        client.request('GET','/info')
        response=client.getresponse();data=response.read(4194305)
        if response.status!=200 or len(data)>4194304:
            raise ValueError('Final Docker engine response invalid')
        identifier=json.loads(data).get('ID')
        if not isinstance(identifier,str) or not identifier.strip():
            raise ValueError('Final Docker engine identity missing')
        if config_bytes()!=before:raise ValueError('Docker context changed during final identity read')
        return identifier
    finally:
        client.close()


def _final_environment_metadata(boot_id):
    """Fresh selected metadata plus the same engine ID; both stay inside 3 s window."""
    import subprocess
    from ros2_gazebo.reconciliation_environment import INSPECT_FORMAT,CONTAINER,active_execution_identity
    reply=subprocess.run(['docker','inspect','--type','container','--format',INSPECT_FORMAT,CONTAINER],
                         capture_output=True,text=True,timeout=3,check=False)
    if reply.returncode:raise ValueError('Final Docker container metadata unavailable')
    value=json.loads(reply.stdout)
    value.update(engine_id=_local_engine_identity(),status='ACTIVE')
    if value.get('name')!='/'+CONTAINER:raise ValueError('Final container name differs')
    active_execution_identity(value,boot_id)
    return value


def current_records(context=None, *, present=False):
    """Bounded current metadata using lifecycle environment/ownership implementations.

    No starts, signals, ROS or services. Caller must hold project exclusion.
    Container Python runs only public read-only supervisor functions from supplied
    repository source; installed /tmp helpers are not trusted or modified.
    """
    import subprocess
    from ros2_gazebo.reconciliation_environment import inspect_environment,inspect_review_environment
    from .present_recovery import host_clock_context,HOST_WINDOW,FINAL_HOST_WINDOW,reader_hashes
    host_domain=host_clock_context()
    started=time.monotonic();sources=[]
    if context is None:context={}
    context.update(started_at_utc=locks.utc_now(),sources=sources)
    def source(name):
        item={'source':name,'read_at_utc':locks.utc_now()}
        if present:item['read_monotonic']=time.monotonic()
        sources.append(item)
    protected_bytes={}
    def read(path):
        source(str(path));raw=_dependency_bytes(path);protected_bytes[path]=raw
        return json.loads(raw)
    target=read(locks.LOCK_ROOT.parent/'diagnostic_agent_session.json')
    owner=target['descriptor']['lifecycle_id'];closing=target['closed_by']
    from uuid import UUID
    if str(UUID(owner))!=owner or str(UUID(closing))!=closing:raise ValueError('Unknown lifecycle/closing owner')
    reference=read(locks.LOCK_ROOT.parent/'simulation_lifecycle'/owner/'rover_environment_reference.json')
    store=ProjectDisposition(owner);prior=store.query()
    proof=prior.get('scope',{}).get('proof') if prior.get('schema') in {'tfg.diagnostic-disposition/2','tfg.diagnostic-disposition/3'} and prior.get('status')=='DISPOSED_DIAGNOSTICALLY_INCOMPLETE' else None
    records={'target':target,'start_operation':read(locks.LOCK_ROOT.parent/'simulation_lifecycle'/owner/'operation.json'),
        'stop_operation':read(locks.LOCK_ROOT.parent/'simulation_lifecycle'/closing/'operation.json'),
        'environment_reference':reference,'historical_evidence':(locks.PROJECT_ROOT/'gazebo/ros2_gazebo/sim/results/rover_xrce_trial_2026_10_25/0f678646-fe41-47b0-ba33-20fad1ae873e' if owner==FAILED_OWNER else EVIDENCE)}
    if proof is not None:records['historical_evidence']=proof
    present=present or (prior.get('schema')=='tfg.diagnostic-disposition/3' and proof is not None)
    if present:records['recovery_basis']='CURRENT_RESOURCE_REVIEW_V1'
    environment=(inspect_review_environment() if present else inspect_environment())
    context['environment']=environment;source('reconciliation_environment.inspect_environment')
    current={'complete':False,'sources':sources,'environment_observation':environment,
             'observed_monotonic':started}
    if environment.get('status')!='ACTIVE':
        return records,current
    # Never enter a replacement container merely because its name matches.
    expected=target['descriptor']['manifest']
    if any(environment.get(k)!=expected.get(k) for k in ('engine_id','container_id','image_id')):
        raise ValueError('Environment identity mismatch; no container inventory')
    records['environment']={k:environment[k] for k in ('status','engine_id','container_id','image_id','name','created_at','state')}
    prefix=target['descriptor']['prefix']
    if prefix!='/tmp/tfg_diagnostic_agents/'+owner:raise ValueError('Unexpected overlay')
    files=[prefix+'/'+n for n in ('selection.json','launch.json','capture/monitor.json')]
    # Same definitions as protected shutdown; no CLI start/stop invocation.
    code="""import sys,json,types,os
from pathlib import Path
v=json.load(sys.stdin)
p=types.ModuleType('tfg_simulation_profiles');sys.modules[p.__name__]=p
exec(v['profiles'],p.__dict__)
m=types.ModuleType('readonly_disposition_supervisor');sys.modules[m.__name__]=m
exec(v['supervisor'],m.__dict__)
def query_context():
    return {'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
            **{k+'_namespace':os.readlink('/proc/self/ns/'+k) for k in ('net','pid','time')}}
before=query_context() if v.get('present') else None
init_before=int(Path('/proc/1/stat').read_text().rpartition(')')[2].split()[19]) if v.get('final_acquisition') else None
result=m.readonly_inventory(v['files'])
if v.get('present'):
    sys.path[:0]=['/workspace/tfg/gazebo','/workspace/tfg/src']
    from ros2_gazebo.rover_xrce_trace import present_resources as r,present_recovery as recovery
    from pathlib import Path
    if recovery.reader_hashes()!=v['reader_hashes']:raise ValueError('Recovery reader changed before query')
    scope=r.scope(v['host_launch'],r.read_config())
    result['resources']=r.collect(scope,known_processes={(p['pid'],p['start_ticks']) for p in result['owned']})
    result['resources']['reader_hashes']=recovery.reader_hashes()
    if result['resources']['reader_hashes']!=v['reader_hashes']:raise ValueError('Recovery reader changed during query')
    result['query_context_before']=before;result['query_context_after']=query_context()
    if v.get('final_acquisition'):
        init_after=int(Path('/proc/1/stat').read_text().rpartition(')')[2].split()[19])
        if init_before!=init_after:raise ValueError('PID1 generation changed during final acquisition')
        result['container_init_ticks']=init_after
    if (before!=result['query_context_after'] or result['boot_id']!=before['boot_id'] or
            (result['resources'].get('context') is not None and {k:result['resources']['context'][k] for k in before}!=before)):
        raise ValueError('SDK query process/namespace/boot context changed')
print(json.dumps(result))
"""
    supervisor=locks.PROJECT_ROOT/'gazebo/ros2_gazebo/sim/scripts/sim_processes.py'
    profiles=locks.PROJECT_ROOT/'gazebo/ros2_gazebo/simulation_profiles.py'
    payload={'profiles':profiles.read_text(),'supervisor':supervisor.read_text(),'files':files}
    if present:
        payload.update(present=True,reader_hashes=reader_hashes(),host_launch=(locks.PROJECT_ROOT/'gazebo/ros2_gazebo/sim/launch/tfg_demo.launch.py').read_text())
        # Preparation contains no live inventory used to authorize a write.
        # Every immutable byte dependency is rebound inside the final window.
        launch_path=locks.PROJECT_ROOT/'gazebo/ros2_gazebo/sim/launch/tfg_demo.launch.py'
        protected_bytes[launch_path]=payload['host_launch'].encode()
        for name,key in [('simulation/ros2_gazebo/scripts/sim_processes.py','supervisor'),('tools/simulation_profiles.py','profiles')]:
            if hashlib.sha256(payload[key].encode()).hexdigest()!=payload['reader_hashes'][name]:
                raise ValueError('Captured reader differs from verified preparation')
        binding=_preparation_binding(store,prior,protected_bytes,payload['reader_hashes'])
        generation_code="import json,os;from pathlib import Path;print(json.dumps({'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),'init_ticks':int(Path('/proc/1/stat').read_text().rpartition(')')[2].split()[19]),'pid_namespace':os.readlink('/proc/self/ns/pid')}))"
        generation_read=subprocess.run(['docker','exec',environment['container_id'],'python3','-B','-c',generation_code],
            capture_output=True,text=True,timeout=3,check=False)
        if generation_read.returncode:raise ValueError('Initial generation observation uncertain')
        generation=json.loads(generation_read.stdout)
        from ros2_gazebo.reconciliation_environment import active_execution_identity
        initial_execution=active_execution_identity(environment,generation['boot_id'])
        if type(generation.get('init_ticks')) is not int or generation['init_ticks']<0 or not generation.get('pid_namespace'):
            raise ValueError('Initial PID1 generation incomplete')
        tip,tip_parent=store.chain_bindings(prior) if prior['status']!='NOT_ATTEMPTED' else (None,None)
        _validate_preparation(binding)
        preparation={'clock_context':binding['clock_context'],'initial_execution':initial_execution,
            'initial_generation':generation,'finished_monotonic':time.monotonic(),'revalidated':False,
            'dependency_sha256':digest(binding)}
        context['preparation']={'started_monotonic':started,'finished_monotonic':preparation['finished_monotonic'],
            'sources':sources,'initial_environment':environment,'dependency_sha256':digest(binding)}
        # The clock precedes NEW reads of all records and the entire SDK process/
        # socket inventory. No old samples or timestamps are substituted here.
        host_domain=host_clock_context();started=time.monotonic();sources=[]
        context['sources']=sources;current['sources']=sources;current['observed_monotonic']=started
        _validate_preparation(binding)
        for path,raw in protected_bytes.items():
            if _dependency_bytes(path)!=raw:raise ValueError('Protected preparation record changed')
            source(str(path))
        payload['final_acquisition']=True
    context['inventory_source_sha256']=digest(payload)
    result=subprocess.run(['docker','exec','-i',environment['container_id'],'python3','-B','-c',code],
        input=json.dumps(payload),capture_output=True,text=True,timeout=8,check=False)
    context['inventory_return_code']=result.returncode
    source('sim_processes.readonly_inventory in exact container')
    if result.returncode:
        context['inventory_stderr']=result.stderr[-4096:]
        raise ValueError('Container inventory query failed; not absence: '+result.stderr[-512:])
    inventory=json.loads(result.stdout);records['inventory']=inventory
    from ros2_gazebo.reconciliation_environment import active_execution_identity, read_container_boot_id
    execution=active_execution_identity(environment,inventory.get('boot_id'))
    # Bind the proc sample to a stable CURRENT execution, not the historical one.
    if present:
        before=inventory.get('query_context_before');after_context=inventory.get('query_context_after')
        if not isinstance(before,dict) or before!=after_context or before.get('boot_id')!=inventory.get('boot_id'):
            raise ValueError('SDK boot/namespace recheck absent or changed')
        if (type(inventory.get('container_init_ticks')) is not int or inventory['container_init_ticks']!=generation['init_ticks']
                or before.get('pid_namespace')!=generation['pid_namespace']):
            raise ValueError('PID1 generation changed between preparation and final inventory')
        rechecked_boot=after_context['boot_id']
        after=_final_environment_metadata(rechecked_boot)
    else:
        rechecked_boot=read_container_boot_id(environment)
        after=inspect_environment()
    context['environment_recheck']=after
    source('reconciliation_environment metadata/boot recheck after inventory')
    if active_execution_identity(after,rechecked_boot)!=execution:
        raise ValueError('Current container execution changed during inventory')
    if present:
        # Authorization uses the final metadata, not the earlier reference snapshot.
        records['environment']={k:after[k] for k in ('status','engine_id','container_id','image_id','name','created_at','state')}
        current['environment_observation']=after
    context['current_environment_execution']=execution
    for field,name in [('selection','selection.json'),('launch','launch.json'),('monitor','capture/monitor.json')]:
        records[field]=json.loads(inventory['files'][prefix+'/'+name])
    host=[]
    roles={'ros2_gazebo.virtual_preflight_worker','ros2_gazebo.preflight_sequence_worker','ros2_gazebo.simulation_lifecycle',
           'ros2_gazebo.simulation_mission_executor','ros2_gazebo.rover_ground_executor','ros2_gazebo.rover_identity_worker'}
    for path in Path('/proc').iterdir():
        if not path.name.isdigit() or int(path.name)==os.getpid():continue
        try:
            args=(path/'cmdline').read_bytes().split(b'\0')
            if roles.intersection(a.decode(errors='replace') for a in args):
                host.append(locks.process_identity(int(path.name)))
        except (FileNotFoundError,ProcessLookupError):continue
    source('host /proc relevant role inventory; vehicle_execution_lock.process_identity')
    guards={p.name:digest(json.loads(p.read_bytes())) for p in locks.LOCK_ROOT.glob('*.json')}
    source('vehicle_locks/*.json and vehicle_execution_lock.restriction')
    current.update(restriction=locks.restriction(),guards=guards,host_processes=host,
        host_boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
        other_sessions=[] if inventory.get('state_files',{}).keys()=={'/tmp/tfg_demo.diagnostic.json'} else ['unknown-or-extra-state'],
        complete=True,observed_monotonic=started)
    if present:
        current.update(resources=inventory['resources'],host_time_namespace=os.readlink('/proc/self/ns/time'),
            disposition_state=prior.get('status'),disposition_schema=prior.get('schema'))
    if present:
        received_domain=host_clock_context()
        _validate_preparation(binding);preparation['revalidated']=True
        current['preparation']=preparation;current['_preparation_binding']=binding
        current['_prepared_audit']=prior;current['_prepared_tip']=tip
        current['host_acquisition']={'basis':FINAL_HOST_WINDOW,'started_monotonic':started,
            'received_monotonic':time.monotonic(),'clock_context':host_domain,
            'received_clock_context':received_domain}
        context['host_acquisition']=current['host_acquisition']
    if prior.get('consumer_successor') is not None:
        # The precheck re-derives the tip's own link, so it needs the tip's predecessor.
        current['consumer_predecessor']=tip_parent if present else store.chain_bindings(prior)[1]
    return records,current


def _real_dry_run_locked(evidence=None, *, present=False, successor_owner=None):
    """One current observation under existing locks; no durable state written."""
    context={}
    with ExitStack() as stack:
        for name in ('v1.execution.lock','registry.lock'):
            # Require existing lock files; do not create coordination state.
            import fcntl
            fd=os.open(locks.LOCK_ROOT/name,os.O_RDONLY|os.O_NOFOLLOW)
            stack.callback(os.close,fd);fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:
            records,current=current_records(context,present=True) if present else current_records(context)
            if evidence is not None:records['historical_evidence']=closure_archive_reference(evidence)
            if successor_owner is not None:
                if records['target']['descriptor']['lifecycle_id']!=successor_owner:
                    raise ValueError('Successor target/owner changed')
                store=ProjectDisposition(successor_owner);prior=current.get('_prepared_audit') or store.query()
                if prior.get('status')!='DISPOSED_DIAGNOSTICALLY_INCOMPLETE':
                    raise ValueError('Predecessor is uncertain; query only')
                current['consumer_predecessor']=current.get('_prepared_tip') or store.chain_bindings(prior)[0]
            result=dry_run(records,current)
            result['current_sources']=current.get('sources',[])
            if present:result['observation_context']=context
            return result
        except TypeError:
            raise  # Programming/contract errors must not masquerade as normal blocking.
        except Exception as exc:
            return {'status':'BLOCKED','reason':str(exc),'error_type':type(exc).__name__,
                    'observation_context':context,'opening_authorized':False}


def real_dry_run(evidence=None, *, present=False, successor_owner=None):
    try:
        return _real_dry_run_locked(evidence,present=present,successor_owner=successor_owner)
    except (OSError, ValueError, locks.VehicleBusy) as exc:
        return {'status':'BLOCKED','reason':'Coordination unavailable: '+str(exc),
                'error_type':type(exc).__name__,'opening_authorized':False}


class ProjectDisposition(OfflineDisposition):
    """Explicit project audit application. No descriptor/guard mutation or start.

    Authorization is a recorded declaration, not authenticated human identity.
    No arbitrary root/reader arguments are exposed in the production entry point.
    """
    def __init__(self,owner=HISTORICAL_OWNER):
        from uuid import UUID
        if str(UUID(owner))!=owner:raise ValueError('Canonical descriptor owner required')
        self.owner=owner
        self.root=locks.LOCK_ROOT.parent/'historical_dispositions'/owner
        self.lock_root=locks.LOCK_ROOT
        if self.root.is_symlink() or self.root.parent.is_symlink():raise ValueError('Unsafe disposition destination')
        self.clock,self.write=time.monotonic,locks.atomic_json
        self.offline_only=False

    def apply_reviewed(self, *, scope_sha256, authorization, evidence=None, present=False):
        records={}
        def reader():
            fresh,current=current_records(present=True) if present else current_records();records.clear();records.update(fresh)
            if evidence is not None:records['historical_evidence']=closure_archive_reference(evidence)
            # The declaration binds stable facts, not timestamps/source observation metadata.
            return current if fresh.get('recovery_basis') else {k:v for k,v in current.items() if k not in ('sources','environment_observation')}
        return super().apply(records,reader,scope_sha256=scope_sha256,authorization=authorization)

    def apply_successor_reviewed(self,*,scope_sha256,authorization,evidence=None):
        records={}
        def reader():
            fresh,current=current_records(present=True);records.clear();records.update(fresh)
            if evidence is not None:records['historical_evidence']=closure_archive_reference(evidence)
            return current
        return super().apply_successor(records,reader,scope_sha256=scope_sha256,authorization=authorization)



def assess_disposition(records, current, audit, *, now=None):
    """Pure future-precheck consumption. Never reuses historical process eligibility.

    Must receive query() output plus freshly collected records under shared locks.
    Returns no start/movement authorization, and does not mutate base classification.
    """
    return _assess_disposition_report(records,current,audit,dry_run(records,current,now=now),now=now)


def _assess_disposition_report(records,current,audit,report,*,now=None):
    """Consume this call's verified report, never a caller-supplied acceptance.

    Scope equality remains exact. Avoid rereading the archive/rebuilding the
    same scope, but check age/context after audit comparisons as well. No new
    observation or transfer timestamp replaces the original acquisition time.
    """
    owner=records['target']['descriptor']['lifecycle_id'];successor_valid=True
    has_successor='consumer_successor' in audit
    if has_successor:
        original=audit;successor=audit['consumer_successor']
        try:
            parent=current['consumer_predecessor']
            chain=audit.get('consumer_chain',[successor])
            expected=(chain[-2] if len(chain)>1 else
                      {k:v for k,v in original.items() if k not in ('consumer_successor','consumer_chain')})
            if chain[-1]!=successor or parent['audit']!=expected:
                raise ValueError('Predecessor audit association changed')
            _successor_link(parent,successor['scope'])
            if (successor.get('schema')!=SUCCESSOR_SCHEMA or 'consumer_revision' not in successor['scope'] or
                    successor.get('offline_only') is not original.get('offline_only')):
                raise ValueError('Unknown successor protocol/context')
            audit=successor
        except (KeyError,ValueError,TypeError):
            successor_valid=False;audit={}
    checks={'audit_completed':audit.get('status')=='DISPOSED_DIAGNOSTICALLY_INCOMPLETE',
            'same_descriptor':audit.get('owner_id')==owner,
            'scope_digest_matches':bool(report.get('scope_sha256')) and audit.get('scope_sha256')==report.get('scope_sha256'),
            'scope_matches':bool(report.get('scope')) and audit.get('scope')==report.get('scope'),
            'authorization_matches':bool(report.get('scope_sha256')) and
                audit.get('authorization')==f"AUTHORIZE_DIAGNOSTIC_DISPOSITION {owner} {report.get('scope_sha256')}",
            'authority_flags_preserved':all(audit.get(k) is False for k in
                ('movement_authorized','source_association_verified','opening_authorized'))}
    if has_successor:checks['successor_link_valid']=successor_valid
    if report.get('status')=='DRY_RUN_ELIGIBLE':
        if current.get('_preparation_binding'):
            try:_validate_preparation(current['_preparation_binding'])
            except (OSError,ValueError,KeyError,TypeError):
                report.update(status='BLOCKED',reason='Preparation dependencies changed before consumption')
        end=time.monotonic() if now is None else now
        import math
        finite=type(end) in (int,float) and math.isfinite(end)
        observed=current.get('observed_monotonic')
        fresh=finite and type(observed) in (int,float) and math.isfinite(observed) and 0<=end-observed<=3
        if records.get('recovery_basis')=='CURRENT_RESOURCE_REVIEW_V1':
            from .present_recovery import host_clock_context
            window=current['host_acquisition']
            context_ok=host_clock_context()==window['clock_context']==window['received_clock_context']
            report['conditions']['host_window_complete'] &= context_ok
            fresh=fresh and report['conditions']['host_window_complete']
            report['current_review']['consumed_monotonic']=end
        report['conditions']['fresh_observation'] &= fresh
        if not report['conditions']['fresh_observation']:
            report.update(status='BLOCKED',reason='Disposition consumption observation expired or clock context changed')
    checks['current_assessment_valid']=report.get('status')=='DRY_RUN_ELIGIBLE'
    valid=all(checks.values())
    audit_scope=audit.get('scope') if isinstance(audit.get('scope'),dict) else {}
    return {'status':'BLOCKED','historical_pointer_resolved':valid,
            'diagnostic_capture':'INCOMPLETE','movement_authorized':False,
            'source_association_verified':False,'opening_authorized':False,
            'reason':'Separate opening authorization/admission required' if valid else
                     'Disposition/current checks absent, stale, changed or contradictory',
            'current_assessment':report,'checks':checks,
            'scope_changed_fields':sorted(k for k in set(audit_scope)|set(report.get('scope') or {})
                if audit_scope.get(k)!=(report.get('scope') or {}).get(k))}



REVIEWED_SCOPE = 'de67fb09603f1df8fb72c9e9bbba1f9d43f184dbe1af1f66dd16b547ee1b3ee8'


def diagnostic_precheck(records, current, audit, *, now=None):
    """Pure diagnostic decision, never generic BLOCKED->CLEAR or start consent.

    Legacy dispositions retain their reviewed scope. V2 requires a manifest-bound
    independent closure archive and an exact descriptor/scope declaration; fresh
    current checks are always separate. Neither protocol grants a start.
    """
    report=dry_run(records,current,now=now)
    if report.get('reason'):
        return {**report,'precheck_satisfied':False,'disposition_consumed':False}
    classification=report['classification']
    assessment=None
    recognized=(audit.get('schema') in {'tfg.diagnostic-disposition/2','tfg.diagnostic-disposition/3'} or
                audit.get('scope_sha256')==REVIEWED_SCOPE or records['target']['descriptor']['lifecycle_id']==FAILED_OWNER)
    if recognized and audit.get('offline_only') is False:
        assessment=_assess_disposition_report(records,current,audit,report,now=now)
    disposed=assessment is not None and assessment['historical_pointer_resolved']
    current_ok=all(value for key,value in report['conditions'].items() if key!='historical_proof')
    complete=classification.get('status')=='CLEAR' and current_ok
    satisfied=complete or disposed
    review_required=(classification.get('pointer_classification')==CLASS and current_ok and not disposed)
    return {'status':'SATISFIED' if satisfied else 'BLOCKED',
            'precheck_satisfied':bool(satisfied),'historical_classification':classification,
            'disposition_consumed':bool(disposed),'conditions':report['conditions'],
            'disposition_checks':assessment['checks'] if assessment else {},
            'scope_changed_fields':assessment['scope_changed_fields'] if assessment else [],
            'disposition_assessment_reason':assessment['current_assessment'].get('reason') if assessment else None,
            'reason':'Current diagnostic precheck passed; separate start authorization required'
                     if satisfied else 'Historical diagnostics incomplete; separate scope review required'
                     if review_required else 'Historical disposition or current checks invalid/unknown/changed',
            'opening_authorized':False,'movement_authorized':False,
            'source_association_verified':False}


def diagnostic_precheck_locked(*, expected_target=None, evidence=None):
    """Caller holds execution+registry exclusion; never reacquire (no deadlock).

    Lifecycle invokes before any lease/state/backend changes. Standalone CLI below
    holds the same locks only for observation, so its result is never a start token.
    """
    context={}
    try:
        records,current=current_records(context)
        if evidence is not None:records['historical_evidence']=closure_archive_reference(evidence)
        if expected_target is not None and records.get('target')!=expected_target:
            raise ValueError('Diagnostic target changed during admission')
        owner=records.get('target',{}).get('descriptor',{}).get('lifecycle_id')
        if not isinstance(owner,str):return diagnostic_precheck(records,current,{},now=time.monotonic())
        audit=current.get('_prepared_audit') or ProjectDisposition(owner).query()
        result=diagnostic_precheck(records,current,audit)
        result['sources']=current.get('sources',[])
        result['audit_state']=audit.get('status','UNKNOWN')
        result['current_environment_execution']=context.get('current_environment_execution')
        if evidence is not None:result['closure_evidence_reference']=records['historical_evidence']
        return result
    except TypeError:
        raise  # Do not hide a programming defect behind a successful query response.
    except Exception as exc:
        return {'status':'BLOCKED','precheck_satisfied':False,'reason':str(exc),
                'observation_context':context,'opening_authorized':False,
                'movement_authorized':False,'source_association_verified':False}


def current_diagnostic_precheck(evidence=None):
    from contextlib import ExitStack
    import fcntl
    try:
        with ExitStack() as stack:
            for name in ('v1.execution.lock','registry.lock'):
                fd=os.open(locks.LOCK_ROOT/name,os.O_RDONLY|os.O_NOFOLLOW)
                stack.callback(os.close,fd);fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            return diagnostic_precheck_locked(evidence=evidence) if evidence is not None else diagnostic_precheck_locked()
    except (OSError,ValueError,locks.VehicleBusy) as exc:
        return {'status':'BLOCKED','precheck_satisfied':False,'reason':'Coordination unavailable: '+str(exc),
                'opening_authorized':False,'movement_authorized':False,'source_association_verified':False}


if __name__ == '__main__':
    import argparse
    parser=argparse.ArgumentParser(description='Historical disposition; no simulation controls')
    parser.add_argument('action',choices=['dry-run','dry-run-current','dry-run-present','dry-run-successor',
        'apply-present-reviewed','apply-successor-reviewed','apply-reviewed','diagnostic-precheck','query'])
    parser.add_argument('--owner',default=HISTORICAL_OWNER)
    parser.add_argument('--evidence')
    parser.add_argument('--scope-sha256')
    parser.add_argument('--authorization')
    args=parser.parse_args()
    if args.action=='diagnostic-precheck':result=current_diagnostic_precheck(args.evidence) if args.evidence is not None else current_diagnostic_precheck()
    elif args.action=='query':result=ProjectDisposition(args.owner).query()
    elif args.action=='dry-run-present':result=real_dry_run(args.evidence,present=True)
    elif args.action=='dry-run-successor':result=real_dry_run(args.evidence,present=True,successor_owner=args.owner)
    elif args.action=='apply-successor-reviewed':
        result=ProjectDisposition(args.owner).apply_successor_reviewed(scope_sha256=args.scope_sha256,authorization=args.authorization,evidence=args.evidence)
    elif args.action=='apply-present-reviewed':
        result=ProjectDisposition(args.owner).apply_reviewed(scope_sha256=args.scope_sha256,authorization=args.authorization,evidence=args.evidence,present=True)
    elif args.action=='dry-run-current':result=real_dry_run(args.evidence)
    elif args.action=='apply-reviewed':
        result=ProjectDisposition(args.owner).apply_reviewed(scope_sha256=args.scope_sha256,authorization=args.authorization,evidence=args.evidence)
    else:result=historical_dry_run(args.evidence)
    print(json.dumps(result,indent=2,allow_nan=False))
