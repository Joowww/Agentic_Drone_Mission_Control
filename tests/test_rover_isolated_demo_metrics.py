"""Synthetic offline traces: never simulation execution evidence."""
import copy
import importlib.util
from pathlib import Path
import unittest

path=Path(__file__).resolve().parents[1]/'simulation/ros2_gazebo/demo_20261124/measure.py'
spec=importlib.util.spec_from_file_location('demo_metrics',path)
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class Metrics(unittest.TestCase):
    def trace(self):
        rows=[]
        for i in range(123):
            x=0 if i<=10 else min(1,(i-10)/100)
            rows.append({'kind':'odometry','monotonic':i/10,'frame':'odom','child_frame':'base_link',
                         'x':x,'y':0.,'yaw':0.,'speed':0.1 if 10<i<=110 else 0.})
        return rows
    def test_one_meter_measured_and_stopped(self):
        r=m.measure(self.trace())
        self.assertTrue(r['measurement_pass']);self.assertAlmostEqual(r['displacement_m'],1)
        self.assertAlmostEqual(r['goal_error_m'],0);self.assertTrue(r['stopped'])
    def test_no_displacement_never_passes(self):
        rows=self.trace()
        for r in rows:r.update(x=0.,speed=0.)
        self.assertFalse(m.measure(rows)['measurement_pass'])
    def test_reached_goal_without_stop_never_passes(self):
        rows=self.trace()
        for r in rows[-11:]:r['speed']=0.1
        self.assertFalse(m.measure(rows)['measurement_pass'])
    def test_discontinuous_trace_is_not_a_measurement(self):
        rows=self.trace();rows[30]['frame']='unknown'
        self.assertFalse(m.measure(rows)['measured'])
if __name__=='__main__':unittest.main()
