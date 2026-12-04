"""Real mouse drag on the main waveform graph, including long-waveform tails."""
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


class WaveformDragTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_application(['Waveform drag test'])

    def open_ui(self, cfg, root):
        transport = CheckTransport()
        engine = CheckEngine(cfg, transport)
        ui, bridge, _, _ = create_ui(
            cfg, offline=True,
            preferences=UiPreferences(root / 'ui_settings.json'),
            services=dict(engine=engine, transport=transport))
        window = ui.rootObjects()[0]
        window.resize(900, 760)
        pump(self.app, .3)
        return ui, bridge, window

    def close_ui(self, ui, bridge, window):
        window.hide()
        ui.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        bridge.close_blocking()

    def click_item(self, window, item):
        point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                         QPoint(round(point.x()), round(point.y())))
        pump(self.app, .2)

    def drag_graph(self, window, manager, ui, start_sample, end_sample, start_value, end_value):
        graph = window.findChild(QObject, 'waveformGraph')
        self.assertIsNotNone(graph)
        first = QPointF(float(evaluate(ui.rootContext(), manager, f'sampleX({start_sample})')),
                        float(evaluate(ui.rootContext(), manager, f'valueY({start_value})')))
        last = QPointF(float(evaluate(ui.rootContext(), manager, f'sampleX({end_sample})')),
                       float(evaluate(ui.rootContext(), manager, f'valueY({end_value})')))
        begin = graph.mapToScene(first)
        end = graph.mapToScene(last)
        start = QPoint(round(begin.x()), round(begin.y()))
        finish = QPoint(round(end.x()), round(end.y()))
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, start)
        pump(self.app, .04)
        QTest.mouseMove(window, finish)
        pump(self.app, .04)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, finish)
        pump(self.app, .25)

    def test_copy_builtin_drag_amplitude_frequency_save_and_reopen(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            root = Path(temporary)
            cfg = copy.deepcopy(DEFAULTS)
            ui, bridge, window = self.open_ui(cfg, root)
            try:
                window.setProperty('page', 'feedback')
                pump(self.app, .3)
                manager = window.findChild(QObject, 'waveformManager')
                evaluate(ui.rootContext(), manager, 'openManager("bleeding")')
                pump(self.app, .3)
                self.assertTrue(manager.property('readOnly'))
                self.assertEqual(int(evaluate(ui.rootContext(), manager, 'sampleCount')), 48)
                original = evaluate(ui.rootContext(), manager, 'collectRows()').toVariant()

                self.click_item(window, window.findChild(QObject, 'waveformSaveButton'))
                self.assertFalse(manager.property('readOnly'))
                self.assertTrue(str(manager.property('selectedId')).startswith('custom_'))
                waveform_id = str(manager.property('selectedId'))

                self.drag_graph(window, manager, ui, 8, 20, 80, 80)
                rows = evaluate(ui.rootContext(), manager, 'collectRows()').toVariant()
                self.assertEqual(rows[2]['amplitude'], [80, 80, 80, 80])
                self.assertEqual(rows[1]['amplitude'], original[1]['amplitude'])
                self.assertEqual(rows[6]['amplitude'], original[6]['amplitude'])
                self.assertNotEqual(rows[5]['amplitude'], original[5]['amplitude'])

                self.click_item(window, evaluate(ui.rootContext(), manager, 'modeButton(1)'))
                self.assertEqual(manager.property('editMode'), 1)
                self.drag_graph(window, manager, ui, 12, 16, 200, 200)
                rows = evaluate(ui.rootContext(), manager, 'collectRows()').toVariant()
                edited_frequency = rows[3]['frequency'][0]
                # Mouse events use whole pixels, so the nearest row can map to 199–201.
                self.assertLessEqual(abs(edited_frequency - 200), 1)
                self.assertEqual(rows[3]['frequency'], [edited_frequency] * 4)
                self.assertEqual(rows[4]['frequency'][0], edited_frequency)
                self.assertEqual(rows[2]['frequency'], original[2]['frequency'])
                self.assertEqual(rows[5]['frequency'], original[5]['frequency'])

                self.click_item(window, window.findChild(QObject, 'waveformSaveButton'))
                until(self.app, lambda: not bridge.busy)
                persisted = bridge.waveformDetails(waveform_id)['rows']
                self.assertEqual(persisted[2]['amplitude'], [80, 80, 80, 80])
                self.assertEqual(persisted[3]['frequency'], [edited_frequency] * 4)
                self.assertEqual(bridge.config['events']['bleeding']['waveform'], 'bleeding')
            finally:
                self.close_ui(ui, bridge, window)

            # Close and reopen the app; the custom library item must still load.
            cfg = load(root / 'desktop' / 'settings.json') if (root / 'desktop' / 'settings.json').exists() else copy.deepcopy(DEFAULTS)
            ui, bridge, window = self.open_ui(cfg, root)
            try:
                window.setProperty('page', 'feedback')
                pump(self.app, .3)
                manager = window.findChild(QObject, 'waveformManager')
                detail = bridge.waveformDetails(waveform_id)
                self.assertTrue(detail['custom'])
                evaluate(ui.rootContext(), manager, 'openManager(' + repr(waveform_id) + ')')
                pump(self.app, .35)
                self.assertEqual(evaluate(ui.rootContext(), manager, 'collectRows()').toVariant(), detail['rows'])
                self.assertEqual(manager.property('nameDraft'), detail['name'])
            finally:
                self.close_ui(ui, bridge, window)

    def test_long_waveform_tail_drag_is_not_truncated(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            root = Path(temporary)
            cfg = copy.deepcopy(DEFAULTS)
            ui, bridge, window = self.open_ui(cfg, root)
            try:
                frames = 300
                rows = [dict(frequency=[10, 20, 30, 40], amplitude=[(index * 7) % 101] * 4)
                        for index in range(frames)]
                saved = bridge.saveWaveform('', '长波形尾部拖动', rows)
                self.assertTrue(saved['ok'], saved.get('error'))
                waveform_id = saved['id']
                window.setProperty('page', 'feedback')
                pump(self.app, .3)
                manager = window.findChild(QObject, 'waveformManager')
                evaluate(ui.rootContext(), manager, 'openManager(' + repr(waveform_id) + ')')
                pump(self.app, .4)
                self.assertEqual(int(evaluate(ui.rootContext(), manager, 'sampleCount')), frames * 4)
                evaluate(ui.rootContext(), manager, 'zoom = 40; pan = 1; touch()')
                pump(self.app, .3)
                before = evaluate(ui.rootContext(), manager, 'collectRows()').toVariant()
                self.drag_graph(window, manager, ui, 1199, 1199, 90, 90)
                after = evaluate(ui.rootContext(), manager, 'collectRows()').toVariant()
                self.assertEqual(after[0], before[0])
                self.assertNotEqual(after[-1]['amplitude'], before[-1]['amplitude'])
                self.assertEqual(after[-1]['amplitude'][:3], before[-1]['amplitude'][:3])
                self.assertEqual(after[-1]['amplitude'][3], 90)
                self.click_item(window, window.findChild(QObject, 'waveformSaveButton'))
                until(self.app, lambda: not bridge.busy)
                persisted = bridge.waveformDetails(waveform_id)['rows']
                self.assertEqual(len(persisted), frames)
                self.assertEqual(persisted[0], before[0])
                self.assertEqual(persisted[-1]['amplitude'][3], 90)
            finally:
                self.close_ui(ui, bridge, window)

    def test_backend_keeps_3000_frame_limit(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            root = Path(temporary)
            cfg = copy.deepcopy(DEFAULTS)
            ui, bridge, window = self.open_ui(cfg, root)
            try:
                accepted = bridge.saveWaveform('', '上限内', [dict(frequency=[10] * 4, amplitude=[0] * 4)] * 3000)
                self.assertTrue(accepted['ok'], accepted.get('error'))
                self.assertEqual(len(bridge.waveformDetails(accepted['id'])['rows']), 3000)
                rejected = bridge.saveWaveform('', '超过上限', [dict(frequency=[10] * 4, amplitude=[0] * 4)] * 3001)
                self.assertFalse(rejected['ok'])
                self.assertIn('3000', rejected['error'])
            finally:
                self.close_ui(ui, bridge, window)


if __name__ == '__main__':
    unittest.main()
