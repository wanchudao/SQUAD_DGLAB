"""Ring calibration eligibility cannot bypass frame and icon validity."""
import copy,json,tempfile,unittest
from pathlib import Path
import cv2,numpy as np
from squad_v2.config import resources
from squad_v2.vehicle_reader import VehicleReader

class FixedLocator:
    device='offline fixed test box'
    def clear(self):pass
    def locate(self,frame):return {'bbox':[650.,790.,1270.,995.]}

class RingQualificationTests(unittest.TestCase):
    def setUp(self):
        self.reader=VehicleReader(locator=FixedLocator())
        self.image=cv2.imdecode(np.fromfile(str(sorted(Path(r'E:\SQUAD_PICTURE').glob('*.jpg'))[0]),np.uint8),1)
    def test_missing_profile_disables_only_ring_output(self):
        self.reader.cal.pop('ring_feedback_qualification',None)
        value=self.reader.run(self.image)
        self.assertTrue(value['hud_valid']);self.assertTrue(value['components']['hull']['feedback_eligible'])
        for key in ('ammo','turret','engine','mobility'):
            self.assertTrue(value['components'][key]['readable'])
            self.assertFalse(value['components'][key]['feedback_eligible'])
    def test_component_scope_and_resolution_gate(self):
        self.reader.cal['ring_feedback_qualification']={'resolution':[1920,1080],'geometry_version':'native-fixed-ring-v1','components':['engine']}
        result=self.reader.run(self.image)
        self.assertTrue(result['components']['engine']['feedback_eligible'])
        for key in ('ammo','turret','mobility'):self.assertFalse(result['components'][key]['feedback_eligible'])
        self.reader.cal['ring_feedback_qualification']['resolution']=[1280,720];self.reader.clear()
        self.assertFalse(self.reader.run(self.image)['components']['engine']['feedback_eligible'])
    def test_qualified_profile_cannot_turn_occlusion_or_absence_into_zero(self):
        self.reader.cal['ring_feedback_qualification']={'resolution':[1920,1080],'geometry_version':'native-fixed-ring-v1','components':['ammo','turret','engine','mobility']}
        changed=self.image.copy();changed[902:961,645:758]=0
        result=self.reader.run(changed)
        for key in ('ammo','turret'):
            self.assertFalse(result['components'][key]['feedback_eligible']);self.assertIsNone(result['components'][key]['ratio'])
        self.reader.clear();bad=self.reader.run(np.zeros_like(self.image))
        self.assertFalse(bad['hud_valid'])
        self.assertTrue(all(not p['feedback_eligible'] and p['ratio'] is None for p in bad['components'].values()))

if __name__=='__main__':unittest.main()
