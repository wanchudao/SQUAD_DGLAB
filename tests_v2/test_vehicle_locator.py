import unittest
import numpy as np
from squad_v2.vehicle_locator import VehicleLocator
class FakeSession:
 def __init__(self,det):self.det=det
 def run(self,*args):return [self.det]
class LocatorRules(unittest.TestCase):
 def locator(self, boxes):
  arr=np.zeros((1,5,8400),np.float32)
  if boxes:arr[0,:,:len(boxes)]=np.asarray(boxes,dtype=np.float32).T
  obj=VehicleLocator.__new__(VehicleLocator);obj.input_name='image';obj.session=FakeSession(arr);return obj
 def test_single_box_maps_back_from_letterbox(self):
  loc=self.locator([[320,420,200,100,.9]])
  out=loc.locate(np.zeros((1080,1920,3),np.uint8));self.assertIsNotNone(out)
  for a,b in zip(out['bbox'],[660,690,1260,990]):self.assertAlmostEqual(a,b,places=3)
 def test_multiple_distinct_boxes_and_low_confidence_reject(self):
  frame=np.zeros((1080,1920,3),np.uint8)
  self.assertIsNone(self.locator([[220,420,100,100,.9],[440,420,100,100,.8]]).locate(frame))
  self.assertIsNone(self.locator([[320,420,200,100,.69]]).locate(frame))
 def test_invalid_image_rejects(self):
  self.assertIsNone(self.locator([]).locate(None))
 def test_nms_suppresses_duplicate_but_not_distinct_candidates(self):
  frame=np.zeros((1080,1920,3),np.uint8)
  result=self.locator([[320,420,200,100,.9],[321,421,200,100,.8]]).locate(frame)
  self.assertIsNotNone(result)
 def test_threshold_is_inclusive_and_invalid_geometry_fails_closed(self):
  frame=np.zeros((1080,1920,3),np.uint8)
  self.assertIsNotNone(self.locator([[320,420,200,100,.70]]).locate(frame))
  for box in ([320,420,-20,100,.9],[320,420,200,100,float('nan')],[320,420,200,100,float('inf')],[10,420,200,100,.9]):
   self.assertIsNone(self.locator([box]).locate(frame))
if __name__=='__main__':unittest.main()
