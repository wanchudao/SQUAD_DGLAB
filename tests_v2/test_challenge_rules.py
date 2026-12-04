import copy
import unittest

from squad_v2.challenge_rules import ChallengeRules, validate_rules


def waveform(key):
    if key not in ('bleeding', 'imported:test', 'custom:test'):
        raise ValueError('unknown waveform')
    return key


def condition(kind='active', event='bleeding', **more):
    return dict(type=kind, event=event, **more)


def action(kind='increase', event='bleeding', **more):
    return dict(type=kind, event=event, **more)


def rule(rule_id, when, *actions, **more):
    return dict(id=rule_id, when=when, actions=list(actions), **more)


def engine(*rules):
    return ChallengeRules(validate_rules(list(rules), waveform))


class ChallengeRuleTest(unittest.TestCase):
    def test_count_only_counts_confirmed_starts_and_temporary_layers_expire(self):
        rules = engine(rule(
            'accumulate', condition('count', seconds=10, count=2),
            action(amount=12, maximum=60),
            effect=dict(mode='temporary', seconds=4, stack='accumulate', max_stacks=2),
        ))
        for timestamp in range(3):
            rules.observe(timestamp, {'bleeding': True}, ['bleeding'] if timestamp == 0 else ())
            self.assertEqual(rules.resolve('bleeding', 40, 'bleeding', active=True), (40, 'bleeding'))
        rules.observe(3, {'bleeding': True}, ['bleeding'])
        self.assertEqual(rules.resolve('bleeding', 40, 'bleeding', active=True), (52, 'bleeding'))
        rules.observe(3, {'bleeding': True}, ['bleeding'])
        self.assertEqual(rules.status()[0]['active_stacks'], 1)
        rules.observe(4, {'bleeding': True}, ['bleeding'])
        rules.observe(5, {'bleeding': True}, ['bleeding'])
        self.assertEqual(rules.status()[0]['remaining_seconds'], [3, 4])
        self.assertEqual(rules.resolve('bleeding', 40, 'bleeding', active=True), (60, 'bleeding'))
        rules.observe(8, {'bleeding': True})
        self.assertEqual(rules.resolve('bleeding', 40, 'bleeding', active=True), (52, 'bleeding'))
        rules.observe(9, {'bleeding': True})
        self.assertEqual(rules.resolve('bleeding', 40, 'bleeding', active=True), (40, 'bleeding'))
        self.assertEqual(rules.status()[0]['active_stacks'], 0)

    def test_window_counts_include_boundary_and_remove_older_starts(self):
        rules = engine(rule('window', condition('count', 'death', seconds=.2, count=2, operator='=='),
                            action('trigger', 'incap')))
        rules.observe(.1, {'death': False}, ['death'])
        rules.observe(.1 + .2, {'death': False}, ['death'])
        self.assertEqual(rules.resolve('incap', 55, 'bleeding', active=False), (55, 'bleeding'))
        rules.observe(.301, {'death': False})
        self.assertIsNone(rules.resolve('incap', 55, 'bleeding', active=False))

    def test_negated_count_accumulates_qualifying_starts(self):
        rules = engine(rule(
            'negated', dict(type='not', condition=condition('count', seconds=10, count=0, operator='==')),
            action(amount=5), effect=dict(mode='latched', stack='accumulate', max_stacks=3),
        ))
        rules.observe(0, {'bleeding': False})
        rules.observe(1, {'bleeding': True}, ['bleeding'])
        rules.observe(2, {'bleeding': True})
        self.assertEqual(rules.resolve('bleeding', 40, 'bleeding', active=True), (45, 'bleeding'))
        rules.observe(3, {'bleeding': True}, ['bleeding'])
        self.assertEqual(rules.resolve('bleeding', 40, 'bleeding', active=True), (50, 'bleeding'))

    def test_duration_absence_and_unknown_in_composite_conditions(self):
        rules = engine(rule(
            'observed_combo',
            dict(type='all', conditions=[
                condition('duration', seconds=2),
                dict(type='any', conditions=[
                    condition('absence', 'death', seconds=2),
                    dict(type='not', condition=condition('active', 'incap')),
                ]),
            ]),
            action('waveform', waveform='custom:test'),
        ))
        rules.observe(0, {'bleeding': True, 'death': False, 'incap': None}, ['bleeding'])
        rules.observe(1.5, {'bleeding': None, 'death': None, 'incap': None})
        rules.observe(2, {'bleeding': True, 'death': False, 'incap': None})
        rules.observe(3.9, {'bleeding': True, 'death': False, 'incap': None})
        self.assertEqual(rules.resolve('bleeding', 40, 'bleeding', active=True), (40, 'bleeding'))
        rules.observe(4, {'bleeding': True, 'death': False, 'incap': None})
        self.assertEqual(rules.resolve('bleeding', 40, 'bleeding', active=True), (40, 'custom:test'))
        rules.observe(4.1, {'bleeding': True, 'death': None, 'incap': None})
        self.assertIsNone(rules.status()[0]['condition'])
        self.assertEqual(rules.resolve('bleeding', 40, 'bleeding', active=True), (40, 'bleeding'))

    def test_latched_reset_precedes_activation_and_rule_state_actions_are_one_shot(self):
        rules = engine(
            rule('boost', condition('start'), action('increase', amount=12), enabled=False,
                 reset_when=condition('active', 'incap'), effect=dict(mode='latched')),
            rule('enable', condition('start', 'death'),
                 {'type': 'set_rule', 'rule_id': 'boost', 'state': 'enable'}),
            rule('reset', condition('start', 'incap'),
                 {'type': 'set_rule', 'rule_id': 'boost', 'state': 'reset'}),
            rule('disable', condition('duration', 'incap', seconds=2),
                 {'type': 'set_rule', 'rule_id': 'boost', 'state': 'disable'}),
        )
        rules.observe(0, {'bleeding': True, 'death': True}, ['bleeding', 'death'])
        boost = lambda: rules.status()[0]
        self.assertTrue(boost()['enabled'])
        self.assertEqual(boost()['active_stacks'], 0)
        rules.observe(1, {'bleeding': True}, ['bleeding'])
        rules.observe(2, {'bleeding': False})
        self.assertEqual(boost()['active_stacks'], 1)
        rules.observe(3, {'bleeding': True, 'incap': True}, ['bleeding', 'incap'])
        self.assertEqual(boost()['active_stacks'], 0)
        rules.observe(5, {'incap': True})
        self.assertFalse(boost()['enabled'])
        rules.observe(6, {'bleeding': True}, ['bleeding'])
        self.assertEqual(rules.resolve('bleeding', 40, 'bleeding', active=True), (40, 'bleeding'))
        rules.reset()
        self.assertFalse(boost()['enabled'])
        self.assertEqual(boost()['active_stacks'], 0)

    def test_conflicts_use_priority_and_death_cannot_be_synthesized(self):
        rules = engine(
            rule('baseline', condition(), action('trigger', 'incap'), action('trigger', 'death'),
                 action('decrease', 'incap', amount=30, minimum=35)),
            rule('deny', condition(), action('deny', 'incap'), action('deny', 'death')),
            rule('priority', condition('active', 'death'), action('trigger', 'incap'),
                 action('waveform', 'incap', waveform='imported:test'), priority=2),
        )
        rules.observe(0, {'bleeding': True, 'death': False})
        self.assertIsNone(rules.resolve('incap', 55, 'bleeding', active=True))
        rules.observe(1, {'bleeding': True, 'death': True}, ['death'])
        self.assertEqual(rules.resolve('incap', 55, 'bleeding', active=False), (35, 'imported:test'))
        self.assertIsNone(rules.resolve('death', 70, 'bleeding', active=False))
        self.assertIsNone(rules.resolve('death', 70, 'bleeding', active=True))

    def test_normalization_roundtrips_and_rejects_invalid_settings(self):
        config = rule('rule1', condition(), action('increase', amount=2))
        normalized = validate_rules([config], waveform)
        self.assertEqual(normalized, validate_rules(normalized, waveform))
        self.assertEqual(config['actions'][0], action('increase', amount=2))
        wrong_amount = copy.deepcopy(config)
        wrong_amount['actions'][0].update(amount=True)
        bad = (
            [config, config],
            [wrong_amount],
            [rule('missing', condition(), {'type': 'set_rule', 'rule_id': 'other', 'state': 'reset'})],
            [rule('bounds', condition(), action('increase', amount=5, minimum=50, maximum=30))],
            [rule('unknown', condition(), action('waveform', waveform='not-found'))],
            [rule('timing', condition(), action('trigger'), effect=dict(mode='temporary', seconds=0))],
        )
        for rules in bad:
            with self.subTest(rules=rules), self.assertRaises(ValueError):
                validate_rules(rules, waveform)


if __name__ == '__main__':
    unittest.main()
