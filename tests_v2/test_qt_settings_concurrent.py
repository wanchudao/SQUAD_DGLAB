"""Concurrent settings saves: only the user's leaf edits may be submitted."""
import copy
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, Qt
from PySide6.QtQml import QQmlExpression
from PySide6.QtTest import QTest

from squad_v2.config import DEFAULTS, load
from squad_v2.qt_preferences import UiPreferences
from squad_v2.qt_runner import create_application, create_ui
from squad_v2.qt_selfcheck import CheckEngine, CheckTransport, pump


def evaluate(context, obj, code):
    expression = QQmlExpression(context, obj, code)
    result = expression.evaluate()[0]
    if expression.hasError():
        raise AssertionError(expression.error().toString())
    return result


def until(app, predicate, timeout=6.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError('Qt condition timed out')


class ConcurrentSettingsSaveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_application(['Concurrent settings save test'])

    def test_repeated_invalid_ports_release_the_draft_and_allow_correction(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            root = Path(temporary)
            cfg = copy.deepcopy(DEFAULTS)
            transport = CheckTransport()
            engine = CheckEngine(cfg, transport)
            ui, bridge, _, _ = create_ui(
                cfg, offline=True, preferences=UiPreferences(root / 'ui.json'),
                services=dict(engine=engine, transport=transport))
            window = ui.rootObjects()[0]
            try:
                evaluate(ui.rootContext(), window, "openSettings('runtime', '')")
                pump(self.app, .25)
                settings = window.findChild(QObject, 'settingsPage')
                save = window.findChild(QObject, 'saveSettings')
                evaluate(ui.rootContext(), settings, "setSettingsMode('advanced')")
                evaluate(ui.rootContext(), settings, f"write('api_port', {cfg['relay_port']})")
                for attempt in (1, 2):
                    with self.subTest(attempt=attempt):
                        evaluate(ui.rootContext(), save, 'clicked()')
                        self.assertFalse(settings.property('awaitingSave'))
                        self.assertTrue(save.isEnabled())
                        self.assertTrue(settings.property('dirty'))
                        self.assertEqual(settings.property('saveMessage'), '两个服务端口不能相同')
                        self.assertEqual(bridge.config['api_port'], cfg['api_port'])
                evaluate(ui.rootContext(), settings, "write('api_port', 18532)")
                evaluate(ui.rootContext(), save, 'clicked()')
                until(self.app, lambda: not bridge.busy and not settings.property('awaitingSave'))
                self.assertEqual(bridge.lastError, '')
                self.assertFalse(settings.property('dirty'))
                self.assertIn('设置已保存', settings.property('saveMessage'))
                self.assertEqual(load(root / 'desktop' / 'settings.json')['api_port'], 18532)
            finally:
                window.hide()
                ui.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()
                bridge.close_blocking()

    def test_suppression_onset_draft_saves_and_restores_selected_mode(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            root = Path(temporary)
            cfg = copy.deepcopy(DEFAULTS)
            transport = CheckTransport()
            engine = CheckEngine(cfg, transport)
            ui, bridge, _, _ = create_ui(
                cfg, offline=True, preferences=UiPreferences(root / 'ui.json'),
                services=dict(engine=engine, transport=transport))
            window = ui.rootObjects()[0]
            try:
                evaluate(ui.rootContext(), window, "openSettings('personal','')")
                pump(self.app, .25)
                settings = window.findChild(QObject, 'settingsPage')
                choice = window.findChild(QObject, 'suppressionOnsetChoice')
                self.assertIsNotNone(choice)
                self.assertEqual(choice.property('currentValue'), 'single_frame')
                evaluate(ui.rootContext(), choice, "chosen('two_of_three')")
                self.assertEqual(choice.property('currentValue'), 'two_of_three')
                self.assertEqual(bridge.config['suppression_onset'], 'single_frame')
                evaluate(ui.rootContext(), settings, 'markAwaiting()')
                until(self.app, lambda: not bridge.busy and not settings.property('awaitingSave'))
                self.assertEqual(bridge.lastError, '')
                self.assertFalse(engine.armed)
                self.assertEqual(engine.cfg['suppression_onset'], 'two_of_three')
                self.assertEqual(load(root / 'desktop' / 'settings.json')['suppression_onset'], 'two_of_three')
            finally:
                window.hide()
                ui.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()
                bridge.close_blocking()

    def test_multiple_vehicle_components_can_be_enabled_and_edited_in_one_save(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            root = Path(temporary)
            cfg = copy.deepcopy(DEFAULTS)
            for component in cfg['vehicle']['components'].values():
                component['enabled'] = False
            transport = CheckTransport()
            engine = CheckEngine(cfg, transport)
            preferences = UiPreferences(root / 'ui.json')
            preferences.update('motion', 'off')
            ui, bridge, _, _ = create_ui(cfg, offline=True, preferences=preferences,
                                          services=dict(engine=engine, transport=transport))
            window = ui.rootObjects()[0]
            try:
                evaluate(ui.rootContext(), window, "openSettings('vehicle', 'hull')")
                pump(self.app, .3)
                settings = window.findChild(QObject, 'settingsPage')
                selector = window.findChild(QObject, 'componentSelect')
                strength = window.findChild(QObject, 'componentDamageStrength')
                scroll = window.findChild(QObject, 'settingsScroll').property('contentItem')
                for key, value in (('hull', 56), ('engine', 29)):
                    enabled = window.findChild(QObject, 'componentEnabled_' + key)
                    self.assertIsNotNone(enabled)
                    self.assertFalse(enabled.property('checked'))
                    point = enabled.mapToScene(QPointF(enabled.width() / 2, enabled.height() / 2))
                    top = scroll.mapToScene(QPointF()).y()
                    if point.y() > top + scroll.height() - 12:
                        scroll.setProperty('contentY', scroll.property('contentY') + point.y() - top - scroll.height() / 2)
                        pump(self.app, .1)
                        point = enabled.mapToScene(QPointF(enabled.width() / 2, enabled.height() / 2))
                    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                                     QPoint(round(point.x()), round(point.y())))
                    pump(self.app, .1)
                    self.assertTrue(enabled.property('checked'))
                    evaluate(ui.rootContext(), selector, f"chosen('{key}')")
                    self.assertEqual(settings.property('selectedPart'), key)
                    evaluate(ui.rootContext(), strength, f'edited({value})')
                    self.assertEqual(strength.property('value'), value)
                evaluate(ui.rootContext(), settings, 'markAwaiting()')
                until(self.app, lambda: not bridge.busy and not settings.property('awaitingSave'))
                saved = load(root / 'desktop' / 'settings.json')['vehicle']['components']
                self.assertTrue(saved['hull']['enabled'])
                self.assertTrue(saved['engine']['enabled'])
                self.assertEqual(saved['hull']['damage_max_strength'], 56)
                self.assertEqual(saved['engine']['damage_max_strength'], 29)
                self.assertFalse(saved['turret']['enabled'])
            finally:
                window.hide()
                ui.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()
                bridge.close_blocking()

    def test_asr_leaf_save_preserves_concurrent_vehicle_and_channel(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            root = Path(temporary)
            cfg = copy.deepcopy(DEFAULTS)
            cfg.update(feedback_mode='advanced', overlay_key_guard={'enabled': True, 'keys': []})
            transport = CheckTransport()
            engine = CheckEngine(cfg, transport)
            ui, bridge, _, _ = create_ui(
                cfg, offline=True, preferences=UiPreferences(root / 'ui.json'),
                services=dict(engine=engine, transport=transport))
            window = ui.rootObjects()[0]
            window.setWidth(900)
            window.setHeight(760)
            pump(self.app, .3)
            try:
                evaluate(ui.rootContext(), window, "openSettings('asr','bleeding')")
                pump(self.app, .3)
                settings = window.findChild(QObject, 'settingsPage')
                self.assertIsNotNone(settings)

                evaluate(ui.rootContext(), settings, "setAsrCustom(true)")
                evaluate(ui.rootContext(), settings, "setAsr('release_seconds', 1.2)")
                self.assertTrue(settings.property('dirty'))

                # A different page changes vehicle and channel while the ASR
                # draft is still open. This is the exact stale-draft repro.
                window.setProperty('page', 'run')
                pump(self.app, .2)
                bridge.applyConfig(dict(operation_mode='vehicle', channel='B'))
                until(self.app, lambda: not bridge.busy)
                pump(self.app, .2)
                self.assertEqual(bridge.config['operation_mode'], 'vehicle')
                self.assertEqual(bridge.config['channel'], 'B')

                evaluate(ui.rootContext(), window, "openSettings('asr','bleeding')")
                pump(self.app, .3)
                save = window.findChild(QObject, 'saveSettings')
                point = save.mapToScene(QPointF(save.width() / 2, save.height() / 2))
                QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                                 QPoint(round(point.x()), round(point.y())))
                until(self.app, lambda: not bridge.busy and not settings.property('awaitingSave'))
                pump(self.app, .2)

                saved = load(root / 'desktop' / 'settings.json')
                self.assertEqual(saved['operation_mode'], 'vehicle')
                self.assertEqual(saved['channel'], 'B')
                self.assertTrue(saved['events']['bleeding']['asr_enabled'])
                self.assertEqual(saved['events']['bleeding']['asr']['release_seconds'], 1.2)
                self.assertEqual(settings.property('draft').toVariant()['operation_mode'], 'vehicle')
                self.assertEqual(settings.property('draft').toVariant()['channel'], 'B')
                self.assertFalse(settings.property('dirty'))
                self.assertEqual(bridge.lastError, '')

                # A no-op (changed and changed back) must not submit or wedge
                # awaitingSave; it rebases the draft to the latest backend state.
                evaluate(ui.rootContext(), settings, "setAsrCustom(false)")
                evaluate(ui.rootContext(), settings, "setAsrCustom(true)")
                self.assertTrue(settings.property('dirty'))
                point = save.mapToScene(QPointF(save.width() / 2, save.height() / 2))
                QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                                 QPoint(round(point.x()), round(point.y())))
                pump(self.app, .3)
                self.assertFalse(settings.property('awaitingSave'))
                self.assertIn('没有需要保存', settings.property('saveMessage'))
                self.assertFalse(bridge.busy)
                self.assertEqual(bridge.lastError, '')
                latest = load(root / 'desktop' / 'settings.json')
                self.assertEqual(latest['operation_mode'], 'vehicle')
                self.assertEqual(latest['channel'], 'B')
                self.assertEqual(latest['events']['bleeding']['asr']['release_seconds'], 1.2)
            finally:
                window.hide()
                ui.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()
                bridge.close_blocking()


if __name__ == '__main__':
    unittest.main()
