"""Supervisor trace export through the existing Opik exporter, local unless explicitly sent."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
from mission_control.tracing.trace import opik_dry_run, opik_plan, redact


def export_trace(records, out: Path, *, project='tfg-multiagent-supervisor', workspace=None,
                 send=False, endpoint=None, api_key=None, allow_synthetic=False,
                 allow_unknown_provenance=False, transport=None):
    from mission_control.tracing.export import opik
    if out.exists():raise FileExistsError('export evidence directory must be new')
    if send and (not endpoint or not workspace):
        raise ValueError('sending requires an explicit endpoint and workspace')
    safe = redact(records)
    out.mkdir(parents=True,mode=0o700)
    dry=opik_dry_run(safe,project,workspace=workspace)
    (out/'opik_dry_run.json').write_text(json.dumps(dry,indent=2))
    if not send:return dry
    kwargs = dict(endpoint=endpoint,api_key=api_key,record_path=out/'send.jsonl',timeout=5,
                  allow_synthetic=allow_synthetic,allow_unknown_provenance=allow_unknown_provenance)
    if transport is not None:kwargs['transport']=transport
    report=opik.send(opik_plan(safe,project,workspace=workspace),**kwargs)
    (out/'send-report.json').write_text(json.dumps(redact(report),indent=2))
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--trace',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--project',default='tfg-multiagent-supervisor');p.add_argument('--workspace')
    p.add_argument('--send',action='store_true');p.add_argument('--endpoint')
    p.add_argument('--allow-synthetic',action='store_true');p.add_argument('--allow-unknown-provenance',action='store_true')
    a=p.parse_args()
    records=[json.loads(l) for l in a.trace.read_text().splitlines()if l.strip()]
    key=None
    if a.send:
        from mission_control.tracing.export.opik import API_KEY_ENV
        key=os.environ.get(API_KEY_ENV)
    report=export_trace(records,a.out,project=a.project,workspace=a.workspace,send=a.send,endpoint=a.endpoint,
                        api_key=key,allow_synthetic=a.allow_synthetic,allow_unknown_provenance=a.allow_unknown_provenance)
    print(json.dumps({'status':report['status']}))


if __name__=='__main__':main()
