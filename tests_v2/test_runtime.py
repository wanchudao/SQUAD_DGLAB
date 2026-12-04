"""Offline logic and protocol checks. No game capture or physical device is used."""
import copy
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import numpy as np
from squad_v2.config import DEFAULTS,validate,load
from squad_v2.rules import Rules
from squad_v2.inference import prepare,decode

class RulesTest(unittest.TestCase):
    def test_incap_prompt_restarts_one_second_death_timer(self):
        rules = Rules()
        self.assertEqual(rules.observe({'incap'}, .985, 0.), 'incap')
        rules.committed('incap', 0.)
        for second in (.5, 1., 1.5):
            self.assertIsNone(rules.observe({'incap'}, .922, second))
            self.assertIsNone(rules.black_since)
        self.assertIsNone(rules.observe(set(), .995, 2.))
        self.assertIsNone(rules.observe(set(), .995, 2.75))
        self.assertIsNone(rules.observe({'incap'}, .995, 3.))
        self.assertIsNone(rules.black_since)
        self.assertIsNone(rules.observe(set(), .90, 3.5))
        self.assertIsNone(rules.observe(set(), .90, 4.499))
        self.assertEqual(rules.observe(set(), .90, 4.5), 'death')
        rules.committed('death', 4.5)
        self.assertIsNone(rules.observe(set(), .995, 5.))

    def test_single_black_frame_cannot_mean_death(self):
        r=Rules();self.assertEqual(r.observe({'incap'},.1,0),'incap');r.committed('incap',0)
        self.assertIsNone(r.observe(set(),1,1));self.assertIsNone(r.observe(set(),.6,1.5))
    def test_continuous_black_and_single_death(self):
        r=Rules();r.observe({'incap'},0,0);r.committed('incap',0)
        self.assertIsNone(r.observe(set(),1,.5));self.assertEqual(r.observe(set(),1,1.5),'death')
        r.committed('death',1.5);self.assertIsNone(r.observe(set(),1,10))
    def test_failure_does_not_consume_latch_or_cooldown(self):
        r=Rules();self.assertEqual(r.observe({'bleeding'},0,0),'bleeding');self.assertEqual(r.observe({'bleeding'},0,.1),'bleeding')
        r.committed('bleeding',.1);self.assertIsNone(r.observe({'bleeding'},0,.2))
    def test_time_based_recovery_and_expiry(self):
        r=Rules();r.observe({'incap'},0,0);r.observe(set(),0,.1);r.observe(set(),0,1.6)
        self.assertFalse(r.incap_active);self.assertIsNone(r.observe(set(),1,3));self.assertIsNone(r.observe(set(),1,4))
        r.observe({'incap'},0,5);self.assertIsNone(r.observe(set(),1,256));self.assertIsNone(r.observe(set(),1,258))
    def test_pause_resets_death_evidence(self):
        r=Rules();r.observe({'incap'},0,0);r.observe(set(),1,1);r.reset();self.assertIsNone(r.observe(set(),1,2))
    def test_black_continuity_uses_distinct_capture_frames(self):
        r = Rules()
        r.observe({'incap'}, .775, 10.6, frame_timestamp=10.)
        self.assertIsNone(r.observe(set(), .916, 11.2, frame_timestamp=10.6))
        r.interrupt(keep_black=True)
        self.assertIsNone(r.observe(set(), .916, 12.0, frame_timestamp=11.2))
        self.assertEqual(r.observe(set(), .916, 12.45, frame_timestamp=11.8), 'death')

        # An identical frame and a long capture gap cannot stand in for black frames.
        r.interrupt()
        self.assertIsNone(r.observe(set(), .916, 13., frame_timestamp=12.7))
        self.assertIsNone(r.observe(set(), .916, 13.1, frame_timestamp=12.7))
        self.assertIsNone(r.observe(set(), .916, 14.5, frame_timestamp=14.))
        self.assertIsNone(r.observe(set(), .841, 15.2, frame_timestamp=14.8))
        self.assertIsNone(r.black_since)

    def test_black_rule_accepts_supported_longer_inference_cadence(self):
        r = Rules()
        r.observe({'incap'}, .5, 10.)
        self.assertIsNone(r.observe(set(), .95, 11., frame_timestamp=11., max_frame_gap=1.45))
        self.assertEqual(r.observe(set(), .95, 12.25, frame_timestamp=12.25, max_frame_gap=1.45), 'death')
    def test_priority(self):
        r=Rules();self.assertEqual(r.observe({'incap','bleeding'},0,0),'incap')

