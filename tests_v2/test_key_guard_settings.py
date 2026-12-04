"""Configuration and headless QML checks, without a game or keyboard hook."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine, QQmlExpression

from squad_v2.config import DEFAULTS, OVERLAY_GUARD_KEYS, load, save, validate


class KeyGuardConfigTests(unittest.TestCase):
    def test_existing_schema7_load_keeps_original_and_adds_disabled_empty_guard(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'settings.json'
            old = copy.deepcopy(DEFAULTS)
            del old['overlay_key_guard']
            original = json.dumps(old, ensure_ascii=False)
            path.write_text(original, encoding='utf-8')
            cfg = load(path)
            self.assertEqual(cfg['schema_version'], 7)
            self.assertEqual(cfg['overlay_key_guard'], dict(enabled=False, keys=[]))
            self.assertEqual(path.read_text(encoding='utf-8'), original)
            save(cfg, path)
            self.assertEqual(load(path)['overlay_key_guard'], dict(enabled=False, keys=[]))

    def test_missing_fields_are_independent_and_enabled_without_keys_is_valid(self):
        cfg = copy.deepcopy(DEFAULTS)
        del cfg['overlay_key_guard']
        checked = validate(cfg)
        checked['overlay_key_guard']['keys'].append('M')
        self.assertEqual(DEFAULTS['overlay_key_guard']['keys'], [])
        cfg['overlay_key_guard'] = dict(enabled=True)
        self.assertEqual(validate(cfg)['overlay_key_guard'], dict(enabled=True, keys=[]))

    def test_supported_single_keys_and_eight_key_limit(self):
        for key in OVERLAY_GUARD_KEYS:
            cfg = copy.deepcopy(DEFAULTS)
            cfg['overlay_key_guard'] = dict(enabled=True, keys=[key])
            self.assertEqual(validate(cfg)['overlay_key_guard']['keys'], [key])
        cfg['overlay_key_guard']['keys'] = list(OVERLAY_GUARD_KEYS[:8])
        self.assertEqual(len(validate(cfg)['overlay_key_guard']['keys']), 8)

    def test_invalid_types_modifiers_combinations_duplicates_and_excess_are_rejected(self):
        invalid = [None, [], True, dict(enabled=1), dict(enabled='true'),
                   dict(keys='M'), dict(keys=('M',)), dict(keys=[False]),
                   dict(keys=['m']), dict(keys=['Esc']), dict(keys=['Ctrl']),
                   dict(keys=['Alt']), dict(keys=['Win']), dict(keys=['Ctrl+M']),
                   dict(keys=['Shift']), dict(keys=['F13']), dict(keys=['M', 'M']),
                   dict(keys=list(OVERLAY_GUARD_KEYS[:9])), dict(invented=True)]
        for guard in invalid:
            with self.subTest(guard=guard), self.assertRaises(ValueError):
                cfg = copy.deepcopy(DEFAULTS)
                cfg['overlay_key_guard'] = guard
                validate(cfg)


class _SettingsBridge(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.state = {}
        self.patches = []

    @Property(bool, notify=changed)
    def busy(self):
        return False

    @Property('QVariantMap', notify=changed)
    def config(self):
        return copy.deepcopy(self.cfg)

    @Property('QVariantMap', notify=changed)
    def view(self):
        return copy.deepcopy(self.state)

    @Slot('QVariant')
    def applyConfig(self, patch):
        if hasattr(patch, 'toVariant'):
            patch = patch.toVariant()
        self.patches.append(copy.deepcopy(patch))
        candidate = copy.deepcopy(self.cfg)
        candidate.update(patch)
        self.cfg = validate(candidate)
        self.changed.emit()


class KeyGuardQmlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        self.bridge = _SettingsBridge()
        self.engine = QQmlEngine()
        self.engine.rootContext().setContextProperty('bridge', self.bridge)
        self.component = QQmlComponent(self.engine)
        qml_dir = Path(__file__).resolve().parents[1] / 'squad_v2/qml'
        self.component.setData(b'import QtQuick\nKeyGuardSettings { width: 640; config: bridge.config; view: bridge.view }',
                               QUrl.fromLocalFile(str(qml_dir / 'SettingsTest.qml')))
        self.assertFalse(self.component.isError(), str(self.component.errors()))
        self.panel = self.component.create()
        self.assertIsNotNone(self.panel, str(self.component.errors()))
        self.app.processEvents()

    def tearDown(self):
        del self.panel
        del self.component
        del self.engine
        self.app.processEvents()

    def evaluate(self, expression):
        probe = QQmlExpression(self.engine.rootContext(), self.panel, expression)
        result = probe.evaluate()
        self.assertFalse(probe.hasError(), probe.error().toString())
        self.app.processEvents()
        return result

    def test_no_defaults_and_toggle_add_remove_submit_complete_guard_patch(self):
        self.assertIn('未运行', self.panel.property('statusText'))
        self.assertEqual(self.evaluate('JSON.stringify(supportedKeys)')[0], json.dumps(list(OVERLAY_GUARD_KEYS), separators=(',', ':')))
        self.evaluate("addKey('M')")
        self.assertEqual(self.bridge.patches[-1], dict(overlay_key_guard=dict(enabled=False, keys=['M'])))
        toggle = self.panel.findChild(QObject, 'keyGuardEnabled')
        from PySide6.QtCore import QMetaObject
        self.assertTrue(QMetaObject.invokeMethod(toggle, 'clicked'))
        self.app.processEvents()
        self.assertEqual(self.bridge.patches[-1], dict(overlay_key_guard=dict(enabled=True, keys=['M'])))
        count = len(self.bridge.patches)
        self.evaluate("addKey('M')")
        self.evaluate("addKey('Esc')")
        self.assertEqual(len(self.bridge.patches), count)
        self.evaluate("removeKey('M')")
        self.assertEqual(self.bridge.patches[-1], dict(overlay_key_guard=dict(enabled=True, keys=[])))
        self.assertIn('尚未绑定', self.panel.property('statusText'))

    def test_runtime_state_is_separate_from_config_and_maximum_is_enforced(self):
        self.bridge.cfg['overlay_key_guard'] = dict(enabled=True, keys=list(OVERLAY_GUARD_KEYS[:8]))
        self.bridge.changed.emit()
        self.app.processEvents()
        count = len(self.bridge.patches)
        self.evaluate("addKey('Tab')")
        self.assertEqual(len(self.bridge.patches), count)
        self.assertIn('未运行', self.panel.property('statusText'))
        for state, expected in [
                (dict(installed=True, active=False, error='', reason='等待有效画面'), '已安装'),
                (dict(installed=True, active=True, error='', blocked_count=4), '正在保护'),
                (dict(installed=False, active=False, error='测试失败'), '失败')]:
            self.bridge.state['keyGuardStatus'] = state
            self.bridge.changed.emit()
            self.app.processEvents()
            self.assertIn(expected, self.panel.property('statusText'))


if __name__ == '__main__':
    unittest.main()
