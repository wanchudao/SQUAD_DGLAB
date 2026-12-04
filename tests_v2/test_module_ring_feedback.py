"""Explicit synthetic lifecycle checks for hull and every small-ring module.

These test real VehicleState/Engine/protocol logic. They do not test pixel
recognition or real transport/hardware. All test infrastructure is in memory.
"""
import asyncio
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT/'tools'))
sys.path.insert(0, str(PROJECT))

from module_feedback_replay import (EngineReplay, MemorySocket, feedback_config,
                                    observation, wire_snapshot, wire_receive, run_replay)
from squad_v2.vehicle_config import COMPONENTS, defaults
from squad_v2.vehicle_state import VehicleState
from squad_v2.vehicle_share import SharedVehicleService, _clean


class ModuleStateTests(unittest.TestCase):
    def tracker(self):
        cfg=defaults(); cfg['feedback_enabled']=True
        return VehicleState(cfg)

    def feed(self, tracker, component, ratio, stamp, **kwargs):
        return tracker.observe(observation({component:ratio}, kwargs.get('overrides'),
                              kwargs.get('hud_valid',True)),stamp,
                              kwargs.get('source','synthetic'),kwargs.get('generation',0))

    def baseline(self, tracker, component, ratio=.9):
        for stamp in (100.,100.2,100.4):self.feed(tracker,component,ratio,stamp)

    def test_first_baseline_and_unconfirmed_drop_never_replay_history(self):
        for component in COMPONENTS:
            with self.subTest(component=component):
                tracker=self.tracker()
                self.feed(tracker,component,.6,100.)
                self.assertIsNone(tracker.parts[component]['baseline'])
                self.assertIsNone(tracker.select(100.))
                for stamp in (100.2,100.4):self.feed(tracker,component,.6,stamp)
                self.assertAlmostEqual(tracker.parts[component]['baseline'],.6)
                self.assertIsNone(tracker.select(100.4))
                self.feed(tracker,component,.5,100.6)
                self.assertIsNone(tracker.select(100.6))
                self.feed(tracker,component,.6,100.8)
                self.assertIsNone(tracker.select(101.2))

    def test_confirmed_drop_requires_two_frames_and_merge_window(self):
        for component in COMPONENTS:
            with self.subTest(component=component):
                tracker=self.tracker();self.baseline(tracker,component)
                self.feed(tracker,component,.8,100.6)
                self.assertIsNone(tracker.select(100.6))
                self.feed(tracker,component,.8,100.8)
                self.assertIsNone(tracker.select(101.19))
                self.feed(tracker,component,.8,101.2)
                event=tracker.select(101.2)
                self.assertEqual((event['event'],event['component'],event['profile']['strength']),
                                 ('vehicle_damage',component,16))
                self.assertIsNone(tracker.select(102.01))

    def test_initial_zero_can_enter_continuous_low_without_historical_entry(self):
        for component in COMPONENTS:
            with self.subTest(component=component):
                tracker=self.tracker()
                for offset in range(6):
                    stamp=100.+offset*.2;self.feed(tracker,component,0.,stamp)
                    if offset<5:self.assertIsNone(tracker.select(stamp))
                event=tracker.select(101.)
                self.assertEqual((event['event'],event['profile']['strength']),('vehicle_low',10))
                self.assertTrue(tracker.parts[component]['low'])
                self.assertIsNone(tracker.transient)
                self.assertIsNone(tracker.window)

    def test_enter_low_worsen_repair_and_continuous_resumption(self):
        for component in COMPONENTS:
            with self.subTest(component=component):
                tracker=self.tracker();self.baseline(tracker,component,.4)
                for offset in range(6):self.feed(tracker,component,.29,100.6+offset*.2)
                self.assertEqual(tracker.select(101.6)['event'],'vehicle_low_entry')
                self.feed(tracker,component,.29,102.01)
                self.assertEqual(tracker.select(102.01)['event'],'vehicle_low')
                for stamp in (102.2,102.4,102.8):self.feed(tracker,component,.2,stamp)
                self.assertEqual(tracker.select(102.8)['event'],'vehicle_low_worsen')
                self.feed(tracker,component,.2,103.61)
                self.assertEqual(tracker.select(103.61)['event'],'vehicle_low')
                self.feed(tracker,component,.4,103.8)
                self.assertTrue(tracker.parts[component]['low'])
                self.assertAlmostEqual(tracker.parts[component]['baseline'],.2)
                self.feed(tracker,component,.4,104.)
                self.assertAlmostEqual(tracker.parts[component]['baseline'],.4)
                for stamp in (104.2,104.4,104.6,104.8):self.feed(tracker,component,.4,stamp)
                self.assertFalse(tracker.parts[component]['low'])
                self.assertIsNone(tracker.select(104.8))

    def test_invalid_module_clears_pending_damage_and_requires_new_baseline(self):
        invalids = dict(unreadable=dict(readable=False,ratio=None,feedback_eligible=False),
                        absent=dict(present=False,readable=False,ratio=None,feedback_eligible=False),
                        null_ratio=dict(ratio=None), ineligible=dict(feedback_eligible=False))
        for component in COMPONENTS:
            for kind,fields in invalids.items():
                with self.subTest(component=component,invalid=kind):
                    tracker=self.tracker();self.baseline(tracker,component)
                    for stamp in (100.6,100.8):self.feed(tracker,component,.8,stamp)
                    self.assertIsNotNone(tracker.window)
                    self.feed(tracker,component,.8,101.,overrides={component:fields})
                    self.assertFalse(tracker.snapshot()['components'][component]['baseline_ready'])
                    self.assertIsNone(tracker.select(101.2))
                    for stamp in (101.2,101.4,101.6):self.feed(tracker,component,.6,stamp)
                    self.assertIsNone(tracker.select(101.6))

    def test_hud_invalid_source_generation_reset_stale_and_duplicate(self):
        for component in COMPONENTS:
            for reset in ('hud_invalid','source_generation','manual_reset','frame_gap'):
                with self.subTest(component=component,reset=reset):
                    tracker=self.tracker();self.baseline(tracker,component)
                    for stamp in (100.6,100.8):self.feed(tracker,component,.8,stamp)
                    previous=tracker.session_id
                    if reset=='hud_invalid':self.feed(tracker,component,.8,100.9,hud_valid=False)
                    elif reset=='source_generation':
                        self.feed(tracker,component,.6,100.9,source='new-source',generation=1)
                    elif reset=='manual_reset':tracker.reset('manual')
                    else:self.feed(tracker,component,.6,102.)
                    self.assertGreater(tracker.session_id,previous)
                    self.assertIsNone(tracker.window)
                    self.assertIsNone(tracker.select(102.1))
            tracker=self.tracker();self.baseline(tracker,component)
            self.feed(tracker,component,.1,100.4)
            self.feed(tracker,component,.1,100.5,source='wrong-source')
            self.assertAlmostEqual(tracker.parts[component]['baseline'],.9)
            self.assertEqual(tracker.watermark,100.4)
            self.assertIsNone(tracker.select(101.41))