class ConfigurationTest(unittest.TestCase):
    def test_exp2_first_launch_preserves_role_limits_and_waveforms_without_credentials(self):
        key = 'custom_' + 'a' * 32
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, LOCALAPPDATA=temp):
            os.environ.pop('SQUAD_DATA_DIR', None)
            for flag, role, limit in (('', 'desktop', 11), ('--receive-only', 'desktop_receiver', 9),
                                      ('--driver-share', 'desktop_driver', 0)):
                with self.subTest(role=role), patch('sys.argv', ['desktop', flag]):
                    old = Path(temp) / 'SQUAD_DGLAB_Infantry2K_exp2' / role
                    new = Path(temp) / 'SQUAD_DGLAB_Infantry2K_exp3' / role
                    old.mkdir(parents=True)
                    cfg = copy.deepcopy(DEFAULTS)
                    cfg.update(global_strength_limit=limit, suppression_waveform=key)
                    cfg['vehicle']['components']['engine']['low_waveform'] = key
                    cfg['events']['death']['waveform'] = key
                    cfg['vehicle_share']['pair_code'] = 'old-pair'
                    raw = json.dumps(dict(cfg, api_token='old-token'))
                    (old / 'settings.json').write_text(raw, encoding='utf-8')
                    (old / 'api_token.txt').write_text('old-token', encoding='utf-8')
                    (old / 'ui_settings.json').write_text('{"mini": true}', encoding='utf-8')
                    library = {key: dict(name='stored wave', pulse=['0A0A0A0A19191919'])}
                    (old / 'waveform_library.json').write_text(json.dumps(library), encoding='utf-8')
                    result = load()
                    self.assertEqual(result['global_strength_limit'], limit)
                    self.assertEqual(result['vehicle_share']['pair_code'], '')
                    self.assertNotIn('api_token', result)
                    self.assertEqual(result['events']['death']['waveform'], key)
                    self.assertEqual(json.loads((new / 'waveform_library.json').read_text(encoding='utf-8')), library)
                    self.assertTrue(json.loads((new / 'ui_settings.json').read_text(encoding='utf-8'))['mini'])
                    self.assertFalse((new / 'api_token.txt').exists())
                    self.assertEqual((old / 'settings.json').read_text(encoding='utf-8'), raw)
                    (old / 'settings.json').write_text('broken external profile', encoding='utf-8')
                    self.assertEqual(load(), result)

    def test_invalid_exp2_profile_does_not_replace_limit_or_commit_partial_migration(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, LOCALAPPDATA=temp), patch('sys.argv', ['desktop']):
            os.environ.pop('SQUAD_DATA_DIR', None)
            old = Path(temp) / 'SQUAD_DGLAB_Infantry2K_exp2' / 'desktop'
            old.mkdir(parents=True)
            cfg = copy.deepcopy(DEFAULTS)
            cfg.update(global_strength_limit=7, suppression_waveform='custom_' + 'a' * 32)
            data = json.dumps(cfg)
            (old / 'settings.json').write_text(data, encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'exp.2'):
                load()
            self.assertEqual((old / 'settings.json').read_text(encoding='utf-8'), data)
            new = Path(temp) / 'SQUAD_DGLAB_Infantry2K_exp3' / 'desktop'
            self.assertFalse((new / 'settings.json').exists())
            (old / 'waveform_library.json').write_text(json.dumps({
                cfg['suppression_waveform']: dict(name='recovered', pulse=['0A0A0A0A01010101'])
            }), encoding='utf-8')
            self.assertEqual(load()['global_strength_limit'], 7)

    def test_non_finite_and_oversized_values_rejected(self):
        for v in (float('nan'),float('inf'),-1,201,True):
            c=copy.deepcopy(DEFAULTS);c['events']['death']['strength']=v
            with self.assertRaises(ValueError):validate(c)
        for v in (float('nan'),float('inf'),0,31):
            c=copy.deepcopy(DEFAULTS);c['events']['bleeding']['duration']=v
            with self.assertRaises(ValueError):validate(c)
    def test_atomic_validation_does_not_mutate_caller(self):
        c=copy.deepcopy(DEFAULTS);v=validate(c);v['events']['bleeding']['strength']=12;self.assertEqual(c['events']['bleeding']['strength'],40)
    def test_legacy_backup_and_strict_migration(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);legacy=root/'config.ini';legacy.write_text('[strength]\nweak_pulse=12\n[duration]\ndeath_pulse=4.5',encoding='utf-8')
            c=load(root/'settings.json',legacy);self.assertEqual(c['events']['bleeding']['strength'],12)
            self.assertEqual(c['confidence'],.85);self.assertTrue((root/'config.v1.backup.ini').is_file())
            self.assertEqual(legacy.read_text(),(root/'config.v1.backup.ini').read_text())

class InferenceMathTest(unittest.TestCase):
    def test_letterbox_full_frame(self):
        frame=np.full((1080,1920,3),[10,20,30],dtype=np.uint8);a,t=prepare(frame)
        self.assertEqual(a.shape,(1,3,1280,1280));self.assertEqual(t,(2/3,0.,280.,1920,1080))
        np.testing.assert_allclose(a[0,:,0,0],[114/255]*3,rtol=1e-6)
        np.testing.assert_allclose(a[0,:,280,0],[30/255,20/255,10/255],rtol=1e-6)
    def test_class_aware_nms_no_objectness(self):
        a=np.zeros((1,6,33600),dtype=np.float32)
        a[0,:4,:3]=np.array([[640,640,640],[640,640,640],[100,100,100],[100,100,100]])
        a[0,4,:3]=[.9,.87,0];a[0,5,2]=.95
        d=decode(a,(1,0,0,1280,1280));self.assertEqual([b['class_id'] for b in d],[1,0])
    def test_corrupt_output_rejected(self):
        with self.assertRaises(ValueError):decode(np.zeros((1,7,33600)),(1,0,0,1280,1280))

if __name__=='__main__':unittest.main()
