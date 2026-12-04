"""Exercise the Qt rule editor, saved schema and feedback policy together."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, Qt
from PySide6.QtTest import QTest

from squad_v2.config import DEFAULTS, load
from squad_v2.feedback_engine import FeedbackEngine
from squad_v2.qt_preferences import UiPreferences
from squad_v2.qt_runner import create_application, create_ui
from squad_v2.qt_selfcheck import CheckEngine, CheckTransport, pump
from test_qt_asr_editor import evaluate, until


class ChallengeEditorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_application(['Challenge editor test'])

    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temporary)
        self.enterContext(patch.dict(os.environ, SQUAD_DATA_DIR=temporary))
        self.saved_path = self.root / 'desktop' / 'settings.json'

    def open_ui(self, cfg):
        transport = CheckTransport()
        self.engine = CheckEngine(cfg, transport)
        preferences = UiPreferences(self.root / 'ui_settings.json')
        preferences.update('motion', 'off')
        self.ui, self.bridge, _, _ = create_ui(
            cfg, offline=True, preferences=preferences,
            services=dict(engine=self.engine, transport=transport))
        self.window = self.ui.rootObjects()[0]
        self.window.resize(900, 760)
        pump(self.app, .2)
        evaluate(self.ui.rootContext(), self.window, "openSettings('challenge','')")
        pump(self.app, .2)
        self.settings = self.find('settingsPage')

    def close_ui(self):
        self.window.hide()
        self.ui.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.bridge.close_blocking()

    def find(self, name):
        item = self.window.findChild(QObject, name)
        self.assertIsNotNone(item, name)
        return item

    def send(self, name, signal, value):
        item = self.find(name)
        self.assertTrue(item.property('visible'), name)
        evaluate(self.ui.rootContext(), item, f'{signal}({json.dumps(value)})')
        self.app.processEvents()

    def invoke_button(self, name):
        item = self.find(name)
        self.assertTrue(item.property('visible'), name)
        self.assertTrue(item.property('enabled'), name)
        evaluate(self.ui.rootContext(), item, 'clicked()')
        pump(self.app, .05)

    def click(self, name, *, scroll=True):
        item = self.find(name)
        self.assertTrue(item.property('visible'), name)
        if scroll:
            viewport = self.find('settingsScroll').property('contentItem')
            y = item.mapToScene(QPointF(0, item.height() / 2)).y()
            top = viewport.mapToScene(QPointF()).y()
            if not top + 12 <= y <= top + viewport.height() - 12:
                viewport.setProperty('contentY', max(0, viewport.property('contentY') + y - top - viewport.height() / 2))
                pump(self.app, .05)
        point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier,
                         QPoint(round(point.x()), round(point.y())))
        pump(self.app, .08)

    def draft(self):
        return self.settings.property('draft').toVariant()['challenge_rules']

    def rename(self, value):
        self.click('challengeRuleName')
        name = self.find('challengeRuleName')
        self.assertTrue(name.property('activeFocus'))
        name.setProperty('text', value)
        QTest.keyClick(self.window, Qt.Key_Return)
        pump(self.app, .05)

    def save_rules(self):
        self.click('saveSettings', scroll=False)
        until(self.app, lambda: not self.bridge.busy and not self.settings.property('awaitingSave'))
        self.assertFalse(self.bridge.lastError)
        self.assertFalse(self.settings.property('dirty'))
        saved = load(self.saved_path)
        self.assertEqual(self.engine.cfg['challenge_rules'], saved['challenge_rules'])
        self.assertEqual(self.bridge.config['challenge_rules'], saved['challenge_rules'])
        return saved

    def test_nested_rule_and_outputs_save_apply_and_reopen(self):
        cfg = copy.deepcopy(DEFAULTS)
        cfg.update(global_strength_limit=48, death_mode='challenge')
        self.open_ui(cfg)
        try:
            self.assertFalse(self.settings.property('advanced'))
            self.assertIsNone(self.window.findChild(QObject, 'challengeEditor'))
            self.click('challengeAdvancedLink')
            self.click('challengeAddRule')
            self.assertFalse(self.draft()[0]['enabled'])
            self.rename('应急增强')
            self.click('challengeRuleEnabled')
            self.send('challengePriority', 'edited', 25)
            self.send('challengeConditionType', 'chosen', 'all')
            self.send('challengeConditionPath', 'chosen', [0])
            self.send('challengeConditionType', 'chosen', 'count')
            self.send('challengeCountOperator', 'chosen', '>=')
            self.send('challengeCountValue', 'edited', 2)
            self.send('challengeConditionSeconds', 'edited', 12)
            self.send('challengeConditionPath', 'chosen', [])
            self.invoke_button('challengeAddCondition')
            self.send('challengeConditionType', 'chosen', 'any')
            self.send('challengeConditionPath', 'chosen', [1, 0])
            self.send('challengeConditionType', 'chosen', 'duration')
            self.send('challengeConditionEvent', 'chosen', 'incap')
            self.send('challengeConditionSeconds', 'edited', 2)
            self.send('challengeConditionPath', 'chosen', [1])
            self.invoke_button('challengeAddCondition')
            self.send('challengeConditionType', 'chosen', 'absence')
            self.send('challengeConditionEvent', 'chosen', 'death')
            self.send('challengeConditionSeconds', 'edited', 1)
            self.send('challengeConditionPath', 'chosen', [1])
            self.invoke_button('challengeAddCondition')
            self.send('challengeConditionType', 'chosen', 'not')
            self.invoke_button('challengeRemoveCondition')

            self.click('challengeResetTab')
            self.click('challengeResetEnabled')
            self.send('challengeConditionEvent', 'chosen', 'death')
            self.send('challengeEffectMode', 'chosen', 'temporary')
            self.send('challengeEffectSeconds', 'edited', 4)
            self.send('challengeEffectStack', 'chosen', 'accumulate')
            self.send('challengeMaxStacks', 'edited', 3)
            self.send('challengeActionType', 'chosen', 'increase')
            self.send('challengeActionAmount', 'edited', 12)
            self.send('challengeActionMaximum', 'edited', 55)
            self.invoke_button('challengeAddAction')
            self.send('challengeActionType', 'chosen', 'waveform')
            self.send('challengeActionWaveform', 'chosen', 'incap')
            self.invoke_button('challengeAddAction')
            self.send('challengeActionType', 'chosen', 'deny')
            self.send('challengeActionEvent', 'chosen', 'suppression')
            self.assertEqual(self.find('challengeActionEvent').property('displayText'), '压制（BETA）')

            saved = self.save_rules()
            self.assertEqual(saved['feedback_mode'], 'advanced')
            self.assertEqual(saved['death_mode'], 'challenge')
            self.assertEqual(saved['challenge_rules'][0], {
                'id': '应急增强', 'enabled': True, 'priority': 25,
                'when': {'type': 'all', 'conditions': [
                    {'type': 'count', 'event': 'bleeding', 'count': 2, 'operator': '>=', 'seconds': 12},
                    {'type': 'any', 'conditions': [
                        {'type': 'duration', 'event': 'incap', 'seconds': 2},
                        {'type': 'absence', 'event': 'death', 'seconds': 1},
                    ]},
                ]},
                'reset_when': {'type': 'start', 'event': 'death'},
                'effect': {'mode': 'temporary', 'seconds': 4, 'stack': 'accumulate', 'max_stacks': 3},
                'actions': [
                    {'type': 'increase', 'event': 'bleeding', 'amount': 12, 'minimum': 0, 'maximum': 55},
                    {'type': 'waveform', 'event': 'bleeding', 'waveform': 'incap'},
                    {'type': 'deny', 'event': 'suppression'},
                ],
            })
            policy = FeedbackEngine(saved)
            # Confirm two bleeding starts with fresh samples and observe no death.
            for i, active in enumerate([False, True, True, False, False, False, True, True, True]):
                time = i * .2
                policy.observe_b({'bleeding'} if active else set(), time, time)
            profile = policy.select(time)['profile']
            self.assertEqual((profile['strength'], profile['waveform']), (48, 'incap'))
            policy.observe_b({'bleeding'}, 1.8, 1.8, death=True, death_started=True)
            self.assertEqual(policy.challenges.status()[0]['active_stacks'], 0)
        finally:
            self.close_ui()

        self.open_ui(load(self.saved_path))
        try:
            self.assertEqual(self.draft(), saved['challenge_rules'])
            self.assertTrue(self.find('challengeRuleEnabled').property('checkedValue'))
            self.assertEqual(self.find('challengeRuleName').property('text'), '应急增强')
            self.click('challengeRuleEnabled')
            self.assertFalse(self.save_rules()['challenge_rules'][0]['enabled'])
            self.click('challengeDeleteRule')
            self.assertEqual(self.save_rules()['challenge_rules'], [])
        finally:
            self.close_ui()

    def test_rule_references_follow_rename_and_prevent_dangling_delete(self):
        self.open_ui(dict(DEFAULTS, feedback_mode='advanced'))
        try:
            self.click('challengeAddRule')
            self.click('challengeAddRule')
            self.send('challengeActionType', 'chosen', 'set_rule')
            self.send('challengeActionRule', 'chosen', '规则 1')
            self.send('challengeActionState', 'chosen', 'disable')
            self.send('challengeRuleSelection', 'chosen', 0)
            self.click('challengeDeleteRule')
            self.assertEqual(len(self.draft()), 2)
            self.rename('目标')
            self.assertEqual(self.draft()[1]['actions'][0]['rule_id'], '目标')
            self.send('challengeRuleSelection', 'chosen', 1)
            self.send('challengeActionType', 'chosen', 'trigger')
            self.send('challengeRuleSelection', 'chosen', 0)
            self.click('challengeDeleteRule')
            self.assertEqual([rule['id'] for rule in self.save_rules()['challenge_rules']], ['规则 2'])
        finally:
            self.close_ui()
