"""Run-page readouts distinguish detection, configured switches and output."""
import copy
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtQml import QQmlExpression

from squad_v2.config import DEFAULTS
from squad_v2.qt_preferences import UiPreferences
from squad_v2.qt_runner import create_application, create_ui
from squad_v2.qt_selfcheck import CheckEngine, CheckTransport, pump


def evaluate(context, obj, code):
    expression = QQmlExpression(context, obj, code)
    result = expression.evaluate()[0]
    if expression.hasError():
        raise AssertionError(expression.error().toString())
    return result


class RunStatusTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_application(['Run status test'])

    def test_main_window_uses_program_branding(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            cfg = copy.deepcopy(DEFAULTS)
            transport = CheckTransport()
            engine = CheckEngine(cfg, transport)
            ui, bridge, _, _ = create_ui(
                cfg, offline=True, preferences=UiPreferences(Path(temporary) / 'ui.json'),
                services=dict(engine=engine, transport=transport))
            window = ui.rootObjects()[0]
            try:
                pump(self.app, .3)
                logo = window.findChild(QObject, 'programBrandIcon')
                name = window.findChild(QObject, 'programBrandName')
                self.assertIsNotNone(logo)
                self.assertIsNotNone(name)
                self.assertEqual(name.property('text'), 'SQUAD X DGLAB')
                self.assertTrue(window.title().startswith('SQUAD X DGLAB  '))
                self.assertTrue(logo.property('visible'))
                self.assertEqual(logo.property('source').fileName(),
                                 'squad_x_dglab_program_icon.png')
                self.assertTrue(evaluate(ui.rootContext(), logo, 'status === 1'))  # Image.Ready
                self.assertFalse(window.icon().isNull())
                self.assertEqual(window.icon().cacheKey(), self.app.windowIcon().cacheKey())
            finally:
                window.hide()
                ui.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()
                bridge.close_blocking()

    def test_personal_feedback_states_and_vehicle_hides_suppression(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            root = Path(temporary)
            cfg = copy.deepcopy(DEFAULTS)
            cfg.update(suppression_enabled=True, suppression_feedback_enabled=True)
            transport = CheckTransport()
            engine = CheckEngine(cfg, transport)
            ui, bridge, _, _ = create_ui(
                cfg, offline=True, preferences=UiPreferences(root / 'ui.json'),
                services=dict(engine=engine, transport=transport))
            window = ui.rootObjects()[0]
            window.setWidth(1180)
            window.setHeight(800)
            pump(self.app, .4)
            try:
                bridge.action('start')
                deadline = time.monotonic() + 3
                while bridge.busy and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(.01)
                pump(self.app, .2)
                engine.combined = True
                pump(self.app, .4)
                run_page = window.findChild(QObject, 'runPage')
                self.assertIsNotNone(run_page)
                self.assertEqual(evaluate(ui.rootContext(), run_page, "detectionLabel('bleeding')"), '已识别')
                self.assertEqual(evaluate(ui.rootContext(), run_page, "detectionLabel('incap')"), '未识别到')
                self.assertEqual(evaluate(ui.rootContext(), run_page, "detectionLabel('death')"), '暂未判读')
                self.assertEqual(evaluate(ui.rootContext(), run_page, "feedbackState('bleeding')"), '输出中')
                self.assertEqual(evaluate(ui.rootContext(), run_page, "feedbackState('incap')"), '已启用 · 等待触发')
                self.assertTrue(evaluate(ui.rootContext(), run_page, 'suppressionVisible'))
                device = window.findChild(QObject, 'runDeviceLabel')
                self.assertEqual(device.property('text'), bridge.view['device'])
                current = window.findChild(QObject, 'currentFeedbackLabel')
                self.assertIn('流血', current.property('text'))

                bridge.switchMode('vehicle')
                deadline = time.monotonic() + 4
                while (time.monotonic() < deadline and
                       (bridge.busy or bridge.view['mode'] != 'vehicle')):
                    self.app.processEvents()
                    time.sleep(.01)
                pump(self.app, .5)
                self.assertFalse(evaluate(ui.rootContext(), run_page, 'suppressionVisible'))
                self.assertEqual(bridge.view['suppression']['state'], 'unavailable')
                self.assertFalse(bridge.view['suppression']['model_ready'])
            finally:
                window.hide()
                ui.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()
                bridge.close_blocking()


if __name__ == '__main__':
    unittest.main()
