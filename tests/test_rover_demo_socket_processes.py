"""Offline synthetic proc trees only; no execution evidence or simulated vehicle."""
import importlib.util
from pathlib import Path
import pytest
_spec=importlib.util.spec_from_file_location('socket_test_helpers',Path(__file__).with_name('test_rover_socket_inventory.py'))
_helpers=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_helpers)
tree,process,put,stat,FixtureClock,writer=(_helpers.tree,_helpers.process,_helpers.put,_helpers.stat,_helpers.FixtureClock,_helpers.writer)

p=Path(__file__).parents[1]/'gazebo/ros2_gazebo/sim/demo_20261124/diagnostic_helpers/socket_inventory.py'
spec=importlib.util.spec_from_file_location('ros2_gazebo.rover_xrce_trace.demo_socket_processes_test',p)
s=importlib.util.module_from_spec(spec);spec.loader.exec_module(s)

def collect(tree,reader=None):
    return s.collect(tree[1],reader=reader or s.Reader(tree[0],clock=FixtureClock()))

def zombie(root,pid=181,ticks=40):
    process(root,pid,ticks)
    put(root,f'{pid}/stat',stat(pid,ticks).replace(') S ',') Z '))

@pytest.mark.parametrize('comm',[b'a b',b'a ) b ( c )',b'line\n) name',b'nonutf\xff)name'])
def test_stat_comm_does_not_change_pid_state_or_starttime(comm):
    raw=b'181 ('+comm+b') '+b' '.join([b'S',b'1']+[b'0']*17+[b'456'])
    assert s.parse_process_stat(raw,181)=={'pid':181,'state':'S','ppid':1,'start_ticks':456}

@pytest.mark.parametrize('raw',[b'182 (name) S 1 '+b'0 '*17+b'456',b'181 no-parentheses S 1',b'181 (name) ? 1 '+b'0 '*17+b'456'])
def test_invalid_or_different_namespace_pid_shape_is_not_accepted(raw):
    with pytest.raises(s.Incomplete):s.parse_process_stat(raw,181)

def test_unrelated_terminal_process_must_prove_empty_fds_twice(tree):
    zombie(tree[0]);result=collect(tree)
    assert result['snapshot_state']=='REPEATED_READS_AGREE',result['reasons']
    assert len(result['terminal_non_owners'])==2
    assert all(x['pid']==181 and x['state']=='Z' and x['start_ticks']==40 for x in result['terminal_non_owners'])
    assert s.match_peer(result,writer(),'trial')['link_state']=='EXACT_ENDPOINT_UNIQUE_VISIBLE_PROCESS_CANDIDATE'
    assert result['source_association_verified'] is False

@pytest.mark.parametrize('kind',['fd','recycled','unreadable'])
def test_terminal_process_is_not_excluded_on_ambiguity(tree,kind):
    root,_=tree;zombie(root)
    if kind=='fd':(root/'181/fd/5').symlink_to('socket:[42]')
    class Changing(s.Reader):
        seen=0
        def get(self,relative,operation='bytes',limit=65536):
            if kind=='unreadable' and relative=='181/fd':raise s.Incomplete('EACCES')
            value=super().get(relative,operation,limit)
            if kind=='recycled' and relative=='181/stat':
                self.seen+=1
                if self.seen==1:put(root,'181/stat',stat(181,999).replace(') S ',') Z '))
            return value
    result=collect(tree,Changing(root,clock=FixtureClock()))
    assert result['snapshot_state']=='INCOMPLETE' and not result['associations']

@pytest.mark.parametrize('pid',[100,200,300])
def test_live_owner_or_protected_identity_cannot_be_promoted_from_zombie(tree,pid):
    root,_=tree;put(root,f'{pid}/stat',stat(pid,{100:10,200:20,300:30}[pid]).replace(') S ',') Z '))
    result=collect(tree)
    assert result['snapshot_state']=='INCOMPLETE'

def test_foreign_namespace_owner_stays_ambiguous(tree):
    root,_=tree;(root/'200/ns/net').unlink();(root/'200/ns/net').symlink_to('net:[999]')
    result=collect(tree)
    assert s.match_peer(result,writer(),'trial')['link_state']=='FOREIGN_NAMESPACE_OWNER_AMBIGUOUS'


def test_new_diagnostics_round_trip_through_original_offline_decoder(tree):
    from ros2_gazebo.rover_xrce_trace import socket_inventory as original
    zombie(tree[0]);result=collect(tree)
    wire=s.pack_inventory(result);decoded=original._unpack_inventory(wire)
    assert decoded['process_observations'] and len(decoded['terminal_non_owners'])==2
    assert original.match_peer(wire,writer(),'trial')['link_state']=='EXACT_ENDPOINT_UNIQUE_VISIBLE_PROCESS_CANDIDATE'
