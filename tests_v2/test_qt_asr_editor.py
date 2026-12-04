"""Real Qt mouse events on the ASR curve, then persisted backend behaviour."""
import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, Qt
from PySide6.QtQml import QQmlExpression
from PySide6.QtTest import QTest

from squad_v2.config import DEFAULTS, load, validate
from squad_v2.feedback_engine import FeedbackEngine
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
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError('Qt condition timed out')


class AsrCurveEditorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_application(['ASR editor test'])

    def open_ui(self, cfg, root):
        transport = CheckTransport()
        engine = CheckEngine(cfg, transport)
        preferences = UiPreferences(root / 'ui_settings.json')
        preferences.update('motion', 'off')
        ui, bridge, _, _ = create_ui(
            cfg, offline=True,
            preferences=preferences,
            services=dict(engine=engine, transport=transport))
        return ui, bridge, engine, transport

    def close_ui(self, ui, bridge, window):
        window.hide()
        ui.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        bridge.close_blocking()

    def click(self, window, item):
        point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                         QPoint(round(point.x()), round(point.y())))
        pump(self.app, .15)

    def click_in_body(self, window, item):
        scroll = window.findChild(QObject, 'settingsScroll').property('contentItem')
        y = item.mapToScene(QPointF(0, item.height() / 2)).y()
        top = scroll.mapToScene(QPointF()).y()
        if not top + 12 <= y <= top + scroll.height() - 12:
            scroll.setProperty('contentY', max(0, scroll.property('contentY') + y - top - scroll.height() / 2))
            pump(self.app, .1)
        self.click(window, item)

    def drag(self, window, item, start, delta):
        first = item.mapToScene(start)
        last = item.mapToScene(start + delta)
        begin = QPoint(round(first.x()), round(first.y()))
        end = QPoint(round(last.x()), round(last.y()))
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, begin)
        pump(self.app, .04)
        QTest.mouseMove(window, end)
        pump(self.app, .04)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, end)
        pump(self.app, .2)

    def show_curve(self, window, curve):
        scroll = window.findChild(QObject, 'settingsScroll').property('contentItem')
        chart_y = curve.mapToScene(QPointF()).y()
        viewport_y = scroll.mapToScene(QPointF()).y()
        scroll.setProperty('contentY', max(0, scroll.property('contentY') + chart_y - viewport_y - 8))
        pump(self.app, .15)

    def test_mouse_drag_changes_draft_saves_and_backend_consumes_it(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            root = Path(temporary)
            cfg = copy.deepcopy(DEFAULTS)
            cfg.update(suppression_enabled=True, suppression_feedback_enabled=True,
                       suppression_strength=30, global_strength_limit=100)
            ui, bridge, _, _ = self.open_ui(cfg, root)
            window = ui.rootObjects()[0]
            window.resize(900, 760)
            pump(self.app, .3)
            try:
                evaluate(ui.rootContext(), window, "openSettings('asr','suppression')")
                pump(self.app, .3)
                settings = window.findChild(QObject, 'settingsPage')
                self.assertIsNotNone(settings)
                self.assertFalse(settings.property('advanced'))
                self.click(window, window.findChild(QObject, 'settingsMode_advanced'))
                self.assertTrue(settings.property('advanced'))
                self.assertFalse(settings.property('draft').toVariant()['asr_custom_enabled'])
                toggle = window.findChild(QObject, 'asrCustomToggle')
                curve = window.findChild(QObject, 'asrCurve')
                self.assertTrue(toggle.property('visible'))
                self.assertFalse(curve.property('editable'))
                self.click_in_body(window, toggle)
                self.assertTrue(settings.property('draft').toVariant()['asr_custom_enabled'])
                self.assertTrue(curve.property('editable'))
                self.show_curve(window, curve)

                before = settings.property('draft').toVariant()['suppression_asr']
                peak = evaluate(ui.rootContext(), curve, 'pointPosition("attack_peak_pct")')
                self.drag(window, curve, peak, QPointF(0, 40))
                after_peak = settings.property('draft').toVariant()['suppression_asr']
                self.assertLess(after_peak['attack_peak_pct'], before['attack_peak_pct'])
                self.assertNotEqual(after_peak['attack_peak_pct'], before['attack_peak_pct'])

                duration = evaluate(ui.rootContext(), curve, 'pointPosition("attack_seconds")')
                self.drag(window, curve, duration, QPointF(60, 0))
                after_duration = settings.property('draft').toVariant()['suppression_asr']
                self.assertGreater(after_duration['attack_seconds'], before['attack_seconds'])

                sustain = evaluate(ui.rootContext(), curve, 'pointPosition("sustain_pct")')
                self.drag(window, curve, sustain, QPointF(0, -24))
                after_sustain = settings.property('draft').toVariant()['suppression_asr']
                self.assertGreater(after_sustain['sustain_pct'], before['sustain_pct'])

                release = evaluate(ui.rootContext(), curve, 'pointPosition("release_seconds")')
                self.drag(window, curve, release, QPointF(34, 0))
                after_release = settings.property('draft').toVariant()['suppression_asr']
                self.assertGreater(after_release['release_seconds'], before['release_seconds'])
                self.assertTrue(settings.property('dirty'))

                self.click(window, window.findChild(QObject, 'saveSettings'))
                until(self.app, lambda: not bridge.busy)
                saved = load(root / 'desktop' / 'settings.json')
                self.assertTrue(saved['asr_custom_enabled'])
                self.assertEqual(saved['feedback_mode'], 'advanced')
                self.assertEqual(saved['challenge_rules'], [])
                self.assertEqual(saved['suppression_asr'], after_release)
                self.assertEqual(bridge.config['suppression_asr'], after_release)
                self.assertEqual(bridge.config['asr_custom_enabled'], True)
                self.assertFalse(settings.property('dirty'))
            finally:
                self.close_ui(ui, bridge, window)

            # Reopen from the persisted file and confirm the editor and bridge
            # still show the same values (not merely the previous preview).
            reopened_cfg = load(root / 'desktop' / 'settings.json')
            ui, bridge, _, _ = self.open_ui(reopened_cfg, root)
            window = ui.rootObjects()[0]
            window.resize(900, 760)
            pump(self.app, .3)
            try:
                evaluate(ui.rootContext(), window, "openSettings('asr','suppression')")
                pump(self.app, .3)
                settings = window.findChild(QObject, 'settingsPage')
                curve = window.findChild(QObject, 'asrCurve')
                self.assertTrue(settings.property('draft').toVariant()['asr_custom_enabled'])
                self.assertEqual(settings.property('draft').toVariant()['suppression_asr'], saved['suppression_asr'])
                self.assertEqual(curve.property('attackPeakPct'), saved['suppression_asr']['attack_peak_pct'])
                self.assertEqual(curve.property('attackSeconds'), saved['suppression_asr']['attack_seconds'])

                # Returning to simple settings keeps the explicitly enabled envelope.
                self.click(window, window.findChild(QObject, 'settingsMode_simple'))
                self.assertFalse(settings.property('advanced'))
                self.assertFalse(curve.property('visible'))
                self.click(window, window.findChild(QObject, 'saveSettings'))
                until(self.app, lambda: not bridge.busy and not settings.property('awaitingSave'))
                simple = load(root / 'desktop' / 'settings.json')
                self.assertEqual(simple['feedback_mode'], 'simple')
                self.assertEqual(simple['suppression_asr'], saved['suppression_asr'])
                engine = FeedbackEngine(validate(simple))
                engine.observe_b(set(), 0, 0)
                engine.observe_suppression('positive', 0, 0)
                selected = engine.select(0)
                expected = max(0, min(saved['global_strength_limit'],
                                      round(saved['suppression_strength'] * saved['suppression_asr']['attack_peak_pct'] / 100)))
                self.assertIsNotNone(selected)
                self.assertEqual(selected['event'], 'suppression')
                self.assertEqual(selected['profile']['strength'], expected)
                self.assertEqual(engine.status(0)['mode'], 'simple')
                self.assertEqual(engine.status(0)['challenges'], [])
                self.assertEqual(engine.status(0)['asr']['source'], 'custom')
            finally:
                self.close_ui(ui, bridge, window)

    def test_advanced_mode_leaves_the_saved_asr_curve_off(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            root = Path(temporary)
            cfg = copy.deepcopy(DEFAULTS)
            asr = dict(DEFAULTS['suppression_asr'], attack_peak_pct=180, attack_seconds=1.2,
                       sustain_pct=80, release_seconds=.8)
            cfg.update(feedback_mode='advanced', suppression_asr=asr, asr_custom_enabled=False,
                       suppression_enabled=True, suppression_feedback_enabled=True)
            ui, bridge, _, _ = self.open_ui(cfg, root)
            window = ui.rootObjects()[0]
            window.resize(900, 760)
            pump(self.app, .3)
            try:
                evaluate(ui.rootContext(), window, "openSettings('asr','')")
                pump(self.app, .3)
                curve = window.findChild(QObject, 'asrCurve')
                toggle = window.findChild(QObject, 'asrCustomToggle')
                self.assertFalse(curve.property('editable'))
                self.assertEqual(curve.property('attackPeakPct'), 180)
                self.assertEqual(curve.property('attackSeconds'), 1.2)
                self.assertEqual(curve.property('sustainPct'), 80)
                self.assertEqual(curve.property('releaseSeconds'), .8)
                self.assertTrue(toggle.property('visible'))
                self.assertFalse(toggle.property('checkedValue'))
                self.assertEqual(bridge.config['asr_custom_enabled'], False)
            finally:
                self.close_ui(ui, bridge, window)

    def test_extended_values_and_curve_modes_stay_on_chart(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            root = Path(temporary)
            cfg = copy.deepcopy(DEFAULTS)
            asr = dict(DEFAULTS['suppression_asr'], attack_peak_pct=650, attack_seconds=8,
                       sustain_pct=450, release_seconds=7, attack_curve='step',
                       release_curve='ease_in')
            cfg.update(suppression_enabled=True, suppression_feedback_enabled=True,
                       feedback_mode='advanced', asr_custom_enabled=True, suppression_asr=asr)
            ui, bridge, _, _ = self.open_ui(cfg, root)
            window = ui.rootObjects()[0]
            window.resize(900, 760)
            pump(self.app, .3)
            try:
                evaluate(ui.rootContext(), window, "openSettings('asr','')")
                pump(self.app, .3)
                curve = window.findChild(QObject, 'asrCurve')
                self.assertGreaterEqual(curve.property('amplitudeMaximum'), 700)
                self.assertGreaterEqual(curve.property('durationMaximum'), 8)
                self.assertEqual(curve.property('attackCurve'), 'step')
                self.assertEqual(curve.property('releaseCurve'), 'ease_in')
                for field in ('attack_peak_pct', 'attack_seconds', 'sustain_pct', 'release_seconds'):
                    point = evaluate(ui.rootContext(), curve, f'pointPosition("{field}")')
                    self.assertGreaterEqual(point.x(), 0)
                    self.assertGreaterEqual(point.y(), 0)
                    self.assertLessEqual(point.x(), curve.property('width'))
                    self.assertLessEqual(point.y(), curve.property('height'))
            finally:
                self.close_ui(ui, bridge, window)

    def test_vehicle_personal_asr_requires_guard_and_saves_two_independent_curves(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            root = Path(temporary)
            cfg = copy.deepcopy(DEFAULTS)
            cfg.update(feedback_mode='advanced', operation_mode='vehicle')
            ui, bridge, _, _ = self.open_ui(cfg, root)
            window = ui.rootObjects()[0]
            window.resize(900, 760)
            pump(self.app, .3)
            try:
                evaluate(ui.rootContext(), window, "openSettings('asr','bleeding')")
                pump(self.app, .25)
                settings = window.findChild(QObject, 'settingsPage')
                toggle = window.findChild(QObject, 'asrCustomToggle')
                guard = window.findChild(QObject, 'asrGuardEnable')
                curve = window.findChild(QObject, 'asrCurve')
                self.assertEqual(settings.property('selectedAsrEvent'), 'bleeding')
                self.assertFalse(toggle.property('enabled'))
                self.assertFalse(curve.property('editable'))
                self.click_in_body(window, guard)
                self.assertTrue(toggle.property('enabled'))
                self.click_in_body(window, toggle)
                self.assertTrue(curve.property('editable'))
                evaluate(ui.rootContext(), settings, "setAsr('release_seconds', .85)")

                self.click_in_body(window, window.findChild(QObject, 'asrEvent_incap'))
                self.assertEqual(settings.property('selectedAsrEvent'), 'incap')
                self.assertFalse(toggle.property('checkedValue'))
                self.assertEqual(curve.property('releaseSeconds'), DEFAULTS['suppression_asr']['release_seconds'])
                self.click_in_body(window, toggle)
                evaluate(ui.rootContext(), settings, "setAsr('release_seconds', 1.1)")
                self.click(window, window.findChild(QObject, 'saveSettings'))
                until(self.app, lambda: not bridge.busy and not settings.property('awaitingSave'))
                saved = load(root / 'desktop' / 'settings.json')
                self.assertEqual(saved['overlay_key_guard'], {'enabled': True, 'keys': []})
                self.assertTrue(saved['events']['bleeding']['asr_enabled'])
                self.assertEqual(saved['events']['bleeding']['asr']['release_seconds'], .85)
                self.assertTrue(saved['events']['incap']['asr_enabled'])
                self.assertEqual(saved['events']['incap']['asr']['release_seconds'], 1.1)
                self.assertFalse(saved['asr_custom_enabled'])
            finally:
                self.close_ui(ui, bridge, window)


if __name__ == '__main__':
    unittest.main()
