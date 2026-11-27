"""Classification must preserve archives and cannot silently allow a changed reference."""
import hashlib
from tools.classify_publication import classify


def h(raw):return hashlib.sha256(raw).hexdigest()


def test_classification_distinguishes_runtime_history_and_resolved_presentation(tmp_path):
    originals={'runtime.txt':b'ExampleProvider wire API\n','sealed.txt':b'ExampleCredit recorded provenance\n','current.txt':b'ExampleCredit presentation\n'}
    rows=[];hashes={};decisions=[]
    for (name,raw),category in zip(originals.items(),'ACD'):
        (tmp_path/name).write_bytes(raw);path=h(name.encode());hashes[path]=h(raw)
        rows.append(dict(scope='tree',path=name,path_sha256=path,line_sha256=h(raw.strip()),rule='T1'))
        decisions.append(dict(path_sha256=path,category=category,reason='TEST_EXPLICIT_REVIEW'))
    (tmp_path/'current.txt').write_text('Technical presentation\n')
    report,allowed=classify(tmp_path,dict(source_head='f'*40,files_sha256_by_path_hash=hashes),rows,decisions)
    assert report['statuses']=={'LEGITIMATE_EXACT_REFERENCE':1,'ORIGINAL_BYTES_PRESERVED':1,'RESOLVED_IN_CURRENT_SOURCE':1}
    assert len(allowed)==1 and report['categories']['E']==0
    (tmp_path/'sealed.txt').write_text('altered\n')
    bad,_=classify(tmp_path,dict(source_head='f'*40,files_sha256_by_path_hash=hashes),rows,decisions)
    assert bad['statuses']['ARCHIVE_INTEGRITY_PROBLEM']==1
