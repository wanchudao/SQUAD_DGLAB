"""125% DPI / narrow-viewport layout check in its own Qt process."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


PROBE = r'''
import copy
import json
import os
from pathlib import Path
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtQml import QQmlExpression
from squad_v2.config import DEFAULTS
from squad_v2.qt_preferences import UiPreferences
from squad_v2.qt_runner import create_application, create_ui
from squad_v2.qt_selfcheck import CheckEngine, CheckTransport, pump

app = create_application(['dpi-125-probe'])
cfg = copy.deepcopy(DEFAULTS)
cfg.update(feedback_mode='advanced', suppression_enabled=True, suppression_feedback_enabled=True)
transport = CheckTransport()
engine = CheckEngine(cfg, transport)
prefs = UiPreferences(Path(os.environ['SQUAD_DATA_DIR']) / 'ui.json')
prefs.update('motion', 'off')
ui, bridge, _, _ = create_ui(cfg, offline=True, preferences=prefs,
                             services=dict(engine=engine, transport=transport))
window = ui.rootObjects()[0]

def item(name):
    found = window.findChild(QObject, name)
    assert found is not None, name
    return found

def bounds(obj):
    pos = obj.mapToScene(QPointF())
    return [pos.x(), pos.y(), pos.x() + obj.width(), pos.y() + obj.height()]

def evaluate(scope, code):
    expression = QQmlExpression(ui.rootContext(), scope, code)
    expression.evaluate()
    assert not expression.hasError(), expression.error().toString()

def fits(outer, inner):
    return (inner[0] >= outer[0] - 1 and inner[1] >= outer[1] - 1
            and inner[2] <= outer[2] + 1 and inner[3] <= outer[3] + 1)

try:
    pump(app, 1.0)
    evaluate(window, "openSettings('asr', '')")
    pump(app, .25)
    action = item('actionbar')
    curve = item('asrCurve')
    viewport = bounds(item('settingsScroll'))
    chart = bounds(curve)
    save = bounds(item('saveSettings'))
    action_bounds = bounds(action)
    result = dict(size=[window.width(), window.height()], scale=window.devicePixelRatio(),
                  saved_size=[bridge.ui['mainWidth'], bridge.ui['mainHeight']],
                  last_error=bridge.lastError, action_visible=action.property('visible'),
                  action_fits=fits([0, 0, window.width(), window.height()], action_bounds),
                  asr_save_fits=fits([0, 0, window.width(), action_bounds[1]], save),
                  chart_width=curve.width(), chart_height=curve.height(),
                  chart_fits_width=viewport[0] <= chart[0] and chart[2] <= viewport[2])

    evaluate(window, "navigate('feedback')")
    pump(app, .25)
    manager = item('waveformManager')
    evaluate(manager, "openManager('official_compression'); guideOpen = true; toggleExact()")
    pump(app, .25)
    body = item('waveformBodyScroll')
    graph = item('waveformGraph')
    popup = bounds(manager.property('contentItem'))
    save_button = item('waveformSaveButton')
    result.update(graph_fits=fits(popup, bounds(graph)), save_fits=fits(popup, bounds(save_button)),
                  popup_fits=fits([0, 0, window.width(), window.height()], popup))
    body_bounds = bounds(body)
    position = QPointF(body_bounds[0] + body.width() * .8, body_bounds[1] + body.height() * .6)
    before_wheel = body.property('contentY')
    event = QWheelEvent(position, position, QPoint(), QPoint(0, -120),
                        Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)
    QCoreApplication.sendEvent(window, event)
    pump(app, .3)
    result['wheel_scrolls'] = body.property('contentY') > before_wheel
    print('DPI_RESULT ' + json.dumps(result, ensure_ascii=False))
finally:
    window.hide()
    ui.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    bridge.close_blocking()
'''


class Dpi125LayoutTest(unittest.TestCase):
    def test_125_percent_keeps_chart_and_editor_actions_accessible(self):
        root = Path(__file__).resolve().parents[1]
        for width, height, logical_size in ((800, 800, [616, 600]), (1366, 768, [1069, 574])):
            with self.subTest(width=width, height=height), tempfile.TemporaryDirectory() as temporary:
                screen = {'screens': [{'name': 'DPI probe', 'width': width, 'height': height,
                                       'logicalDpi': 96, 'dpr': 1.0}]}
                (Path(temporary) / 'screen.json').write_text(json.dumps(screen), encoding='utf-8')
                env = dict(os.environ)
                env.update(QT_QPA_PLATFORM='offscreen:configfile=screen.json', QT_QUICK_BACKEND='software',
                           QT_SCALE_FACTOR='1.25', SQUAD_DATA_DIR=temporary, PYTHONPATH=str(root))
                completed = subprocess.run([sys.executable, '-c', PROBE], cwd=temporary, env=env,
                                           capture_output=True, text=True, encoding='utf-8',
                                           errors='replace', timeout=60)
                self.assertEqual(completed.returncode, 0, completed.stderr[-4000:])
                line = next((item for item in completed.stdout.splitlines()
                             if item.startswith('DPI_RESULT ')), '')
                self.assertTrue(line, completed.stdout[-4000:])
                result = json.loads(line[len('DPI_RESULT '):])
                self.assertEqual(result['scale'], 1.25)
                self.assertEqual(result['size'], logical_size)
                self.assertEqual(result['saved_size'], [1200, 820])
                self.assertEqual(result['last_error'], '')
                self.assertGreaterEqual(result['chart_width'], 400)
                self.assertGreaterEqual(result['chart_height'], 300)
                for key in ('action_visible', 'action_fits', 'asr_save_fits', 'chart_fits_width',
                            'graph_fits', 'save_fits', 'popup_fits', 'wheel_scrolls'):
                    self.assertTrue(result[key], f'{key}: {result}')


if __name__ == '__main__':
    unittest.main()
