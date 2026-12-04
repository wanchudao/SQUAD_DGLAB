"""Placement and timing safety with native calibration pixels and a fake CNN."""
import unittest
from unittest.mock import patch
import numpy as np
from squad_v2.vehicle_reader import VehicleReader

class Locator:
    device='offline fixture'
    def __init__(self,dx=0,dy=0):
        self.calls=0;self.value={'bbox':[650+dx,790+dy,1270+dx,995+dy],'confidence':.95}
    def clear(self):pass
    def locate(self,frame):self.calls+=1;return self.value

class NativePlacement(unittest.TestCase):
    def make(self,dx=0,dy=0):
        locator=Locator(dx,dy);reader=VehicleReader(locator=locator)
        frame=np.zeros((1080,1920,3),np.uint8)
        for key,name in [('speed_arc_01','speed_arc'),('marker','marker')]:
            x,y,_,_=reader.cal['anchor_regions'][name];image=reader.images[key]
            h,w=image.shape[:2];frame[y+dy:y+dy+h,x+dx:x+dx+w]=image
        frame[975+dy:980+dy,861+dx:1011+dx]=255
        return reader,locator,frame
    def test_cnn_coarse_box_places_native_anchors_and_hull(self):
        reader,locator,frame=self.make(75,-20)
        output=reader.run(frame)
        self.assertTrue(output['hud_valid'],output['reason'])
        self.assertEqual(output['refined_offset'],[75,-20])
        hull=output['components']['hull']
        self.assertTrue(hull['feedback_eligible'])
        self.assertEqual(hull['endpoint_x'],1086)
        self.assertAlmostEqual(hull['ratio'],150/199,places=3)
        reader.clear();locator.value={'bbox':[650,790,1270,995],'confidence':.95}
        self.assertFalse(reader.run(frame)['hud_valid'])
    def test_point_two_anchor_check_point_five_cnn_reacquisition_and_clear(self):
        reader,locator,frame=self.make()
        with patch('squad_v2.vehicle_reader.time.monotonic') as clock:
            clock.return_value=10.;self.assertTrue(reader.run(frame)['hud_valid'])
            clock.return_value=10.1;self.assertTrue(reader.run(frame)['hud_valid'])
            self.assertEqual(locator.calls,1)
            clock.return_value=10.21
            self.assertFalse(reader.run(np.zeros_like(frame))['hud_valid'])
            self.assertEqual(locator.calls,1)
            clock.return_value=10.51;self.assertTrue(reader.run(frame)['hud_valid'])
            self.assertEqual(locator.calls,2)
            reader.clear();clock.return_value=10.52;self.assertTrue(reader.run(frame)['hud_valid'])
            self.assertEqual(locator.calls,3)
    def test_ttl_and_resolution_never_preserve_feedback(self):
        reader,locator,frame=self.make()
        with patch('squad_v2.vehicle_reader.time.monotonic') as clock:
            clock.return_value=10.;self.assertTrue(reader.run(frame)['hud_valid'])
            reader._last_cnn=11.1
            clock.return_value=11.11;output=reader.run(frame)
            self.assertFalse(output['hud_valid']);self.assertIn('stale',output['reason'])
            output=reader.run(np.zeros((1440,2560,3),np.uint8))
            self.assertFalse(output['hud_valid'])
            self.assertIsNone(reader._last_box)
            self.assertTrue(all(not c['feedback_eligible'] for c in output['components'].values()))
    def test_alternative_three_anchors_require_identity_and_one_pixel_agreement(self):
        reader,locator,frame=self.make()
        frame[775:860,900:1010]=0  # no speed-arc evidence
        for key,name in [('engine_01','engine'),('track_01','mobility')]:
            x,y=reader.cal['fixed_slots'][name];image=reader.images[key]
            h,w=image.shape[:2];frame[y-11:y-11+h,x-12:x-12+w]=image
        output=reader.run(frame)
        self.assertTrue(output['hud_valid'],output['reason'])
        self.assertEqual(output['anchors_used'],['marker','engine','mobility'])
        self.assertLess(output['anchor_scores']['speed_arc'],.70)
        # A missing identity cannot be replaced by the other two anchors.
        missing=frame.copy();missing[920:947,1170:1205]=0
        reader.clear();self.assertFalse(reader.run(missing)['hud_valid'])
        # Three recognizable icons with inconsistent native positions are rejected.
        mismatch=frame.copy();x,y=reader.cal['fixed_slots']['mobility'];image=reader.images['track_01']
        h,w=image.shape[:2];mismatch[y-11:y-11+h,x-12:x-12+w]=0
        mismatch[y-11:y-11+h,x-9:x-9+w]=image
        reader.clear();output=reader.run(mismatch)
        self.assertFalse(output['hud_valid']);self.assertIn('disagree',output['reason'])

if __name__=='__main__':unittest.main()
