import unittest
from pathlib import Path
import cv2
import numpy as np
from unittest.mock import patch
from squad_v2.vehicle_reader import VehicleReader

class VehicleReaderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.reader=VehicleReader()
    def test_invalid_frames_never_create_values(self):
        for frame in (None,np.zeros((720,1280,3),np.uint8),np.zeros((1080,1920,3),np.uint8)):
            result=self.reader.run(frame)
            self.assertFalse(result['hud_valid'])
            self.assertTrue(all(c['ratio'] is None and not c['feedback_eligible'] for c in result['components'].values()))
    def test_missing_hud_retries_next_frame_then_caches_valid_location(self):
        path=Path(r'E:\SQUAD_PICTURE\20261031191632_1.jpg')
        if not path.is_file():self.skipTest('native HUD fixture unavailable')
        frame=cv2.imdecode(np.fromfile(str(path),np.uint8),1)
        class Locator:
            device='offline location sequence'
            def __init__(self):self.calls=0
            def clear(self):pass
            def locate(self,image):
                self.calls+=1
                return None if self.calls==1 else {'bbox':[650.,790.,1270.,995.],'confidence':1.}
        locator=Locator();reader=VehicleReader(locator=locator)
        with patch('squad_v2.vehicle_reader.time.monotonic',return_value=1000.):
            self.assertFalse(reader.run(frame)['hud_valid'])
        with patch('squad_v2.vehicle_reader.time.monotonic',return_value=1000.2):
            self.assertTrue(reader.run(frame)['hud_valid'])
        self.assertEqual(locator.calls,2)
        with patch('squad_v2.vehicle_reader.time.monotonic',return_value=1000.4):
            self.assertTrue(reader.run(frame)['hud_valid'])
        self.assertEqual(locator.calls,2)
    def test_new_frame_without_anchors_invalidates_cached_hud_immediately(self):
        path=Path(r'E:\SQUAD_PICTURE\20261031191632_1.jpg')
        if not path.is_file():self.skipTest('native HUD fixture unavailable')
        frame=cv2.imdecode(np.fromfile(str(path),np.uint8),1)
        class Locator:
            device='offline coarse position'
            def clear(self):pass
            def locate(self,image):return {'bbox':[650.,790.,1270.,995.],'confidence':1.}
        reader=VehicleReader(locator=Locator())
        with patch('squad_v2.vehicle_reader.time.monotonic',return_value=1000.):
            self.assertTrue(reader.run(frame)['hud_valid'])
        with patch('squad_v2.vehicle_reader.time.monotonic',return_value=1000.1):
            result=reader.run(np.zeros_like(frame))
            self.assertFalse(result['hud_valid'])
            self.assertTrue(all(p['ratio'] is None for p in result['components'].values()))
    def test_center_gear_perturbation_when_available(self):
        paths=sorted(Path(r'E:\SQUAD_PICTURE').glob('*.jpg'))
        if len(paths)!=50:self.skipTest('50 source screenshots unavailable')
        for i in (1,2,15,21,34,40,48):
            frame=cv2.imdecode(np.fromfile(str(paths[i-1]),np.uint8),1)
            self.reader.clear()  # Unrelated static images do not share capture TTL.
            original=self.reader.run(frame)
            for symbol in ('','1','2','3','5','R'):
                changed=frame.copy();cv2.rectangle(changed,(938,886),(978,924),(30,30,30),-1)
                if symbol:cv2.putText(changed,symbol,(946,914),cv2.FONT_HERSHEY_SIMPLEX,.55,(255,255,255),1,cv2.LINE_AA)
                self.reader.clear()
                result=self.reader.run(changed)
                self.assertEqual(result['hud_valid'],original['hud_valid'])
                self.assertEqual(result['components'],original['components'])
    def test_static_screens_when_available(self):
        source=Path(r'E:\SQUAD_PICTURE')
        paths=sorted(source.glob('*.jpg'))
        if len(paths)!=50:self.skipTest('50 source screenshots unavailable')
        for i in (1,2,5,22,25,28,32,40,41,48):
            self.reader.clear()  # Each static fixture represents a different source instant.
            frame=cv2.imdecode(np.fromfile(str(paths[i-1]),np.uint8),cv2.IMREAD_COLOR)
            r=self.reader.run(frame)
            self.assertEqual(r['hud_valid'],i not in (2,5,40,41),i)
        self.reader.clear()
        sample=self.reader.run(cv2.imdecode(np.fromfile(str(paths[25]),np.uint8),1))['components']['hull']
        self.assertTrue(sample['feedback_eligible']);self.assertAlmostEqual(sample['ratio'],150/199,places=3)
        self.reader.clear()
        damaged=self.reader.run(cv2.imdecode(np.fromfile(str(paths[23]),np.uint8),1))['components']['mobility']
        self.assertTrue(damaged['feedback_eligible']);self.assertEqual(damaged['ratio'],0.)

if __name__=='__main__': unittest.main()
