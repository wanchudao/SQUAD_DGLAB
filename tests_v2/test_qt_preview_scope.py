"""Preview image conversion is scoped to the only page that displays it."""
import copy
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

import numpy as np
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtQml import QQmlExpression

from squad_v2.config import DEFAULTS
from squad_v2.qt_preferences import UiPreferences
from squad_v2.qt_runner import create_application, create_ui
from squad_v2.qt_selfcheck import CheckEngine, CheckTransport, pump


class PreviewScopeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_application(['Preview scope test'])

    def test_feedback_and_settings_pages_stop_preview_conversion(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            root = Path(temporary)
            cfg = copy.deepcopy(DEFAULTS)
            cfg.update(preview=True)
            transport = CheckTransport()
            engine = CheckEngine(cfg, transport)
            ui, bridge, provider, _ = create_ui(
                cfg, offline=True, preferences=UiPreferences(root / 'ui.json'),
                services=dict(engine=engine, transport=transport))
            window = ui.rootObjects()[0]
            window.setWidth(1180)
            window.setHeight(800)
            pump(self.app, .4)
            try:
                engine.preview = np.zeros((48, 80, 3), np.uint8)
                deadline = time.monotonic() + 3
                while provider.conversions == 0 and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(.01)
                self.assertGreater(provider.conversions, 0)
                self.assertTrue(bool(bridge.previewUrl))

                window.setProperty('page', 'feedback')
                pump(self.app, .4)
                before = provider.conversions
                for index in range(8):
                    engine.preview = np.full((48, 80, 3), index, np.uint8)
                    pump(self.app, .05)
                self.assertEqual(provider.conversions, before)

                QQmlExpression(ui.rootContext(), window, "openSettings('asr','')").evaluate()
                pump(self.app, .4)
                before = provider.conversions
                engine.preview = np.ones((48, 80, 3), np.uint8)
                pump(self.app, .35)
                self.assertEqual(provider.conversions, before)

                window.setProperty('page', 'run')
                pump(self.app, .4)
                engine.preview = np.full((48, 80, 3), 99, np.uint8)
                deadline = time.monotonic() + 3
                while provider.conversions == before and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(.01)
                self.assertGreater(provider.conversions, before)
            finally:
                window.hide()
                ui.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()
                bridge.close_blocking()


if __name__ == '__main__':
    unittest.main()
