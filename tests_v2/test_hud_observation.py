import unittest
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from squad_v2.capture import Frame
from squad_v2.hud_observation import HudObservation, _held_overlay, suppression_observation, tactical_map_visible


class HudObservationTest(unittest.TestCase):
    def setUp(self):
        self.pixels = np.full((1080, 1920, 3), 38, dtype=np.uint8)

    def draw_clock(self):
        cv2.circle(self.pixels, (1662, 144), 12, (246, 246, 246), 2)
        cv2.rectangle(self.pixels, (1659, 128), (1665, 133), (246, 246, 246), -1)
        cv2.line(self.pixels, (1662, 137), (1662, 144), (246, 246, 246), 2)
        cv2.line(self.pixels, (1662, 144), (1667, 148), (246, 246, 246), 2)

    def draw_ticket(self):
        points = np.array(((1520, 147), (1538, 129), (1545, 136), (1527, 154)), dtype=np.int32)
        cv2.fillConvexPoly(self.pixels, points, (245, 245, 245))

    def test_pair_required(self):
        self.assertFalse(tactical_map_visible(self.pixels))
        self.draw_clock()
        self.assertFalse(tactical_map_visible(self.pixels))
        self.draw_ticket()
        self.assertTrue(tactical_map_visible(self.pixels))
        resized = cv2.resize(self.pixels, (1280, 720))
        self.assertTrue(tactical_map_visible(resized))
        self.assertFalse(tactical_map_visible(self.pixels[:, :1000]))

    def test_explicit_overlay_and_held_key_classification(self):
        calls = []

        def held_overlay(capture):
            calls.append(capture)
            return 'tab_held'

        observer = HudObservation(held_overlay=held_overlay)
        self.assertEqual(observer.observe(Frame(self.pixels, 1, 0, 'game', True), None), 'capture_overlay')
        self.assertEqual(observer.observe(Frame(self.pixels, 2, 0, 'game', hud_overlay='scoreboard'), None), 'scoreboard')
        self.assertFalse(calls)
        frame = Frame(self.pixels, 3, 0, 'game')
        self.assertEqual(observer.observe(frame, 'game capture'), 'tab_held')
        self.assertEqual(observer.observe(frame, 'game capture'), 'tab_held')
        self.assertEqual(calls, ['game capture'])
        observer.reset()
        self.assertEqual(observer.observe(frame, 'game capture'), 'tab_held')
        self.assertEqual(calls, ['game capture'] * 2)

    def test_image_detection_without_keyboard(self):
        observer = HudObservation(held_overlay=lambda capture: None)
        self.assertIsNone(observer.observe(Frame(self.pixels, 1, 0, 'game'), None))
        self.draw_clock()
        self.draw_ticket()
        self.assertEqual(observer.observe(Frame(self.pixels, 2, 0, 'game'), None), 'tactical_map')

    def test_poll_checks_only_target_foreground_and_overlay_keys(self):
        capture = SimpleNamespace(target={'hwnd': 123}, cfg={'overlay_key_guard': {'keys': ['M']}})
        with patch('squad_v2.win32.foreground', return_value=321), patch('squad_v2.hud_observation._key_query') as key_query:
            self.assertIsNone(_held_overlay(capture))
            key_query.assert_not_called()
        with patch('squad_v2.win32.foreground', return_value=123):
            for held, expected in [(9, 'tab_held'), (27, 'menu_key_held'), (77, 'overlay_key_held'), (65, None)]:
                with self.subTest(held=held), patch('squad_v2.hud_observation._key_query', return_value=lambda vk: 0x8000 if vk == held else 0):
                    self.assertEqual(_held_overlay(capture), expected)

    def test_model_results_separate_invalid_excluded_and_frozen_negative(self):
        result = dict(state='uncertain', raw_state='uncertain', score=.4, model_ready=True)
        threshold = .85
        self.assertEqual(suppression_observation(result, threshold), 'negative')
        self.assertEqual(suppression_observation(result, threshold, 'tab_held'), 'occluded')
        self.assertEqual(suppression_observation(dict(result, excluded_fixed_seat=True), threshold), 'occluded')
        self.assertEqual(suppression_observation(dict(result, score=float('nan')), threshold, 'tactical_map'), 'invalid')
        for fault in [dict(state='error'), dict(model_ready=False), dict(score=-.01), dict(score=True)]:
            self.assertEqual(suppression_observation(dict(result, **fault), threshold), 'invalid')
        positive = dict(result, state='present', raw_state='present', score=.85)
        self.assertEqual(suppression_observation(positive, threshold), 'positive')
        self.assertEqual(suppression_observation(positive, threshold, 'tactical_map'), 'positive')
        self.assertEqual(suppression_observation(positive, threshold, 'scoreboard'), 'occluded')


if __name__ == '__main__':
    unittest.main()
