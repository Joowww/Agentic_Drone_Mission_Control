"""Read-only publication gate. Policies and full findings stay outside the checkout.

A clean worktree does not imply clean ancestry. No rewriting, redaction, renaming of
historical artifacts, or Git initialization is performed by this command.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import shutil


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args])


def review(root, terms, allowed=()):
    root = Path(root).resolve()
    if not terms or any(not isinstance(t, str) or not t.strip() for t in terms):
        raise ValueError('nonempty external term policy required')
    allowed = {(a['path_sha256'], a['line_sha256'], a['rule']) for a in allowed}
    def matches(text):
        return [f'T{i+1}' for i, term in enumerate(terms) if term.casefold() in text.casefold()]
    private = []
    files = sorted(set(git(root, 'ls-files', '--cached', '--others', '--exclude-standard', '-z').decode().split('\0')) - {''})
    file_hashes = {}
    for filename in files:
        path = root / filename
        if not path.is_file():
            continue
        raw = path.read_bytes()
        path_hash = sha(filename.encode())
        file_hashes[path_hash] = sha(raw)
        for rule in matches(filename):
            private.append(dict(scope='path', path=filename, path_sha256=path_hash, rule=rule, allowed=False))
        if b'\0' in raw:
            # Binary publication requires a separate metadata/content review.
            continue
        for line_number, line in enumerate(raw.decode(errors='replace').splitlines(), 1):
            line_hash = sha(line.encode())
            for rule in matches(line):
                private.append(dict(scope='tree', path=filename, path_sha256=path_hash, line=line_number,
                    line_sha256=line_hash, rule=rule, allowed=(path_hash, line_hash, rule) in allowed))
    history = git(root, 'log', '--format=%H%x00%an%x00%ae%x00%cn%x00%ce%x00%B%x00').decode(errors='replace')
    fields = history.split('\0')
    history_records = []
    for offset in range(0, len(fields)-5, 6):
        commit, author, email, committer, committer_email, body = fields[offset:offset+6]
        commit = commit.strip()
        if not commit:
            continue
        for field, text in [('author', author), ('email', email), ('committer', committer), ('committer_email', committer_email), ('message', body)]:
            for rule in matches(text):
                history_records.append(dict(scope='history', commit=commit, field=field, rule=rule, allowed=False))
    branch = git(root, 'branch', '--show-current').decode().strip()
    branch_rules = matches(branch)
    private += history_records
    public = dict(schema='tfg.publication-review/1', source_head=git(root, 'rev-parse', 'HEAD').decode().strip(),
        policy_sha256=sha(json.dumps(terms, ensure_ascii=False).encode()),
        branch_clean=not branch_rules, branch_rules=branch_rules,
        tracked_and_new_files=len(file_hashes), binary_review_required=True,
        allowed_runtime_mentions=sum(f['allowed'] for f in private),
        tree_blockers=sum(not f['allowed'] and f['scope'] in {'tree','path'} for f in private),
        history_blockers=len(history_records),
        ancestry_rewritten=False, historical_bytes_modified=False,
        files_sha256_by_path_hash=file_hashes,
        findings=[{k:v for k,v in f.items() if k!='path'} for f in private])
    public['status'] = 'BLOCKED' if public['tree_blockers'] or public['history_blockers'] or branch_rules else 'TEXT_REVIEW_PASSED_BINARY_REVIEW_PENDING'
    return public, private


def prepare_candidate(root, out, public, private):
    """Copy reviewed text bytes only. This is a partial review artifact, never a release."""
    root=Path(root).resolve();out=Path(out).resolve()
    if out.is_relative_to(root) or root.is_relative_to(out) or out.exists():
        raise ValueError('candidate must be a new independent directory outside the checkout')
    blocked={f['path_sha256']for f in private if f['scope']in {'tree','path'}and not f['allowed']}
    out.mkdir(parents=True);manifest=[]
    names=set(git(root,'ls-files','--cached','--others','--exclude-standard','-z').decode().split('\0'))-{''}
    for filename in sorted(names):
        p=root/filename;path_hash=sha(filename.encode())
        if not p.is_file():continue
        raw=p.read_bytes();reason=None
        if path_hash in blocked:reason='UNRESOLVED_REFERENCE'
        elif p.is_symlink():reason='SYMLINK_REVIEW_REQUIRED'
        elif b'\0'in raw:reason='BINARY_REVIEW_REQUIRED'
        row=dict(path_sha256=path_hash,sha256=sha(raw),action='WITHHELD'if reason else'COPIED_IDENTICALLY',reason=reason)
        if not reason:
            target=out/filename;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,target);row['published_path']=filename
        manifest.append(row)
    result=dict(schema='tfg.publication-candidate/1',status='PARTIAL_REVIEW_CANDIDATE_NOT_A_RELEASE',
        source_head=public['source_head'],source_files=manifest,history_included=False,source_bytes_modified=False,
        limitations=['Withheld files may break legacy imports and links','No original Git ancestry included',
                    'Original archives remain private and unchanged','Only independently tested entrypoints are demonstrated'])
    (out/'PUBLICATION_MANIFEST.json').write_text(json.dumps(result,indent=2)+'\n')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--terms-file', type=Path, required=True)
    parser.add_argument('--allowed-runtime', type=Path)
    parser.add_argument('--private-report', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--prepare-candidate', type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    if args.terms_file.resolve().is_relative_to(root) or args.private_report.resolve().is_relative_to(root):
        parser.error('term policy and detailed findings must remain outside the publication tree')
    allowed = json.loads(args.allowed_runtime.read_bytes()) if args.allowed_runtime else []
    public, private = review(root, json.loads(args.terms_file.read_bytes()), allowed)
    args.private_report.write_text(json.dumps(private, indent=2)+'\n')
    if args.prepare_candidate:prepare_candidate(root,args.prepare_candidate,public,private)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(public, indent=2)+'\n')
    print(json.dumps({k:public[k] for k in ['status','tree_blockers','history_blockers','allowed_runtime_mentions','branch_clean']}))
    return 2 if public['status']=='BLOCKED' else 0


if __name__ == '__main__':
    raise SystemExit(main())
