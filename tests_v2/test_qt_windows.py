import ctypes
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QObject, Property, QCoreApplication, QEvent, QMetaObject, Signal, Slot, QUrl, Qt
from PySide6.QtGui import QGuiApplication, QWindow
from PySide6.QtQml import QQmlComponent, QQmlEngine

from squad_v2.qt_preferences import DEFAULTS
from squad_v2.qt_window_tools import (configure_mini_window, verify_mini_window,
                                      HTTRANSPARENT, MA_NOACTIVATE, WM_NCHITTEST,
                                      WM_MOUSEACTIVATE, _user32)
from squad_v2 import qt_window_tools as tools


class _Bridge(QObject):
    changed = Signal()
    uiChanged = Signal()

    def __init__(self):
        super().__init__()
        self.changed.connect(lambda: self.uiChanged.emit())
        self.preferences = dict(DEFAULTS)
        self.rows = [{"seq": 1, "text": "startup", "level": "INFO"},
                     {"seq": 2, "text": "an example failure", "level": "ERROR"}]
        self.actions = []
        self.mini_ready = False
        self.view_state = {"mode": "infantry", "status": "等待有效画面", "strength": 0,
                           "channelA": "—", "channelB": "—", "phoneReady": False,
                           "running": False, "error": ""}

    @Property("QVariantMap", notify=changed)
    def ui(self):
        return dict(self.preferences)

    @Property("QVariantMap", notify=changed)
    def view(self):
        return dict(self.view_state)

    @Property("QVariantList", notify=changed)
    def logs(self):
        return list(self.rows)

    @Slot(QObject, result="QVariantMap")
    def registerMini(self, window):
        if self.mini_ready:
            return {"ready": True, "supported": True, "qt_ok": True, "native_ok": True}
        return configure_mini_window(window)

    @Slot(str, "QVariant")
    def setPreference(self, key, value):
        self.preferences[key] = value
        self.changed.emit()

    @Slot(str)
    def action(self, name):
        self.actions.append(name)


class QtWindowsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.bridge = _Bridge()
        self.engine = QQmlEngine()
        self.engine.rootContext().setContextProperty("bridge", self.bridge)
        self.created = []
        self.components = []

    def tearDown(self):
        for item in self.created:
            item.hide()
            item.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()
        self.engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def load(self, name):
        path = Path(__file__).resolve().parents[1] / "squad_v2" / "qml" / name
        component = QQmlComponent(self.engine, QUrl.fromLocalFile(str(path)))
        self.components.append(component)
        self.assertFalse(component.isError(), "\n".join(error.toString() for error in component.errors()))
        window = component.create()
        self.assertIsNotNone(window, "\n".join(error.toString() for error in component.errors()))
        QQmlEngine.setObjectOwnership(window, QQmlEngine.CppOwnership)
        self.created.append(window)
        self.app.processEvents()
        return window

    def native_only(self):
        if sys.platform != "win32" or self.app.platformName() != "windows":
            self.skipTest("Native Windows probe runs separately from headless QML checks")

    def pump(self, seconds=.05):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self.app.processEvents()
            time.sleep(.005)

    def show_no_activate(self, window, foreground):
        # The test windows themselves carry NOACTIVATE before they are shown.
        self.assertTrue(window.flags() & Qt.WindowDoesNotAcceptFocus)
        window.show()
        _user32().ShowWindow(int(window.winId()), tools.SW_SHOWNOACTIVATE)
        self.pump()
        self.assertEqual(int(_user32().GetForegroundWindow() or 0), foreground)

    def above(self, first, second):
        """Compare our two HWNDs in the native z-order without changing other windows."""
        hwnd = int(second)
        seen = set()
        while hwnd and hwnd not in seen:
            seen.add(hwnd)
            hwnd = int(_user32().GetWindow(hwnd, 3) or 0)  # GW_HWNDPREV
            if hwnd == int(first):
                return True
        return False

    def test_mini_qml_remains_hidden_by_default_and_contains_no_controls(self):
        window = self.load("MiniWindow.qml")
        self.assertFalse(window.isVisible())
        self.assertEqual(window.property("nativeReady"), sys.platform == "win32" and self.app.platformName() == "windows")
        qml = (Path(__file__).resolve().parents[1] / "squad_v2/qml/MiniWindow.qml").read_text(encoding="utf-8")
        for control in ("MouseArea", "TapHandler", "DragHandler", "Button", "requestActivate"):
            self.assertNotIn(control, qml)

    def test_mini_has_explicit_compact_style_with_event_and_strength_only(self):
        window = self.load("MiniWindow.qml")
        self.bridge.mini_ready = True
        window.setProperty("nativeReady", True)
        self.bridge.preferences["mini"] = True
        self.bridge.preferences["miniStyle"] = "compact"
        self.bridge.changed.emit()
        self.app.processEvents()
        self.assertTrue(window.property("compact"))
        self.assertLess(window.height(), 120)
        event = window.findChild(QObject, "miniCompactEvent")
        strength = window.findChild(QObject, "miniCompactStrength")
        self.assertIsNotNone(event)
        self.assertIsNotNone(strength)
        self.assertEqual(strength.property("text"), "0")
        self.bridge.view_state.update(phoneReady=False, running=True, error="")
        self.bridge.changed.emit()
        self.app.processEvents()
        self.assertTrue(window.property("warningVisible"))
        self.assertEqual(window.height(), 108)
        warning = window.findChild(QObject, "miniCompactWarning")
        self.assertTrue(warning.property("visible"))
        self.bridge.preferences["miniStyle"] = "full"
        self.bridge.changed.emit()
        self.app.processEvents()
        self.assertFalse(window.property("compact"))
        self.assertGreater(window.height(), 120)
        row = window.findChild(QObject, 'miniSuppressionStatus')
        self.assertFalse(row.property('visible'))
        self.bridge.view_state.update(currentFeedbackEvent='bleeding', currentFeedbackLabel='流血',
                                      suppression={'state': 'present'})
        self.bridge.changed.emit()
        self.app.processEvents()
        self.assertTrue(row.property('visible'))
        self.assertEqual(row.property('text'), '识别 · 受压制（BETA）')
        self.assertEqual(event.property('text'), '流血')
        self.bridge.view_state.update(currentFeedbackEvent='bleeding_suppression', currentFeedbackLabel='流血 + 压制（BETA）')
        self.bridge.changed.emit()
        self.app.processEvents()
        self.assertEqual(row.property('text'), '当前反馈 · 流血 + 压制（BETA）')
        self.assertEqual(event.property('text'), '流血 + 压制（BETA）')

    @unittest.skipUnless(sys.platform == "win32", "Windows native flags")
    def test_show_update_hide_preserves_foreground_and_native_hit_testing(self):
        if self.app.platformName() != "windows":self.skipTest('Native Windows probe runs separately from headless QML checks')
        window = self.load("MiniWindow.qml")
        api = _user32()
        api.SendMessageW.argtypes = (ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t)
        api.SendMessageW.restype = ctypes.c_ssize_t
        foreground = int(api.GetForegroundWindow() or 0)
        self.bridge.preferences["mini"] = True
        self.bridge.changed.emit()
        self.app.processEvents()
        self.assertTrue(window.isVisible())
        self.assertEqual(int(api.GetForegroundWindow() or 0), foreground)
        report = verify_mini_window(window)
        self.assertTrue(report["ready"], report)
        for key in ("topmost", "frameless", "independent", "capture_excluded"):
            self.assertTrue(report[key], report)
        self.assertEqual(report["native_owner"], 0)
        self.assertEqual(report["capture_affinity"], tools.WDA_EXCLUDEFROMCAPTURE)
        self.assertFalse(window.isActive())
        self.assertEqual(api.SendMessageW(window.winId(), WM_NCHITTEST, 0, 0), HTTRANSPARENT)
        self.assertEqual(api.SendMessageW(window.winId(), WM_MOUSEACTIVATE, 0, 0), MA_NOACTIVATE)
        window.setProperty("miniCorner", "bottom-left")
        configure_mini_window(window)
        self.app.processEvents()
        self.assertEqual(int(api.GetForegroundWindow() or 0), foreground)
        self.assertTrue(verify_mini_window(window)["ready"])
        self.bridge.preferences["mini"] = False
        self.bridge.changed.emit()
        self.app.processEvents()
        self.assertFalse(window.isVisible())
        self.assertEqual(int(api.GetForegroundWindow() or 0), foreground)

    def test_nested_mini_is_unowned_and_survives_main_hide_minimize_restore(self):
        self.native_only()
        foreground = int(_user32().GetForegroundWindow() or 0)
        folder = Path(__file__).resolve().parents[1] / "squad_v2/qml"
        component = QQmlComponent(self.engine)
        self.components.append(component)
        component.setData(('import QtQuick\nimport "' + folder.as_uri() + '" as Product\n'
                           'Window { width:400; height:250; visible:false; '
                           'flags:Qt.Window | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus; '
                           'Product.MiniWindow { objectName:"nestedMini" } }').encode(), QUrl())
        self.assertFalse(component.isError(), [error.toString() for error in component.errors()])
        main = component.create()
        self.assertIsNotNone(main)
        self.created.append(main)
        mini = main.findChild(QObject, "nestedMini")
        self.assertIsNotNone(mini)
        self.bridge.preferences["mini"] = True
        self.bridge.changed.emit()
        self.show_no_activate(main, foreground)
        for change in (main.hide, main.showMinimized, main.showNormal):
            change()
            self.pump()
            report = verify_mini_window(mini)
            self.assertTrue(report["ready"], report)
            self.assertTrue(report["native_visible"], report)
            self.assertTrue(report["independent"], report)
            self.assertIsNone(mini.transientParent())
            self.assertEqual(int(_user32().GetForegroundWindow() or 0), foreground)

    def test_native_maintenance_restores_topmost_after_own_window_covers_it(self):
        self.native_only()
        mini = self.load("MiniWindow.qml")
        foreground = int(_user32().GetForegroundWindow() or 0)
        self.bridge.preferences["mini"] = True
        self.bridge.changed.emit()
        self.pump()
        guard = mini._squad_mini_guard
        self.assertTrue(guard.maintenance.isActive())
        cover = QWindow()
        cover.setFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        cover.setGeometry(mini.geometry())
        self.created.append(cover)
        self.show_no_activate(cover, foreground)
        tools._place_topmost(int(cover.winId()))
        self.assertTrue(self.above(cover.winId(), mini.winId()))
        self.pump(tools.TOPMOST_INTERVAL_MS / 1000 + .3)
        self.assertTrue(self.above(mini.winId(), cover.winId()))
        self.assertEqual(int(_user32().GetForegroundWindow() or 0), foreground)
        # Also recover an accidentally removed native TOPMOST bit.
        api = _user32()
        self.assertTrue(api.SetWindowPos(mini.winId(), ctypes.c_void_p(-2), 0, 0, 0, 0,
                                        tools.SWP_NOSIZE | tools.SWP_NOMOVE | tools.SWP_NOACTIVATE | tools.SWP_NOOWNERZORDER))
        self.assertFalse(verify_mini_window(mini)["ready"])
        self.pump(tools.TOPMOST_INTERVAL_MS / 1000 + .3)
        self.assertTrue(verify_mini_window(mini)["ready"])
        self.assertEqual(int(api.GetForegroundWindow() or 0), foreground)
        mini.hide()
        self.assertFalse(guard.maintenance.isActive())
        guard.stop()
        self.assertFalse(guard.sync_timer.isActive())
        self.assertEqual(guard.hwnd, 0)

    def test_native_verifier_rejects_frame_owner_and_capture_affinity_loss(self):
        self.native_only()
        mini = self.load("MiniWindow.qml")
        hwnd = int(mini.winId())
        tools._set_window_long(hwnd, tools.GWL_STYLE,
                               tools._get_window_long(hwnd, tools.GWL_STYLE) | tools.WS_CAPTION | tools.WS_THICKFRAME)
        report = verify_mini_window(mini)
        self.assertFalse(report["ready"], report)
        self.assertFalse(report["frameless"], report)
        self.assertTrue(configure_mini_window(mini)["ready"])
        owner = QWindow()
        owner.setFlags(Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.created.append(owner)
        tools._set_window_long(hwnd, tools.GWLP_HWNDPARENT, int(owner.winId()))
        report = verify_mini_window(mini)
        self.assertFalse(report["ready"], report)
        self.assertFalse(report["independent"], report)
        self.assertTrue(configure_mini_window(mini)["ready"])
        self.bridge.preferences["mini"] = True
        self.bridge.changed.emit()
        self.pump()
        self.assertTrue(_user32().SetWindowDisplayAffinity(hwnd, 0))
        self.assertFalse(verify_mini_window(mini)["ready"])
        mini._squad_mini_guard._maintain_topmost()
        self.assertFalse(mini.isVisible())
        self.assertFalse(mini.property("nativeReady"))
        self.assertFalse(mini._squad_mini_guard.maintenance.isActive())

    def test_capture_affinity_failure_is_reported_and_keeps_overlay_hidden(self):
        self.native_only()
        mini = self.load("MiniWindow.qml")
        with patch.object(tools, "_exclude_from_capture", side_effect=OSError("affinity denied test")):
            result = configure_mini_window(mini)
        self.assertFalse(result["ready"])
        self.assertIn("affinity denied test", result["error"])
        self.assertFalse(mini.isVisible())

    def test_log_window_has_selectable_text_and_error_navigation(self):
        window = self.load("LogWindow.qml")
        self.assertFalse(window.isVisible())
        self.assertTrue(window.property("following"))
        self.assertFalse(bool(window.flags() & __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.WindowStaysOnTopHint))
        self.assertTrue(QMetaObject.invokeMethod(window, "locateError"))
        self.assertFalse(window.property("following"))
        text = window.findChild(QObject, "logText")
        self.assertIn("an example failure", text.property("selectedText"))
        self.assertTrue(text.property("readOnly"))
        self.assertTrue(text.property("selectByMouse"))


if __name__ == "__main__":
    unittest.main()
