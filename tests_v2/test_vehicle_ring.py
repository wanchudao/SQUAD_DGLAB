import unittest
from pathlib import Path
import cv2,numpy as np
from squad_v2.vehicle_ring import read_ring

class NativeRingSafety(unittest.TestCase):
    def test_blank_and_red_icon_without_ring_do_not_become_zero(self):
        image=np.zeros((1080,1920,3),np.uint8)
        self.assertIsNone(read_ring(image,1241)['ratio'])
        image[923:942,1230:1252]=(0,0,255)
        self.assertIsNone(read_ring(image,1241)['ratio'])
    def test_observation_states_never_enable_feedback(self):
        files=sorted(Path(r'E:\SQUAD_PICTURE').glob('*.jpg'))
        for index,x,state in [(1,678,'full'),(24,1241,'empty'),(26,731,'partial')]:
            image=cv2.imdecode(np.fromfile(files[index-1],np.uint8),1)
            result=read_ring(image,x)
            self.assertEqual(result['visual_state'],state)
            self.assertFalse(result['feedback_eligible'])
    def test_unvalidated_scale_is_not_resampled(self):
        result=read_ring(np.zeros((1080,1920,3),np.uint8),1241,radius_scale=1.3)
        self.assertFalse(result['readable']);self.assertIsNone(result['ratio'])
