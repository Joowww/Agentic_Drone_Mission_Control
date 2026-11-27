"""Publication review must flag inherited attribution without mutating evidence or Git."""
import hashlib
import subprocess
from tools.publication_review import review


def test_tree_history_and_exact_runtime_exception(tmp_path):
    def git(*args):return subprocess.check_output(['git','-C',str(tmp_path),*args])
    git('init','-q','-b','feature/review')
    git('config','user.name','Project Engineer');git('config','user.email','engineer@example.test')
    text='ExampleRuntime wire format\n'
    (tmp_path/'runtime.py').write_text(text)
    git('add','.');git('commit','-qm','legacy ExampleRuntime attribution')
    before=git('rev-parse','HEAD')
    allow=[dict(path_sha256=hashlib.sha256(b'runtime.py').hexdigest(),
                line_sha256=hashlib.sha256(text.strip().encode()).hexdigest(),rule='T1')]
    report,private=review(tmp_path,['ExampleRuntime'],allow)
    assert report['tree_blockers']==0 and report['history_blockers']==1
    assert report['allowed_runtime_mentions']==1 and report['status']=='BLOCKED'
    assert all('path'not in f for f in report['findings'])
    assert git('rev-parse','HEAD')==before and (tmp_path/'runtime.py').read_text()==text
    (tmp_path/'runtime.py').write_text(text+'ExampleRuntime credit\n')
    assert review(tmp_path,['ExampleRuntime'],allow)[0]['tree_blockers']==1


def test_candidate_withholds_unsafe_bytes_without_redaction(tmp_path):
    from tools.publication_review import prepare_candidate
    root=tmp_path/'source';root.mkdir()
    def git(*args):return subprocess.check_output(['git','-C',str(root),*args])
    git('init','-q','-b','feature/review')
    git('config','user.name','Project Engineer');git('config','user.email','engineer@example.test')
    (root/'retained.txt').write_bytes(b'engineering contract\n')
    (root/'sealed.txt').write_bytes(b'ExampleCredit original evidence\n')
    (root/'image.dat').write_bytes(b'\x00image')
    git('add','.');git('commit','-qm','test inputs')
    report,private=review(root,['ExampleCredit'])
    manifest=prepare_candidate(root,tmp_path/'candidate',report,private)
    assert manifest['status']=='PARTIAL_REVIEW_CANDIDATE_NOT_A_RELEASE'
    assert (tmp_path/'candidate/retained.txt').read_bytes()==(root/'retained.txt').read_bytes()
    assert not (tmp_path/'candidate/sealed.txt').exists()and not(tmp_path/'candidate/image.dat').exists()
    assert (root/'sealed.txt').read_bytes()==b'ExampleCredit original evidence\n'
    assert not(tmp_path/'candidate/.git').exists()and len([r for r in manifest['source_files']if r['action']=='WITHHELD'])==2
