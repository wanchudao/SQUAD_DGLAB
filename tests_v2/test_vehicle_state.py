import copy
import unittest
from squad_v2.vehicle_config import COMPONENTS, defaults, validate_vehicle
from squad_v2.vehicle_state import VehicleState

class VehicleTest(unittest.TestCase):
    def setUp(self):
        self.cfg=defaults(); self.cfg['feedback_enabled']=True; self.s=VehicleState(self.cfg)
    def obs(self,t,values=None,valid=True,source='game',gen=1,eligible=True):
        values=values or {'hull':1.0}
        parts={k:dict(present=True,readable=True,ratio=v,feedback_eligible=eligible) for k,v in values.items()}
        return self.s.observe(dict(hud_valid=valid,components=parts),t,source,gen)
    def baseline(self,v=1):
        for t in (0,.2,.4): self.obs(t,{'hull':v})
    def test_config(self):
        c=defaults(); before=copy.deepcopy(c); validate_vehicle(c); self.assertEqual(c,before)
        c['components']['hull']['low_threshold_pct']=96
        with self.assertRaises(ValueError):validate_vehicle(c)
        c=defaults();c['components']['hull']['entry_strength']=True
        with self.assertRaises(ValueError):validate_vehicle(c)
    def test_vehicle_interval_is_fixed_point_two(self):
        self.assertEqual(validate_vehicle(defaults())['frame_interval'], .2)
        for interval in (.1, 2):
            cfg=defaults();cfg['frame_interval']=interval
            with self.subTest(interval=interval), self.assertRaises(ValueError):validate_vehicle(cfg)
    def test_two_frame_drop_window_strength(self):
        self.baseline();self.obs(.6,{'hull':.9});self.assertIsNone(self.s.select(.6));self.obs(.8,{'hull':.9})
        self.assertIsNone(self.s.select(1.19)); self.obs(1.2,{'hull':.9})
        v=self.s.select(1.2); self.assertEqual(v['event'],'vehicle_damage');self.assertEqual(v['profile']['strength'],16)
        self.assertIsNone(self.s.select(2.1))
    def test_multi_component_window_winner(self):
        for t in (0,.2,.4):self.obs(t,{'hull':1,'ammo':1})
        for t in (.6,.8): self.obs(t,{'hull':.9,'ammo':.8})
        self.obs(1.2,{'hull':.9,'ammo':.8})
        self.assertEqual(self.s.select(1.2)['component'],'ammo')
    def test_low_entry_worsen_exit(self):
        for i in range(6):self.obs(i*.2,{'hull':.3})
        self.assertEqual(self.s.select(1.0)['event'],'vehicle_low'); self.obs(1.4,{'hull':.3})
        self.obs(1.6,{'hull':.25});self.obs(1.8,{'hull':.25});self.obs(2.2,{'hull':.25})
        self.assertEqual(self.s.select(2.2)['event'],'vehicle_low_worsen')
        for i in range(12,19):self.obs(i*.2,{'hull':.36})
        self.assertFalse(self.s.snapshot()['components']['hull']['low'])
    def test_invalid_stale_and_new_session_no_spurious_drop(self):
        self.baseline();self.obs(.6,{'hull':.9});self.obs(.8,{'hull':.9});self.obs(.9,valid=False)
        self.assertIsNone(self.s.select(1.3));self.obs(1.4,{'hull':.1});self.assertIsNone(self.s.select(1.4))
        for t in (1.6,1.8):self.obs(t,{'hull':.1})
        self.assertIsNone(self.s.select(2.9));self.obs(3,{'hull':.01})
        self.assertIsNone(self.s.snapshot()['components']['hull']['baseline'])
    def test_reject_stale_duplicate_and_wrong_source(self):
        self.baseline();snap=self.obs(.2,{'hull':.1});self.assertEqual(snap['components']['hull']['baseline'],1)
        self.obs(.6,{'hull':.1},source='other');self.assertEqual(self.s.snapshot()['timestamp'],.4)
        self.obs(.6,{'hull':.1},gen=2);self.assertIsNone(self.s.snapshot()['components']['hull']['baseline'])
    def test_unreadable_or_ineligible_clears_evidence(self):
        self.baseline();self.obs(.6,{'hull':.9});self.obs(.8,{'hull':.9});self.obs(1,{'hull':.9},eligible=False)
        self.assertIsNone(self.s.select(1.2));self.assertIsNone(self.s.snapshot()['components']['hull']['baseline'])
    def test_suppress_transient_and_disabled(self):
        self.baseline();self.obs(.6,{'hull':.9});self.obs(.8,{'hull':.9});self.s.suppress_transients();self.obs(1.2,{'hull':.9})
        self.assertIsNone(self.s.select(1.2))
        c=defaults();s=VehicleState(c)
        for t in (0,.2,.4,.6,.8,1,1.2,1.4):s.observe({'hud_valid':True,'components':{'hull':{'present':True,'readable':True,'ratio':.2,'feedback_eligible':True}}},t,'game',1)
        self.assertTrue(s.snapshot()['components']['hull']['low']);self.assertIsNone(s.select(1.4))

    def test_repair_needs_two_stable_frames(self):
        self.baseline(.6)
        self.obs(.6,{'hull':.8}); self.obs(.8,{'hull':.6}); self.obs(1.0,{'hull':.6})
        self.assertEqual(self.s.snapshot()['components']['hull']['baseline'],.6)
        self.assertIsNone(self.s.select(1.0))
        self.obs(1.2,{'hull':.8}); self.obs(1.4,{'hull':.8})
        self.assertAlmostEqual(self.s.snapshot()['components']['hull']['baseline'],.8)
    def test_window_accumulates_same_component(self):
        self.baseline()
        for t,v in ((.6,.95),(.7,.95),(.8,.90),(.9,.90),(1.1,.90)):
            self.obs(t,{'hull':v})
        event=self.s.select(1.1)
        self.assertEqual(event['event'],'vehicle_damage'); self.assertEqual(event['profile']['strength'],16)
    def test_crossing_low_suppresses_damage_and_then_entry(self):
        self.baseline(.4)
        for t in (.6,.8,1.0,1.2,1.4):
            self.obs(t,{'hull':.29}); self.assertIsNone(self.s.select(t))
        self.obs(1.6,{'hull':.29})
        self.assertEqual(self.s.select(1.6)['event'],'vehicle_low_entry')
    def test_recovered_low_discards_delayed_worsen(self):
        for i in range(6): self.obs(i*.2,{'hull':.2})
        self.obs(1.1,{'hull':.15}); self.obs(1.2,{'hull':.15})
        for t in (1.3,1.5,1.7,1.9,2.1,2.3): self.obs(t,{'hull':.4})
        self.assertFalse(self.s.snapshot()['components']['hull']['low'])
        self.assertIsNone(self.s.select(2.3))
    def test_snapshot_retains_reader_fields_when_disabled(self):
        c=defaults(); c['components']['hull']['enabled']=False; s=VehicleState(c)
        raw={'present':True,'readable':True,'ratio':.8,'feedback_eligible':False,'reason':'example'}
        v=s.observe({'hud_valid':True,'components':{'hull':raw}},0,'game',1)['components']['hull']
        self.assertTrue(v['present']);self.assertTrue(v['readable']);self.assertEqual(v['reason'],'example')
        self.assertFalse(v['baseline_ready']); self.assertEqual(v['ratio'],.8)

if __name__=='__main__': unittest.main()