class ModuleEngineTests(unittest.TestCase):
    def test_all_components_local_and_receiver_feedback_lifecycles(self):
        data=run_replay()
        expected=dict(first_reading_no_history=None,baseline_no_damage=None,
                      single_drop_unconfirmed=None,confirmed_drop_pending=None,
                      confirmed_drop_feedback='vehicle_damage',damage_expired=None,
                      low_entry='vehicle_low_entry',continuous_low='vehicle_low',
                      low_worsening='vehicle_low_worsen',repair_recovered=None,
                      unreadable_invalidates=None,initial_zero_only_continuous_low='vehicle_low')
        self.assertEqual(len(data['records']),len(COMPONENTS)*2*len(expected))
        for record in data['records']:
            with self.subTest(mode=record['mode'],component=record['test_component'],phase=record['phase']):
                self.assertEqual(record['event'],expected[record['phase']])
                if record['event']:
                    self.assertEqual(record['component'],record['test_component'])
                if record['phase']=='confirmed_drop_feedback':self.assertEqual(record['strength'],16)
                if record['phase']=='initial_zero_only_continuous_low':self.assertEqual(record['begin_count'],1)

    def test_invalid_or_absent_module_cancels_active_output_and_cannot_replay(self):
        invalids=dict(unreadable=dict(readable=False,ratio=None,feedback_eligible=False),
                      absent=dict(present=False,readable=False,ratio=None,feedback_eligible=False),
                      null_ratio=dict(ratio=None),ineligible=dict(feedback_eligible=False))
        for receiver in (False,True):
            for component in COMPONENTS:
                for kind,fields in invalids.items():
                    with self.subTest(receiver=receiver,component=component,invalid=kind):
                        with EngineReplay(receiver=receiver) as replay:
                            for i in range(6):replay.feed(100.+i*.2,{component:.2})
                            task=replay.engine._feedback_task
                            self.assertIsNotNone(task)
                            view=replay.feed(101.2,{component:.2},{component:fields})
                            self.assertIsNone(view['event'])
                            self.assertIn(('cancel',task,replay.engine.generation),replay.app.calls)
                            self.assertFalse(view['components'][component]['baseline_ready'])
                            count=len(replay.begins())
                            for stamp in (101.4,101.6,101.8):replay.feed(stamp,{component:.6})
                            self.assertEqual(len(replay.begins()),count)

    def test_component_arbitration_is_max_not_sum_with_stable_ties(self):
        for receiver in (False,True):
            with self.subTest(receiver=receiver),EngineReplay(receiver=receiver) as replay:
                cfg=replay.engine.cfg['vehicle']['components']
                # Equal percentage drops, different per-module maxima: mobility wins.
                for index,component in enumerate(COMPONENTS):
                    cfg[component]['damage_max_strength']=20+index*10
                    replay.engine.vehicle_tracker.cfg['components'][component]['damage_max_strength']=20+index*10
                for stamp in (100.,100.2,100.4):replay.feed(stamp,{k:.9 for k in COMPONENTS})
                for stamp in (100.6,100.8,101.2):replay.feed(stamp,{k:.8 for k in COMPONENTS})
                self.assertEqual(replay.view()['component'],'mobility')
                self.assertEqual(replay.view()['strength'],24)
                self.assertEqual(len(replay.begins()),1)
            with EngineReplay(receiver=receiver) as replay:
                for stamp in (100.,100.2,100.4):replay.feed(stamp,{k:.9 for k in COMPONENTS})
                for stamp in (100.6,100.8,101.2):replay.feed(stamp,{k:.8 for k in COMPONENTS})
                self.assertEqual((replay.view()['component'],replay.view()['strength']),('hull',16))

    def test_person_priority_discards_pending_module_transient(self):
        for component in COMPONENTS:
            for person in ('death','incap','bleeding'):
                with self.subTest(component=component,person=person):
                    cfg=feedback_config();cfg['events'][person].update(strength=100,duration=.1)
                    with EngineReplay(cfg=cfg) as replay:
                        replay.baseline(component)
                        for stamp in (100.6,100.8):replay.feed(stamp,{component:.8})
                        self.assertIsNotNone(replay.engine.vehicle_tracker.window)
                        replay.clock=100.81
                        self.assertTrue(replay.engine._submit_event(person,100.81))
                        self.assertEqual(replay.view()['event'],person)
                        self.assertIsNone(replay.engine.vehicle_tracker.window)
                        for stamp in (101.,101.2,101.4):replay.feed(stamp,{component:.8})
                        self.assertFalse(any(call[3]['_event']=='vehicle_damage' for call in replay.begins()))

    def test_new_vehicle_drops_pending_and_active_state_without_clearing_challenge(self):
        for receiver in (False,True):
            for component in COMPONENTS:
                for stage in ('pending','active'):
                    with self.subTest(receiver=receiver,component=component,stage=stage),EngineReplay(receiver=receiver) as replay:
                        if stage=='pending':
                            replay.baseline(component)
                            for stamp in (100.6,100.8):replay.feed(stamp,{component:.8})
                            self.assertIsNotNone(replay.engine.vehicle_tracker.window)
                        else:
                            for i in range(6):replay.feed(100.+i*.2,{component:.2})
                            self.assertIsNotNone(replay.engine._feedback_task)
                        replay.engine.challenge_latched=True
                        generation=replay.engine.generation;task=replay.engine._feedback_task
                        count=len(replay.begins())
                        replay.engine.new_vehicle()
                        self.assertTrue(replay.engine.challenge_latched)
                        self.assertEqual(replay.engine.generation,generation+1)
                        self.assertFalse(replay.engine.state['vehicle']['baseline_ready'])
                        self.assertIsNone(replay.engine.vehicle_tracker.window)
                        self.assertIsNone(replay.engine._feedback_task)
                        if task:
                            # The relay's cancel matches task ID; new_vehicle increments
                            # the engine generation before cancelling the old task.
                            self.assertTrue(any(call[:2]==('cancel',task) for call in replay.app.calls))
                        replay.engine.challenge_latched=False
                        for stamp in (101.2,101.4,101.6):replay.feed(stamp,{component:.6})
                        self.assertEqual(len(replay.begins()),count)

    def test_stop_restart_discards_pending_module_damage(self):
        for receiver in (False,True):
            for component in COMPONENTS:
                with self.subTest(receiver=receiver,component=component),EngineReplay(receiver=receiver) as replay:
                    replay.baseline(component)
                    for stamp in (100.6,100.8):replay.feed(stamp,{component:.8})
                    self.assertIsNotNone(replay.engine.vehicle_tracker.window)
                    replay.engine.stop()
                    self.assertFalse(replay.engine.output_armed)
                    self.assertIsNone(replay.engine.vehicle_tracker.window)
                    replay.engine.start();replay.engine.state['running']=True
                    for stamp in (101.,101.2,101.4):replay.feed(stamp,{component:.6})
                    self.assertTrue(replay.engine.state['vehicle']['components'][component]['baseline_ready'])
                    self.assertFalse(replay.begins())

    def test_receiver_uses_own_per_module_parameters_for_all_four_events(self):
        for index,component in enumerate(COMPONENTS):
            with self.subTest(component=component):
                cfg=feedback_config(True)
                cfg['vehicle']['components'][component].update(damage_max_strength=50+index*5,
                    damage_waveform='death',entry_strength=61+index,entry_waveform='death',
                    low_strength=11+index,low_waveform='incap',worsen_strength=71+index,
                    worsen_waveform='death')
                with EngineReplay(cfg,receiver=True) as replay:
                    replay.baseline(component)
                    for stamp in (100.6,100.8,101.2):replay.feed(stamp,{component:.8})
                    self.assertEqual((replay.view()['strength'],replay.view()['waveform']),
                                     (20+index*2,'death'))
                    for stamp in (101.8,102.01):replay.feed(stamp,{component:.8})
                    for i in range(6):replay.feed(102.2+i*.2,{component:.29})
                    self.assertEqual((replay.view()['event'],replay.view()['strength'],replay.view()['waveform']),
                                     ('vehicle_low_entry',61+index,'death'))
                    replay.feed(103.61,{component:.29})
                    self.assertEqual((replay.view()['event'],replay.view()['strength'],replay.view()['waveform']),
                                     ('vehicle_low',11+index,'incap'))
                    for stamp in (103.8,104.,104.4):replay.feed(stamp,{component:.2})
                    self.assertEqual((replay.view()['event'],replay.view()['strength'],replay.view()['waveform']),
                                     ('vehicle_low_worsen',71+index,'death'))
                    self.assertIsNone(replay.engine.detector)
                    self.assertIsNone(replay.engine.vehicle_reader)
                    self.assertIsNone(replay.engine.capture)
                    replay.sync(104.4,renew=True)
                    self.assertTrue(any(call[0]=='renew' for call in replay.app.calls))

    def test_receiver_scope_expiry_and_sequence_cannot_reuse_history(self):
        for component in COMPONENTS:
            for interruption in ('source_generation','reconnect','expired','disconnect'):
                with self.subTest(component=component,interruption=interruption),EngineReplay(receiver=True) as replay:
                    replay.baseline(component)
                    for stamp in (100.6,100.8):replay.feed(stamp,{component:.8})
                    old_watermark=replay.engine.vehicle_tracker.watermark
                    replay.feed(100.81,{component:.1},seq=0)
                    self.assertEqual(replay.engine.vehicle_tracker.watermark,old_watermark)
                    changes={}
                    if interruption=='source_generation':changes=dict(source='new-driver',generation=1)
                    elif interruption=='reconnect':changes=dict(session_id='synthetic-session-b',connection_epoch=2)
                    elif interruption=='expired':
                        replay.clock=101.81;replay.engine._poll_remote_vehicle(replay.clock,replay.engine.generation)
                    else:
                        replay.engine.share.connected=False
                        replay.engine._poll_remote_vehicle(100.82,replay.engine.generation)
                        replay.engine.share.connected=True
                    if interruption in ('expired','disconnect'):
                        self.assertIsNone(replay.engine.vehicle_tracker.window)
                    start=102. if interruption=='expired' else 101.
                    for offset in (0.,.2,.4):replay.feed(start+offset,{component:.6},**changes)
                    self.assertTrue(replay.engine.state['vehicle']['components'][component]['baseline_ready'])
                    self.assertFalse(replay.begins())

    def test_receiver_lost_hud_cancels_output_without_waiting_for_expiry(self):
        with EngineReplay(receiver=True) as replay:
            for step in range(6):
                replay.feed(100. + step * .2, {'mobility': .2})
            task = replay.engine._feedback_task
            self.assertIsNotNone(task)
            self.assertGreater(replay.engine._remote_valid_until, 101.05)
            view = replay.feed(101.05, valid=False)
            self.assertIn(('cancel', task, replay.engine.generation), replay.app.calls)
            self.assertIsNone(replay.engine._remote_valid_until)
            self.assertIsNone(view['components']['mobility']['ratio'])
            self.assertIsNone(view['event'])
            self.assertTrue(replay.engine.share.status()['connected'])
            self.assertTrue(replay.engine.output_armed)

            for step in range(6):
                view = replay.feed(101.2 + step * .2, {'mobility': .2}, generation=1)
            self.assertEqual(view['event'], 'vehicle_low')
            self.assertEqual([call[3]['_event'] for call in replay.begins()], ['vehicle_low', 'vehicle_low'])

    def test_receiver_hud_loss_during_cancel_ack_blocks_replacement(self):
        with EngineReplay(receiver=True) as replay:
            for step in range(6):
                replay.feed(100. + step * .2, {'mobility': .2})
            engine = replay.engine
            task = engine._feedback_task
            self.assertIsNotNone(task)
            engine._feedback_signature = ('vehicle_low', 'old-waveform', 'A')
            status = {'connected': True, 'connection_epoch': 1, 'invalidating': False}
            real_cancel = replay.app.continuous_cancel

            def cancel_after_hud_loss(task_id, generation):
                status['invalidating'] = True
                return real_cancel(task_id, generation)

            with patch.object(engine.share, 'status', return_value=status), \
                 patch.object(replay.app, 'continuous_cancel', side_effect=cancel_after_hud_loss):
                view = replay.sync(101.05)
            self.assertIsNone(view['event'])
            self.assertEqual(len(replay.begins()), 1)
            self.assertIn(('cancel', task, engine.generation), replay.app.calls)
            self.assertNotIn(('stop',), replay.app.calls)

    def test_receiver_hud_loss_during_begin_ack_clears_inflight_task_and_reading(self):
        with EngineReplay(receiver=True) as replay:
            engine = replay.engine
            for step in range(5):
                replay.feed(100. + step * .2, {'mobility': .2})
            self.assertIsNone(engine._feedback_task)
            status = {'connected': True, 'connection_epoch': 1, 'invalidating': False}
            begin = replay.app.continuous_begin

            def begin_then_lose_hud(*args):
                status['invalidating'] = True
                return begin(*args)

            with patch.object(engine.share, 'status', return_value=status), \
                 patch.object(replay.app, 'continuous_begin', side_effect=begin_then_lose_hud):
                view = replay.feed(101., {'mobility': .2})
            self.assertEqual(len(replay.begins()), 1)
            self.assertIsNone(replay.app.active)
            self.assertIsNone(view['event'])
            self.assertIsNone(view['components']['mobility']['ratio'])
            self.assertTrue(engine.output_armed)


