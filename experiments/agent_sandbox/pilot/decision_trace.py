"""Record actual experimental tool decisions and measured wall latency, never invent LLM steps."""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import time
import uuid
from experiments.agent_sandbox.pilot.observability import redact


def invoke(executor,request,path):
    start=datetime.now(timezone.utc).isoformat();clock=time.perf_counter()
    result=executor.run(request)
    elapsed=time.perf_counter()-clock
    event=dict(schema='tfg.multiagent.trace/1',mission_id=request.get('mission_id','unassigned'),
        run_id=str(uuid.uuid4()),span_id='sandbox-analysis',parent_span_id=None,
        agent='experimental-validator',data_kind='REAL_LOCAL_EXPERIMENT',kind='tool',
        name='ANALYZE_QGC_PLAN',status=result['status'],started_utc=start,duration_s=elapsed,
        duration_clock='PERF_COUNTER_THIS_PROCESS',model=None,
        input={'plan_hash':request.get('plan_hash'),'operation':request.get('operation')},
        output=redact({'status':result['status'],'authorized_for_execution':False,
                       'errors':result['errors'],'metrics':result['metrics'],'sandbox_id':result['sandbox_id'],
                       'output_hash':result['output_hash'],'plan_hash':result.get('plan_hash')}))
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a') as stream:
        import fcntl
        fcntl.flock(stream,fcntl.LOCK_EX);stream.write(json.dumps(event,sort_keys=True)+'\n')
    return result
