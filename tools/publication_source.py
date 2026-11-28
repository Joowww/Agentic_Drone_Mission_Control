"""Prepare a neutral source snapshot; keep original history and evidence unmodified.

This command never creates a Git commit or contacts a remote. Publication still
requires explicit review of the resulting source tree and its supported scope.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import shutil
from tools.publication_review import git

ARCHIVES=('evaluation/','simulation/ros2_gazebo/results/','multiagent/benchmark/results/','docs/checkpoints/')


def sha(raw):return hashlib.sha256(raw).hexdigest()


def export_source(root,out,terms,classification,exceptions):
    root=Path(root).resolve();out=Path(out).resolve()
    if out.exists()or out.is_relative_to(root)or root.is_relative_to(out):raise ValueError('new independent snapshot directory required')
    historical={r['path_sha256']for r in classification['findings']if r['category']=='C'}
    if any(r['status']in {'ARCHIVE_INTEGRITY_PROBLEM','PUBLICATION_EDIT_PENDING','REFERENCE_CHANGED_REVIEW_REQUIRED','METADATA_REVIEW_REQUIRED'}for r in classification['findings']):raise ValueError('classification is not resolved')
    allowed={(e['path_sha256'],e['line_sha256'],e['rule'])for e in exceptions}
    names=set(git(root,'ls-files','--cached','--others','--exclude-standard','-z').decode().split('\0'))-{''}
    planned=[];manifest=[]
    for name in sorted(names):
        p=root/name;path_hash=sha(name.encode())
        if not p.is_file():continue
        raw=p.read_bytes();reason=None
        if name.startswith(ARCHIVES)or path_hash in historical:reason='PRIVATE_HISTORICAL_UNIT'
        elif p.is_symlink():reason='SYMLINK_REVIEW_REQUIRED'
        elif b'\0'in raw:reason='BINARY_NOT_IN_SOURCE_DISTRIBUTION'
        row=dict(source_path_sha256=path_hash,source_sha256=sha(raw),action='WITHHELD'if reason else'COPIED_IDENTICALLY',reason=reason)
        if not reason:
            for i,term in enumerate(terms):
                rule='T'+str(i+1)
                if term.casefold()in name.casefold():raise ValueError('unreviewed publication path '+path_hash)
                for line in raw.decode(errors='replace').splitlines():
                    if term.casefold()in line.casefold()and(path_hash,sha(line.encode()),rule)not in allowed:
                        raise ValueError('unreviewed source reference '+path_hash)
            row['published_path']=name;planned.append((p,name))
        manifest.append(row)
    # No partial output is created if any planned source reference is unresolved.
    out.mkdir(parents=True)
    for p,name in planned:
        dest=out/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,dest)
    result=dict(schema='tfg.public-source-snapshot/1',source_head=git(root,'rev-parse','HEAD').decode().strip(),
        classification_categories=classification['categories'],files=manifest,history_included=False,original_bytes_modified=False,
        scope='Experimental source with curated byte-identical evidence excerpts; full historical archives and arbitrary binaries are private',
        operational_release=False,limitations=['Neutral presentation does not resolve inherited policy-contract test failures',
            'Tests and features requiring private archives remain optional/unavailable in a source-only checkout',
            'No new SITL execution, source authentication or physical-flight accreditation implied'])
    (out/'PUBLICATION_MANIFEST.json').write_text(json.dumps(result,indent=2)+'\n')
    (out/'PUBLICATION_SCOPE.md').write_text('# Public source snapshot\n\n'+result['scope']+'\n\nSource commit: `'+result['source_head']+'`. Original history is retained privately and has not been rewritten.\n\n'+ '\n'.join('- '+s for s in result['limitations'])+'\n')
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=Path.cwd());p.add_argument('--out',type=Path,required=True)
    p.add_argument('--terms-file',type=Path,required=True);p.add_argument('--classification',type=Path,required=True);p.add_argument('--exceptions',type=Path,required=True)
    a=p.parse_args()
    if a.terms_file.resolve().is_relative_to(a.root.resolve()):p.error('term policy must stay outside the publication tree')
    r=export_source(a.root,a.out,*[json.loads(f.read_bytes())for f in(a.terms_file,a.classification,a.exceptions)])
    print(json.dumps(dict(source_head=r['source_head'],copied=sum(f['action']=='COPIED_IDENTICALLY'for f in r['files']),withheld=sum(f['action']=='WITHHELD'for f in r['files']))))


if __name__=='__main__':main()
