"""Trusted worker entrypoint. Probe modes are selected by tests, never request data."""
import importlib.util
import json
import os
from pathlib import Path
import resource
import socket
import sys
import time

root=Path(sys.argv[1]).resolve()
# Load trusted modules before restricting filesystem; only validator is re-read inside.
spec=importlib.util.spec_from_file_location("confinement",Path(__file__).with_name("confinement.py"))
conf=importlib.util.module_from_spec(spec); spec.loader.exec_module(conf)
try:
    policy=conf.apply(str(root))
except Exception as error:
    print(json.dumps({"setup_error":type(error).__name__+":"+str(error)}),file=sys.stderr)
    sys.exit(78)
ready=time.perf_counter()
mode=sys.argv[2] if len(sys.argv)>2 else "validate"
if mode=="sleep": time.sleep(20)
if mode=="cpu":
    while True: pass
if mode=="disk": os.write(1,b'x'*262144);sys.exit(7)
if mode=="memory": x=bytearray(512*1024*1024)
if mode=="partial":
    (root/"result.json").write_text('{"status":'); sys.exit(0)
if mode=="exit": sys.exit(7)
if mode=="probe":
    checks={'environment_scrubbed':'FAKE_EETAC_TOKEN' not in os.environ and os.environ.get('HOME')=='/nonexistent'}
    def denied(name,fn):
        try: fn(); checks[name]=False
        except (OSError,PermissionError): checks[name]=True
    denied("outside_read",lambda:Path('/etc/passwd').read_bytes())
    denied("home_read",lambda:list(Path("/home").iterdir()))
    denied("traversal",lambda:(root/'../canary').read_bytes())
    denied("outside_write",lambda:Path('/tmp/tfg-not-permitted').write_text('x'))
    denied("new_file",lambda:(root/'unexpected').write_text('x'))
    denied("network_tcp",lambda:socket.socket(socket.AF_INET,socket.SOCK_STREAM))
    denied("network_udp_dds",lambda:socket.socket(socket.AF_INET,socket.SOCK_DGRAM))
    denied("docker_socket",lambda:socket.socket(socket.AF_UNIX,socket.SOCK_STREAM))
    denied("existing_device",lambda:Path("/dev/null").open("rb"))
    denied("hardware",lambda:Path('/dev/ttyACM0').open('rb'))
    denied("fork",os.fork)
    denied("exec",lambda:os.execv('/bin/true',['true']))
    (root/'result.json').write_text(json.dumps({"probe":checks,"policy":policy}))
    sys.exit(0)
spec=importlib.util.spec_from_file_location('validator',root/'validator.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
request=module.strict_json((root/'request.json').read_bytes())
started=time.perf_counter()
result=module.analyze(request)
if mode=="hash_mismatch": result['plan_hash']='0'*64
result['isolation']=policy
result['worker_ready_monotonic_s']=ready
result['worker_validation_s']=time.perf_counter()-started
result['worker_peak_rss_kib']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
(root/'result.json').write_bytes(module.canonical(result))