class ModuleProtocolTests(unittest.TestCase):
    def test_zero_unreadable_and_absent_null_roundtrip_without_feedback_parameters(self):
        for component in COMPONENTS:
            for kind,fields in (('zero',{}),('unreadable',dict(readable=False,feedback_eligible=False,ratio=None)),
                                ('absent',dict(present=False,readable=False,feedback_eligible=False,ratio=None))):
                with self.subTest(component=component,state=kind):
                    result=observation({component:0.},{component:fields})
                    result['feedback_enabled']=True;result['events']={'death':{'strength':199}}
                    result['components'][component]['strength']=199
                    result['components'][component]['waveform']='death'
                    clean=_clean(result)
                    self.assertIsNotNone(clean)
                    message,_=wire_snapshot(result)
                    self.assertTrue(message['valid'])
                    self.assertEqual(message['result'],clean)
                    packet,_=wire_receive([message])
                    self.assertIsNotNone(packet)
                    self.assertEqual(packet['result'],clean)
                    part=packet['result']['components'][component]
                    self.assertEqual(part['ratio'],0. if kind=='zero' else None)
                    self.assertEqual(part['feedback_eligible'],kind=='zero')
                    self.assertNotIn('strength',json.dumps(message))
                    self.assertNotIn('waveform',json.dumps(message))
                    self.assertNotIn('events',message['result'])

    def test_receiver_protocol_duplicate_older_invalid_and_stale_messages(self):
        for component in COMPONENTS:
            with self.subTest(component=component):
                message,_=wire_snapshot(observation({component:.9}))
                newer=dict(message,seq=2)
                duplicate=dict(message,seq=2,result=observation({component:.1}))
                older=dict(message,seq=1,result=observation({component:.2}))
                packet,service=wire_receive([newer,duplicate,older])
                self.assertEqual(packet['result']['components'][component]['ratio'],.9)
                self.assertEqual(service.status()['seq'],2)
                self.assertIsNone(service.poll(100.))
                for terminal in (dict(message,seq=3,valid=False),
                                 dict(message,seq=3,source_age=1.01)):
                    packet,service=wire_receive([newer,terminal])
                    self.assertEqual(packet, {'valid': False})
                    self.assertIsNone(service.poll(100.))
                    self.assertEqual(service.status()['seq'],3)
                    recovery = dict(message, seq=4)
                    packet, service = wire_receive([newer, terminal, recovery])
                    self.assertEqual(packet, {'valid': False})
                    self.assertEqual(service.poll(100.)['result'], recovery['result'])
                # A generation change still interrupts output when the HUD was
                # invalid and then recovered between the receiver's wire requests.
                recovery = dict(message, seq=4, generation=message['generation'] + 1)
                packet, service = wire_receive([newer, recovery])
                self.assertEqual(packet, {'valid': False})
                self.assertEqual(service.poll(100.)['generation'], recovery['generation'])

    def test_malformed_null_readable_or_nonfinite_is_rejected(self):
        for component in COMPONENTS:
            for ratio in (None,True,float('nan'),float('inf'),-.01,1.01):
                with self.subTest(component=component,ratio=ratio):
                    result=observation({component:ratio})
                    self.assertIsNone(_clean(result))
                    message,service=wire_snapshot(result)
                    self.assertFalse(message['valid'])
                    self.assertIsNone(service._latest)

    def test_protocol_rejects_incompatible_handshake_without_network(self):
        cfg=feedback_config();cfg['vehicle_role']='driver'
        for version in (None,1,True):
            with self.subTest(version=version):
                service=SharedVehicleService(cfg);ws=MemorySocket(service,version)
                asyncio.run(service._handler(ws))
                self.assertEqual(ws.closed,4406)
                self.assertEqual(service.status()['error'],'protocol_mismatch')
                self.assertFalse(ws.sent)

    def test_publisher_rejects_old_duplicate_wrong_source_and_new_vehicle_drops_state(self):
        cfg=feedback_config();cfg['vehicle_role']='driver'
        service=SharedVehicleService(cfg)
        with patch('squad_v2.vehicle_share.time.monotonic',lambda:100.5):
            service.publish(observation({k:.9 for k in COMPONENTS}),100.,'source-a',2)
            for stamp,source,generation in ((100.,'source-a',2),(99.9,'source-a',2),
                                            (100.1,'source-a',1),(100.1,'source-b',2)):
                service.publish(observation({k:.1 for k in COMPONENTS}),stamp,source,generation)
            self.assertEqual(service.status()['seq'],1)
            self.assertTrue(all(part['ratio']==.9 for part in service._latest['result']['components'].values()))
            service.publish(observation({k:.6 for k in COMPONENTS}),100.2,'source-b',3)
            self.assertEqual(service.status()['generation'],1)
            self.assertEqual(service.status()['seq'],2)
            service.reset_vehicle()
            self.assertIsNone(service._latest)
            self.assertEqual(service.status()['generation'],2)


if __name__=='__main__':unittest.main(verbosity=2)
