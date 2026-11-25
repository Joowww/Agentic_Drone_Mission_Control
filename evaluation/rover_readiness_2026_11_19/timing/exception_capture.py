import json,os,time
from pathlib import Path

def pytest_configure(config):
    from tools.rover_pipe_session import PipeRos2Session
    original=PipeRos2Session.exchange
    def exchange(self,*args,**kwargs):
        try:
            return original(self,*args,**kwargs)
        except TimeoutError as error:
            record={'at_monotonic_s':time.monotonic(),'diagnostic':getattr(error,'diagnostic',{}),
                    'session_broken':self.broken,'effects_uncertain':self.effects_uncertain,
                    'last_budget':self.last_budget,'timings':self.timings}
            Path(os.environ['TIMING_CAPTURE_OUT']).write_text(json.dumps(record,indent=2,default=str)+'\n')
            raise
    PipeRos2Session.exchange=exchange
