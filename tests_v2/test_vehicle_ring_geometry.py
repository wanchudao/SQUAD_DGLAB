"""Known-angle, palette, coverage and deterministic native ring checks.

The renderer integrates a Cartesian annular sector at 16x resolution, rather
than using the reader's polar sampler or endpoint detector. These are geometry
unit checks, not independent accuracy validation on the supplied screenshots.
"""
import json
import math
from pathlib import Path
import unittest

import cv2
import numpy as np

from squad_v2.vehicle_ring import read_ring, diagnostic_profile


def render_sector(degrees, colour=(240, 240, 240), x=731, y=933,
                  offset=-.5, base=True, red_icon=True):
    scale = 16
    yy, xx = np.indices((53*scale, 53*scale), dtype=np.float32)
    dx = (xx+.5)/scale-.5-(26+offset)
    dy = (yy+.5)/scale-.5-25
    radius = np.hypot(dx, dy)
    angle = (np.rad2deg(np.arctan2(dy, dx))-90) % 360
    annulus = (radius >= 20.5) & (radius <= 22.55)
    patch = np.zeros((53*scale, 53*scale, 3), np.uint8)
    if base:
        patch[annulus] = (1, 1, 36)
    patch[annulus & (angle < degrees)] = colour
    if red_icon:
        patch[radius < 7] = (0, 0, 235)
    patch = cv2.resize(patch, (53, 53), interpolation=cv2.INTER_AREA)
    image = np.zeros((1080, 1920, 3), np.uint8)
    image[y-26:y+27, x-26:x+27] = patch
    return image


def black_sector(image, start, end, x=731, y=933, offset=-.5):
    image = image.copy()
    yy, xx = np.indices((53, 53), dtype=np.float32)
    angle = (np.rad2deg(np.arctan2(yy-25, xx-26-offset))-90) % 360
    image[y-26:y+27, x-26:x+27][(angle >= start) & (angle <= end)] = 0
    return image


