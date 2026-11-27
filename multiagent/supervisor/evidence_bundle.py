"""Bounded, read-only access to checksum-indexed evidence. Checksums do not authenticate an author."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path


def sha(raw):return hashlib.sha256(raw).hexdigest()


class VerifiedBundle:
    def __init__(self,root):
        self.root=Path(root).resolve();self.index_raw=(self.root/'artifacts.json').read_bytes()
        if len(self.index_raw)>8*1024*1024:raise ValueError('index too large')
        self.index=json.loads(self.index_raw)
        if self.index.get('schema')!='tfg.pipeline-artifacts/1'or not isinstance(self.index.get('files'),dict):raise ValueError('index schema')
        self.files=self.index['files']

    def read(self,name,limit=8*1024*1024):
        if name not in self.files:raise KeyError(name)
        path=(self.root/name).resolve()
        if not path.is_relative_to(self.root)or not path.is_file()or path.stat().st_size>limit:raise KeyError(name)
        raw=path.read_bytes()
        if sha(raw)!=self.files[name]:raise KeyError('artifact checksum mismatch')
        return raw

    def json(self,name):return json.loads(self.read(name))

    def verify(self):
        for name in self.files:self.read(name)
        return len(self.files)
