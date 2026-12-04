import unittest
from squad_v2.feedback_policy import FeedbackPolicy


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.p = FeedbackPolicy(.2)
        self.s = {'state':'present','raw_state':'present','score':.9}
        self.sp = {'strength':30,'waveform':'suppression','duration':2}
        self.bp = {'strength':20,'waveform':'bleed','duration':2}

    def prime(self, t=10):
        self.p.observe_b(set(), 0, t, 'game', 1)
        self.p.set_suppression(self.s, t, 'game', 1, self.sp)

    def chosen(self, t=10):
        return self.p.select(t, 1, 'game')

    def test_positive_and_copy(self):
        self.prime(); choice = self.chosen(); self.assertEqual(choice['event'], 'suppression')
        choice['profile']['strength'] = 99
        self.assertEqual(self.chosen()['profile']['strength'], 30)
        self.assertEqual(self.s['score'], .9)

    def test_uncertain_or_negative_immediately_ends(self):
        self.prime()
        for t, state, score in [(10.1,'uncertain',.5),(10.2,'absent',.01)]:
            self.p.set_suppression(dict(state=state,raw_state=state,score=score),t,'game',1,self.sp)
            self.assertIsNone(self.chosen(t))

    def test_raw_score_threshold_required(self):
        self.prime(); self.p.set_suppression(dict(state='present',raw_state='present',score=.84),10.1,'game',1,self.sp)
        self.assertIsNone(self.chosen(10.1))

    def test_b_is_required_and_fresh(self):
        self.p.set_suppression(self.s,10,'game',1,self.sp)
        self.assertIsNone(self.chosen()); self.p.observe_b([],0,10,'game',1)
        self.p.set_suppression(self.s,11.01,'game',1,self.sp)
        self.assertIsNone(self.chosen(11.01))

    def test_suppression_expiry_even_with_fresh_b(self):
        self.prime(); self.p.observe_b([],0,11.01,'game',1)
        self.assertEqual(self.p.blocked_reason(11.01,1,'game'), 'suppression_stale')

    def test_b_and_s_must_be_close(self):
        self.prime(); self.p.set_suppression(self.s,11.01,'game',1,self.sp)
        self.assertEqual(self.p.blocked_reason(11.01,1,'game'), 'b_evidence_stale_or_missing')

    def test_short_interval_b_ttl_is_one_second(self):
        self.p = FeedbackPolicy(.1)
        self.prime()
        for now in (10.2,10.5,10.9,11.0):
            self.p.set_suppression(self.s,now,'game',1,self.sp)
            self.assertEqual(self.chosen(now)['event'], 'suppression')
        self.p.set_suppression(self.s,11.01,'game',1,self.sp)
        self.assertEqual(self.p.blocked_reason(11.01,1,'game'), 'b_evidence_stale_or_missing')

    def test_wrong_source_generation_and_new_generation(self):
        self.prime(); self.assertIsNone(self.p.select(10,2,'game'))
        self.assertFalse(self.p.observe_b([],0,10.1,'other',1))
        self.p.observe_b([],0,11,'other',2)
        self.assertIsNone(self.p.select(11,2,'other'))
        self.assertFalse(self.p.set_suppression(self.s,12,'game',1,self.sp))

    def test_out_of_order_b_and_s_rejected(self):
        self.prime(); self.p.observe_b(['incap'],0,10.2,'game',1)
        self.assertFalse(self.p.observe_b([],0,10.1,'game',1))
        self.assertFalse(self.p.set_suppression(self.s,9.9,'game',1,self.sp))
        self.assertEqual(self.p.blocked_reason(10.2,1,'game'), 'incap_ui')

    def test_incap_requires_continuous_valid_recovery(self):
        self.prime(); self.p.observe_b(['incap'],0,10.1,'game',1)
        for i in range(1,9):
            t=10.1+i*.2
            self.p.observe_b([],0,t,'game',1)
            self.p.set_suppression(self.s,t,'game',1,self.sp)
        self.assertIsNone(self.chosen(11.7))
        self.p.observe_b([],0,11.9,'game',1); self.p.set_suppression(self.s,11.9,'game',1,self.sp)
        self.assertEqual(self.chosen(11.9)['event'],'suppression')

    def test_invalid_interrupts_recovery_and_watermark(self):
        self.prime(); self.p.observe_b(['incap'],0,10.1,'game',1)
        self.p.observe_b([],0,10.2,'game',1)
        self.assertFalse(self.p.observe_b([],None,10.3,'game',1))
        self.assertFalse(self.p.observe_b([],0,10.25,'game',1))
        self.p.observe_b([],0,10.4,'game',1)
        self.assertTrue(self.p.incap_block); self.assertEqual(self.p.recovery_since,10.4)

    def test_black_or_gap_interrupts_recovery(self):
        self.prime(); self.p.observe_b(['incap'],0,10.1,'game',1)
        self.p.observe_b([],0,10.2,'game',1); self.p.observe_b([],.9,10.3,'game',1)
        self.assertIsNone(self.p.recovery_since)
        self.p.observe_b([],0,10.4,'game',1); self.p.observe_b([],0,11,'game',1)
        self.assertEqual(self.p.recovery_since,11)

    def test_bleeding_does_not_block(self):
        self.p.observe_b(['bleeding'],0,10,'game',1); self.p.set_suppression(self.s,10,'game',1,self.sp)
        self.assertEqual(self.chosen()['event'],'suppression')

    def test_priorities_and_timed_expiry(self):
        self.prime(); self.p.offer_timed('bleeding',self.bp,10)
        self.p.offer_timed('incap',dict(self.bp,duration=.2),10)
        self.p.offer_timed('death',dict(self.bp,duration=.1),10)
        self.assertEqual(self.chosen()['event'],'death')
        self.assertEqual(self.chosen(10.15)['event'],'incap')
        self.assertEqual(self.chosen(10.21)['event'],'bleeding_suppression')
        self.p.observe_b([],0,12.1,'game',1); self.p.set_suppression(self.s,12.1,'game',1,self.sp)
        self.assertEqual(self.chosen(12.1)['event'],'suppression')

    def test_blend_max_sum_tie_and_cap(self):
        self.prime(); self.p.offer_timed('bleeding',self.bp,10)
        c=self.chosen(); self.assertEqual((c['profile']['strength'],c['profile']['waveform']),(30,'suppression'))
        self.p.blend='sum'; c=self.chosen(); self.assertEqual((c['profile']['strength'],c['profile']['waveform']),(50,'suppression'))
        self.p.offer_timed('bleeding',dict(self.bp,strength=30),10)
        self.assertEqual(self.chosen()['profile']['waveform'],'suppression')
        self.p.offer_timed('bleeding',dict(self.bp,strength=190),10)
        self.assertEqual(self.chosen()['profile']['strength'],200)

    def test_max_stronger_bleeding_uses_suppression_and_restores(self):
        for state in ('absent', 'uncertain', 'invalid'):
            with self.subTest(state=state):
                self.p = FeedbackPolicy(.2, 'max')
                self.sp.update(strength=30, waveform='official_tease2')
                self.bp.update(strength=190, waveform='bleeding', duration=2)
                self.prime(); self.p.offer_timed('bleeding', self.bp, 10)
                c = self.chosen()
                self.assertEqual((c['profile']['strength'], c['profile']['waveform']), (190, 'official_tease2'))
                if state == 'invalid':
                    self.p.invalidate_suppression()
                else:
                    self.p.set_suppression(dict(state=state, raw_state=state, score=.1), 10.1, 'game', 1, self.sp)
                c = self.chosen(10.1)
                self.assertEqual((c['event'], c['profile']['strength'], c['profile']['waveform']), ('bleeding', 190, 'bleeding'))
                self.assertIsNone(self.chosen(12.1))

    def test_max_waveform_is_suppression_for_all_strengths(self):
        self.p = FeedbackPolicy(.2, 'max'); self.prime()
        for strength, expected in ((20, 'suppression'), (30, 'suppression'), (40, 'suppression')):
            self.p.offer_timed('bleeding', dict(self.bp, strength=strength), 10)
            c = self.chosen()
            self.assertEqual((c['profile']['strength'], c['profile']['waveform']), (max(strength, 30), expected))

    def test_no_bleeding_ends_and_expired_does_not_revive(self):
        self.p = FeedbackPolicy(.2, 'sum'); self.prime()
        self.p.set_suppression(dict(state='uncertain', raw_state='uncertain', score=.3), 10.1, 'game', 1, self.sp)
        self.assertIsNone(self.chosen(10.1))
        self.p.offer_timed('bleeding', dict(self.bp, duration=.2), 10.1)
        self.assertEqual(self.chosen(10.2)['event'], 'bleeding')
        self.assertIsNone(self.chosen(10.31))
        self.p.set_suppression(self.s, 10.4, 'game', 1, self.sp)
        self.assertEqual(self.chosen(10.4)['event'], 'suppression')
        self.p.invalidate_suppression(); self.assertIsNone(self.chosen(10.4))

    def test_reset_and_selections_do_not_mutate_profiles(self):
        self.prime(); self.p.offer_timed('bleeding',self.bp,10); self.chosen()
        self.assertEqual(self.bp['strength'],20); self.assertEqual(self.sp['strength'],30)
        self.p.reset(); self.assertIsNone(self.chosen())

    def test_interrupt_and_discard(self):
        self.prime(); self.p.observe_b(['incap'],0,10.1,'game',1)
        self.p.offer_timed('bleeding',self.bp,10.1)
        self.p.discard('bleeding'); self.assertNotIn('bleeding',self.p.timed)
        self.p.interrupt()
        self.assertTrue(self.p.incap_block)
        self.assertIsNone(self.p.recovery_since)
        self.assertFalse(self.p.observe_b([],0,10.05,'game',1))
        self.assertFalse(self.p.set_suppression(self.s,10,'game',1,self.sp))
        self.assertIsNone(self.chosen(10.1))

    def test_suppression_invalidation_keeps_b_and_bleeding(self):
        self.prime(); self.p.offer_timed('bleeding',self.bp,10)
        self.p.invalidate_suppression()
        self.assertEqual(self.chosen()['event'], 'bleeding')
        self.assertEqual(self.p.b['timestamp'], 10)
        self.assertEqual(self.s['score'], .9)
        self.assertFalse(self.p.set_suppression(self.s,10,'game',1,self.sp))

    def test_incap_latch_blocks_bleeding_after_incap_expires(self):
        self.prime(); self.p.observe_b(['incap'],0,10.1,'game',1)
        self.p.offer_timed('bleeding',self.bp,10.1)
        self.p.offer_timed('incap',dict(self.bp,duration=.2),10.1)
        self.assertEqual(self.chosen(10.1)['event'], 'incap')
        self.assertIsNone(self.chosen(10.31))
        self.p.offer_timed('death',dict(self.bp,duration=.2),10.31)
        self.assertEqual(self.chosen(10.31)['event'], 'death')


if __name__ == '__main__': unittest.main()
