"""Check the actual state payload consumed by GUI/API, not only component internals."""
import unittest
from tests_v2 import test_vehicle_integration_review as fixtures
from squad_v2.gui import Desktop
from tests_v2.test_engine import until

class StatusFields(unittest.TestCase):
    def setUp(self):
        self.rig=fixtures.Review()
        self.rig.setUp()
    def tearDown(self):self.rig.tearDown()
    def test_observation_baseline_is_visible_to_gui_and_api(self):
        engine=self.rig.make(False)
        until(lambda:engine.status()['vehicle'].get('baseline_ready'))
        # Empty-task cleanup must not change a disabled feature into idle output.
        with engine.lock: engine._cancel_feedback()
        v=engine.status()['vehicle']
        self.assertTrue(v['components']['hull']['baseline_ready'])
        self.assertIn('基线就绪',Desktop.format_vehicle(v))
        self.assertNotIn('基线未就绪',Desktop.format_vehicle(v))
        self.assertEqual(v['feedback_reason'],'载具反馈关闭')
    def test_active_feedback_has_reason_and_component_then_clears_on_stop(self):
        engine=self.rig.make(True)
        until(lambda:engine.status()['vehicle'].get('feedback_event')=='vehicle_low')
        v=engine.status()['vehicle']
        self.assertTrue(v['feedback_active']);self.assertEqual(v['feedback_component'],'hull')
        self.assertIn('非设备执行确认',v['feedback_reason'])
        engine.stop();v=engine.status()['vehicle']
        self.assertFalse(v['baseline_ready']);self.assertFalse(v['feedback_active']);self.assertIsNone(v['feedback_event'])

if __name__=='__main__':unittest.main()
