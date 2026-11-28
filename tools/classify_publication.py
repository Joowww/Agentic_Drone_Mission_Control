"""Classify a frozen private review ledger without rescanning or altering historical evidence."""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path


def sha(raw):return hashlib.sha256(raw).hexdigest()


def classify(root,review,locations,decisions):
    root=Path(root);policy={r['path_sha256']:r for r in decisions};rows=[];exceptions=[]
    cache={}
    for i,finding in enumerate(locations):
        path_hash=finding.get('path_sha256');decision=policy.get(path_hash)
        if finding['scope']=='history':category='E';decision={'reason':'COMMIT_METADATA_REVIEW'}
        elif decision is None:raise ValueError('unclassified file '+str(path_hash))
        else:category=decision['category']
        if category not in {'A','B','C','D','E'}:raise ValueError('category')
        filename=finding.get('path');current_hash=None;present=False
        if filename:
            if filename not in cache:
                path=root/filename;raw=path.read_bytes()if path.is_file()else None
                cache[filename]=(sha(raw)if raw is not None else None,
                    {sha(line.encode())for line in raw.decode(errors='replace').splitlines()}if raw is not None else set())
            current_hash,line_hashes=cache[filename]
            present=finding.get('line_sha256')in line_hashes if finding['scope']=='tree'else current_hash is not None
        original_hash=review['files_sha256_by_path_hash'].get(path_hash)
        if category in{'A','B'}:
            status='LEGITIMATE_EXACT_REFERENCE'if present else'REFERENCE_CHANGED_REVIEW_REQUIRED'
            if present and finding['scope']=='tree':exceptions.append(dict(path_sha256=path_hash,line_sha256=finding['line_sha256'],rule=finding['rule'],criterion=decision['reason']))
        elif category=='C':status='ORIGINAL_BYTES_PRESERVED'if current_hash==original_hash else'ARCHIVE_INTEGRITY_PROBLEM'
        elif category=='D':status='RESOLVED_IN_CURRENT_SOURCE'if not present else'PUBLICATION_EDIT_PENDING'
        else:status='METADATA_REVIEW_REQUIRED'
        rows.append(dict(original_finding=i,path_sha256=path_hash,rule=finding['rule'],category=category,status=status,
                         reason=decision['reason'],original_file_sha256=original_hash,current_file_sha256=current_hash))
    counts=Counter(r['category']for r in rows);statuses=Counter(r['status']for r in rows)
    return dict(schema='tfg.publication-classification/1',source_review_head=review['source_head'],
        original_findings=len(rows),categories={c:counts[c]for c in 'ABCDE'},statuses=dict(statuses),findings=rows,
        limits=['Classifies the frozen reviewed ledger, not every possible future name',
                'Historical bytes stay private when incompatible with publication policy',
                'A/B exceptions require exact path, line and rule hashes; no global provider exemption']),exceptions


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=Path.cwd())
    p.add_argument('--review',type=Path,required=True);p.add_argument('--locations',type=Path,required=True)
    p.add_argument('--decisions',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--exceptions-out',type=Path,required=True)
    a=p.parse_args();result,exceptions=classify(a.root,*[json.loads(path.read_bytes())for path in(a.review,a.locations,a.decisions)])
    a.out.write_text(json.dumps(result,indent=2)+'\n');a.exceptions_out.write_text(json.dumps(exceptions,indent=2)+'\n')
    print(json.dumps(dict(categories=result['categories'],statuses=result['statuses'])))


if __name__=='__main__':main()
