"""The editor must round-trip every frame accepted by the native import path."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QUrl
from PySide6.QtQml import QQmlExpression

from squad_v2.config import DEFAULTS
from squad_v2.qt_preferences import UiPreferences
from squad_v2.qt_runner import create_application, create_ui
from squad_v2.qt_selfcheck import CheckEngine, CheckTransport, pump


class WaveformEditorTest(unittest.TestCase):
    def test_long_import_can_edit_and_save_its_last_frame(self):
        app = create_application(['Waveform editor test'])
        cfg = copy.deepcopy(DEFAULTS)
        transport = CheckTransport()
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, SQUAD_DATA_DIR=temp):
            root = Path(temp)
            ui, bridge, _, _ = create_ui(cfg, offline=True, preferences=UiPreferences(root / 'ui.json'),
                                          services=dict(engine=CheckEngine(cfg, transport), transport=transport))
            window = ui.rootObjects()[0]
            try:
                window.setProperty('page', 'feedback')
                pump(app, .2)
                manager = window.findChild(QObject, 'waveformManager')
                self.assertIsNotNone(manager)

                def evaluate(code):
                    expression = QQmlExpression(ui.rootContext(), manager, code)
                    result, _ = expression.evaluate()
                    self.assertFalse(expression.hasError(), expression.error().toString())
                    return result

                filename = root / 'example.json'
                filename.write_text(json.dumps(['0A0A0A0A32323232'] * 101), encoding='utf-8')
                local_url = json.dumps(QUrl.fromLocalFile(str(filename)).toString())
                evaluate(f'importFromUrl({local_url})')
                self.assertEqual(evaluate('collectRows().length'), 101)
                waveform_id = manager.property('selectedId')
                evaluate('setCell(100, "a3", 53)')
                evaluate('saveCurrent()')
                self.assertEqual(manager.property('selectedId'), waveform_id)
                rows = bridge.waveformDetails(waveform_id)['rows']
                self.assertEqual(len(rows), 101)
                self.assertEqual(rows[0]['amplitude'], [50, 50, 50, 50])
                self.assertEqual(rows[-1]['amplitude'], [50, 50, 50, 53])
            finally:
                bridge.close_blocking()
                window.hide()
                ui.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
