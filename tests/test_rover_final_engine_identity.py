"""Focused checks of the final local Docker identity transport; no real Docker calls."""
import http.client
import json
import socket
from types import SimpleNamespace

import pytest
from ros2_gazebo.rover_xrce_trace import historical_disposition as h


@pytest.fixture
def api(tmp_path,monkeypatch):
    for name in ('DOCKER_HOST','DOCKER_CONTEXT','DOCKER_TLS_VERIFY','DOCKER_CERT_PATH'):
        monkeypatch.delenv(name,raising=False)
    monkeypatch.setenv('DOCKER_CONFIG',str(tmp_path))
    settings={'data':b'{"ID":"exact-engine"}','status':200,'calls':[],'after':None}
    class Sock:
        def settimeout(self,value):settings['calls'].append(('timeout',value))
        def connect(self,path):settings['calls'].append(('socket',path))
    class HTTP:
        def __init__(self,*args,**kw):pass
        def request(self,method,path):
            self.connect();settings['calls'].append((method,path))
        def getresponse(self):
            class Response:
                status=settings['status']
                def read(self,limit):
                    if settings['after']:settings['after']()
                    return settings['data'][:limit]
            return Response()
        def close(self):settings['calls'].append(('close',True))
    monkeypatch.setattr(socket,'socket',lambda *a:Sock())
    monkeypatch.setattr(http.client,'HTTPConnection',HTTP)
    return settings,tmp_path


def test_local_api_reads_same_engine_id_with_original_timeout(api):
    settings,_=api
    assert h._local_engine_identity()=='exact-engine'
    assert ('timeout',3) in settings['calls']
    assert ('socket','/var/run/docker.sock') in settings['calls']
    assert ('GET','/info') in settings['calls']
    assert settings['calls'][-1]==('close',True)


@pytest.mark.parametrize('bad',['status','missing_id','malformed','oversized','context','context_changed','remote'])
def test_local_api_rejects_uncertain_identity_or_context(api,monkeypatch,bad):
    settings,path=api
    if bad=='status':settings['status']=500
    elif bad=='missing_id':settings['data']=b'{}'
    elif bad=='malformed':settings['data']=b'not json'
    elif bad=='oversized':settings['data']=b' '*4194305
    elif bad=='context':(path/'config.json').write_text('{"currentContext":"remote"}')
    elif bad=='context_changed':settings['after']=lambda:(path/'config.json').write_text('{"currentContext":"other"}')
    else:monkeypatch.setenv('DOCKER_HOST','tcp://other:2375')
    with pytest.raises(ValueError):h._local_engine_identity()


def test_final_metadata_still_binds_exact_engine_container_generation(api,monkeypatch):
    settings,_=api
    value={'container_id':'a'*64,'image_id':'sha256:'+'b'*64,'name':'/tfg-ardupilot-gazebo',
           'created_at':'2026-11-20T00:00:00Z','state':{'Status':'running','Running':True,'Pid':12,
           'Paused':False,'Restarting':False,'Dead':False,'StartedAt':'2026-11-24T09:26:25Z'}}
    import subprocess
    calls=[]
    def inspect(argv,**kw):
        calls.append(argv);assert kw['timeout']==3
        return SimpleNamespace(returncode=0,stdout=json.dumps(value))
    monkeypatch.setattr(subprocess,'run',inspect)
    result=h._final_environment_metadata('new-boot')
    assert result['engine_id']=='exact-engine' and result['state']['StartedAt']==value['state']['StartedAt']
    assert len(calls)==1 and calls[0][:2]==['docker','inspect']
    value['state']['Running']=False
    with pytest.raises(ValueError):h._final_environment_metadata('new-boot')