class KnownNativeRingGeometry(unittest.TestCase):
    def test_cartesian_known_angles_and_both_slot_centres(self):
        for offset, x in [(-.5, 731), (.5, 1241)]:
            for colour in [(240,240,240), (200,200,240), (0,120,240), (0,0,235)]:
                for angle in [6,15,30,90,151,180,227,294,306,345,354]:
                    with self.subTest(offset=offset, colour=colour, angle=angle):
                        result = read_ring(render_sector(angle,colour,x=x,offset=offset), x, center_offset_x=offset)
                        self.assertEqual(result['visual_state'], 'partial', result)
                        self.assertAlmostEqual(result['endpoint_degrees'], angle, delta=2.)
                        self.assertAlmostEqual(result['ratio'], angle/360, delta=2/360)
                        self.assertFalse(result['feedback_eligible'])

    def test_full_white_pink_orange_and_red(self):
        for colour in [(240,240,240), (200,200,240), (0,120,240), (0,0,235)]:
            result = read_ring(render_sector(360,colour), 731)
            self.assertEqual(result['visual_state'], 'full', result)
            self.assertEqual(result['ratio'], 1.)
            self.assertFalse(result['feedback_eligible'])

    def test_true_zero_requires_base_and_red_icon(self):
        good = read_ring(render_sector(0), 731)
        self.assertEqual(good['visual_state'], 'empty', good)
        self.assertEqual(good['ratio'], 0.)
        self.assertFalse(good['feedback_eligible'])
        for image in [render_sector(0,base=False), render_sector(0,red_icon=False),
                      black_sector(render_sector(0),280,320)]:
            result = read_ring(image, 731, qualified=True)
            self.assertFalse(result['readable'], result)
            self.assertIsNone(result['ratio'])
            self.assertFalse(result['feedback_eligible'])

    def test_missing_occluded_irregular_and_flat_patches_are_unknown(self):
        invalid = [np.zeros((1080,1920,3), np.uint8),
                   np.full((1080,1920,3),240,np.uint8),
                   black_sector(render_sector(180),240,285),
                   black_sector(render_sector(360),300,359),
                   black_sector(render_sector(294),80,95)]
        # A second island behind the genuine endpoint is not a shorter ring.
        island = render_sector(180)
        other = render_sector(300)
        yy, xx = np.indices((53,53))
        angle=(np.rad2deg(np.arctan2(yy-25,xx-25.5))-90)%360
        patch=island[907:960,705:758]
        patch[(angle>260)&(angle<285)] = other[907:960,705:758][(angle>260)&(angle<285)]
        invalid.append(island)
        late_island = render_sector(180)
        late_patch = late_island[907:960,705:758]
        full_patch = render_sector(360)[907:960,705:758]
        late_mask = (angle>351)&(angle<355)
        late_patch[late_mask] = full_patch[late_mask]
        invalid.append(late_island)
        for image in invalid:
            result = read_ring(image,731,qualified=True)
            self.assertFalse(result['readable'], result)
            self.assertIsNone(result['ratio'])
            self.assertFalse(result['feedback_eligible'])

    def test_known_integer_translation_and_frame_order_do_not_change_measurement(self):
        image = render_sector(227)
        before = read_ring(image,731)
        read_ring(render_sector(15),731)
        read_ring(np.zeros_like(image),731)
        self.assertEqual(read_ring(image,731), before)
        moved = np.zeros_like(image)
        moved[910:963,716:769] = image[907:960,705:758]
        translated = read_ring(moved,742,y=936)
        self.assertEqual(translated['ratio'], before['ratio'])
        self.assertEqual(translated['endpoint_degrees'], before['endpoint_degrees'])
        self.assertEqual(translated['ring_evidence']['center_xy'],[741.5,935.])

    def test_qualification_is_explicit_and_cannot_override_invalid_pixels(self):
        self.assertTrue(read_ring(render_sector(180),731,qualified=True)['feedback_eligible'])
        self.assertFalse(read_ring(render_sector(180),731)['feedback_eligible'])
        self.assertFalse(read_ring(np.zeros((1080,1920,3),np.uint8),731,qualified=True)['feedback_eligible'])

    def test_invalid_format_scale_position_and_offsets_are_finite_json(self):
        for frame, kwargs in [(None,{}), (np.zeros((720,1280,3),np.uint8),{}),
                              (np.zeros((1080,1920,3),np.float32),{}),
                              (render_sector(180),{'radius_scale':1.3}),
                              (render_sector(180),{'radius_scale':float('nan')}),
                              (render_sector(180),{'center_offset_x':0.}),
                              (render_sector(180),{'y':2}),
                              (render_sector(180),{'y':float('nan')})]:
            result = read_ring(frame,731,**kwargs)
            self.assertFalse(result['readable'], result)
            json.dumps(result,allow_nan=False)
        profile = diagnostic_profile(render_sector(180),731)
        self.assertTrue(profile['valid'])
        self.assertEqual(len(profile['angle_degrees']),720)
        self.assertEqual(profile['center_xy'],[730.5,932.])
        json.dumps(profile,allow_nan=False)

    def test_native_small_red_arcs_are_never_collapsed_to_zero(self):
        for angle in [2,3,4]:
            result = read_ring(render_sector(angle,(0,0,235)),731)
            self.assertNotEqual(result['visual_state'],'empty',result)
            self.assertNotEqual(result['ratio'],0.,result)
        files = sorted(Path(r'E:\SQUAD_PICTURE').glob('*.jpg'))
        self.assertEqual(len(files),50)
        for index in [32,33]:
            image = cv2.imdecode(np.fromfile(files[index-1],np.uint8),1)
            result = read_ring(image,731)
            self.assertEqual(result['visual_state'],'partial',result)
            self.assertGreater(result['ratio'],0)
            self.assertLess(result['ratio'],.1)


if __name__ == '__main__':
    unittest.main()
