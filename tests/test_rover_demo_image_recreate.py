"""Only the image replacement operation; all Docker effects are mocked."""
import copy
from tests.test_rover_demo_target import case
from ros2_gazebo import rover_demo_target as d,simulation_lifecycle as life


def test_recreation_preserves_evidence_and_never_starts(case,monkeypatch):
    calls,identity=case
    identity['image_id']=d.BASE_IMAGE
    identity['state'].update(Status='exited',Running=False,Pid=0)
    d.EVIDENCE.mkdir();evidence=d.EVIDENCE/'original-log.txt';evidence.write_bytes(b'preserve')
    def metadata(expected_image=None):
        assert identity['image_id']==(expected_image or d.IMAGE)
        return copy.deepcopy(identity)
    monkeypatch.setattr(d,'metadata',metadata)
    original=d.cli
    def cli(args,timeout=10):
        if args[0]=='rm':calls.append(args);assert args==['rm','exact-id'];return 'exact-id'
        if args[0]=='compose':
            calls.append(args);identity.update(container_id='new-id',image_id=d.IMAGE)
            identity['state'].update(Status='created',Running=False,Pid=0)
            return ''
        return original(args,timeout)
    monkeypatch.setattr(d,'cli',cli)
    r=d.prepare('recreate')
    assert not any(c[0]=='rm' for c in calls)
    result=life.run_lifecycle('recreate',gui=False,profile='rover_only',target_container=d.NAME,
                             demo_scope=r['scope'],demo_authorization=r['required_authorization'])
    assert result['status']=='RECREATED' and result['identity']['state']['Status']=='created'
    assert evidence.read_bytes()==b'preserve'
    assert not any(c[0] in ('start','stop','exec','rmi') for c in calls)
    assert life.locks.restriction() is None
