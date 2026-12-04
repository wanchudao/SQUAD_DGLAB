"""Quantified scroll check: one viewport, live status updates, real scene frames."""
import copy
import json
import os
from pathlib import Path
import statistics
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('QSG_RENDER_LOOP', 'basic')

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest

from squad_v2.config import DEFAULTS
from squad_v2.qt_preferences import UiPreferences
from squad_v2.qt_runner import create_application, create_ui
from squad_v2.qt_selfcheck import CheckEngine, CheckTransport, pump


class ScrollPerfTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_application(['Scroll performance test'])

    def test_feedback_page_scrolls_live_content_at_readable_frame_rate(self):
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
                window.setProperty('page', 'feedback')
                pump(self.app, .5)
                scroll = window.findChild(QObject, 'feedbackScroll')
                self.assertIsNotNone(scroll)
                content = scroll.property('contentItem')
                bridge.action('start')
                deadline = time.monotonic() + 3
                while bridge.busy and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(.01)
                pump(self.app, .3)
                viewport = float(content.property('height'))
                content_height = float(content.property('contentHeight'))
                self.assertGreater(content_height, viewport * 2)
                # The feedback page itself must not create a second ScrollView.
                import re
                source = (Path(__file__).resolve().parents[1] / 'squad_v2/qml/FeedbackPage.qml').read_text(encoding='utf-8')
                self.assertIsNone(re.search(r'(?m)^\s*ScrollView\s*\{', source))
                self.assertNotIn('contentWidth', source)

                # A real wheel event must reach the one page ScrollView.
                position = QPointF(500, 400)
                wheel = QWheelEvent(position, position, QPoint(0, -80), QPoint(0, -120),
                                    Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)
                QCoreApplication.sendEvent(window, wheel)
                pump(self.app, .3)
                self.assertGreater(float(content.property('contentY')), 0)
                content.setProperty('contentY', 0)
                pump(self.app, .1)

                rendered = []
                view_changes = []
                bridge.viewChanged.connect(lambda: view_changes.append(1))

                def on_frame():
                    rendered.append(time.perf_counter())

                window.afterRendering.connect(on_frame)
                span = max(1.0, content_height - viewport)
                state = {'start': time.perf_counter(), 'updates': 0}

                def step():
                    elapsed = time.perf_counter() - state['start']
                    content.setProperty('contentY', (elapsed * 220.0) % span)
                    if elapsed > state['updates'] * .28:
                        engine.combined = not engine.combined
                        state['updates'] += 1

                timer = QTimer()
                timer.setInterval(16)
                timer.timeout.connect(step)
                timer.start()
                started = time.perf_counter()
                while time.perf_counter() - started < 2.5:
                    self.app.processEvents()
                    time.sleep(.001)
                timer.stop()
                pump(self.app, .2)
                try:
                    window.afterRendering.disconnect(on_frame)
                except (RuntimeError, TypeError):
                    pass
                bridge.viewChanged.disconnect()
                self.assertGreater(len(view_changes), 3, 'live status did not update while scrolling')
                self.assertGreater(len(rendered), 40, 'scene graph did not render while scrolling')
                gaps = [(rendered[index] - rendered[index - 1]) * 1000.0
                        for index in range(1, len(rendered))]
                ordered = sorted(gaps)
                p95 = ordered[max(0, int(len(ordered) * .95) - 1)]
                fps = len(rendered) / 2.5
                # Generous offscreen-software thresholds; the point is to catch
                # the old nested-scroll/layout-storm regression, not GPU timing.
                self.assertGreaterEqual(fps, 25.0, f'fps={fps:.1f} p95={p95:.1f}ms')
                self.assertLessEqual(p95, 50.0, f'fps={fps:.1f} p95={p95:.1f}ms')
                metrics = dict(fps=round(fps, 2), p95_ms=round(p95, 2),
                               frames=len(rendered), view_updates=len(view_changes),
                               content_height=content_height, viewport=viewport,
                               p50_ms=round(statistics.median(gaps), 2))
                print('SCROLL_METRICS', metrics)
                # An ordinary test run must not leave a repository artifact.
                # Callers that want the JSON can provide an explicit path.
                optional = os.environ.get('SQUAD_SCROLL_METRICS_PATH')
                if optional:
                    Path(optional).write_text(json.dumps(metrics, ensure_ascii=False, indent=2),
                                              encoding='utf-8')
            finally:
                window.hide()
                ui.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()
                bridge.close_blocking()


if __name__ == '__main__':
    unittest.main()
