"""Output-only native mini window. Never requests activation or injects input."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import sys
import weakref

from PySide6.QtCore import QAbstractNativeEventFilter, QEvent, QObject, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication, QPlatformSurfaceEvent, QWindow


WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
REQUIRED_EX_STYLE = (WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
                     | WS_EX_TOOLWINDOW | WS_EX_TOPMOST)
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_CHILD = 0x40000000
WM_NCHITTEST = 0x0084
WM_MOUSEACTIVATE = 0x0021
HTTRANSPARENT = -1
MA_NOACTIVATE = 3
GWL_EXSTYLE = -20
GWL_STYLE = -16
GWLP_HWNDPARENT = -8
GW_OWNER = 4
SW_SHOWNOACTIVATE = 4
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_NOOWNERZORDER = 0x0200
TOPMOST_INTERVAL_MS = 750
WDA_EXCLUDEFROMCAPTURE = 0x00000011
_REQUIRED_QT_FLAGS = (Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                      | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
_USER32 = None


def _user32():
    global _USER32
    if _USER32 is None:
        api = ctypes.WinDLL("user32", use_last_error=True)
        long_ptr = ctypes.c_ssize_t
        api.GetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int)
        api.GetWindowLongPtrW.restype = long_ptr
        api.SetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int, long_ptr)
        api.SetWindowLongPtrW.restype = long_ptr
        api.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, wintypes.UINT)
        api.SetWindowPos.restype = wintypes.BOOL
        api.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
        api.ShowWindow.restype = wintypes.BOOL
        api.GetForegroundWindow.argtypes = ()
        api.GetForegroundWindow.restype = wintypes.HWND
        api.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
        api.GetWindow.restype = wintypes.HWND
        api.IsWindowVisible.argtypes = (wintypes.HWND,)
        api.IsWindowVisible.restype = wintypes.BOOL
        api.SetWindowDisplayAffinity.argtypes = (wintypes.HWND, wintypes.DWORD)
        api.SetWindowDisplayAffinity.restype = wintypes.BOOL
        api.GetWindowDisplayAffinity.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        api.GetWindowDisplayAffinity.restype = wintypes.BOOL
        _USER32 = api
    return _USER32


def _native_supported():
    app = QGuiApplication.instance()
    return sys.platform == "win32" and app is not None and app.platformName() == "windows"


def _get_window_long(hwnd, index):
    ctypes.set_last_error(0)
    result = _user32().GetWindowLongPtrW(hwnd, index)
    if not result and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())
    return int(result)


def _get_ex_style(hwnd):
    return _get_window_long(hwnd, GWL_EXSTYLE)


def _set_window_long(hwnd, index, value):
    ctypes.set_last_error(0)
    result = _user32().SetWindowLongPtrW(hwnd, index, value)
    if not result and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())


def _place_topmost(hwnd, *, frame_changed=False):
    # Only this overlay HWND is changed; never activate it or reorder its owner.
    flags = SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_NOOWNERZORDER
    if frame_changed:
        flags |= SWP_FRAMECHANGED
    if not _user32().SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, flags):
        raise ctypes.WinError(ctypes.get_last_error())


def _capture_affinity(hwnd):
    affinity = wintypes.DWORD()
    if not _user32().GetWindowDisplayAffinity(hwnd, ctypes.byref(affinity)):
        raise OSError("GetWindowDisplayAffinity: " + str(ctypes.WinError(ctypes.get_last_error())))
    return int(affinity.value)


def _exclude_from_capture(hwnd):
    if not _user32().SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE):
        raise OSError("SetWindowDisplayAffinity: " + str(ctypes.WinError(ctypes.get_last_error())))
    if _capture_affinity(hwnd) != WDA_EXCLUDEFROMCAPTURE:
        raise OSError("悬浮窗采集排除标记回读不一致，已保持关闭")


class _InputTransparentFilter(QAbstractNativeEventFilter):
    """Defence in depth for Qt/Win32 hit testing; owns no global input hooks."""
    def __init__(self):
        super().__init__()
        self.windows = {}

    def register(self, hwnd, window):
        self.windows[int(hwnd)] = weakref.ref(window)

    def unregister(self, hwnd):
        self.windows.pop(int(hwnd), None)

    def nativeEventFilter(self, event_type, message):
        if sys.platform != "win32":
            return False, 0
        msg = wintypes.MSG.from_address(int(message))
        ref = self.windows.get(int(msg.hWnd or 0))
        if ref is not None:
            if ref() is None:
                self.unregister(msg.hWnd)
            elif msg.message == WM_NCHITTEST:
                return True, HTTRANSPARENT
            elif msg.message == WM_MOUSEACTIVATE:
                return True, MA_NOACTIVATE
        return False, 0


def _native_filter():
    app = QGuiApplication.instance()
    if app is None:
        raise RuntimeError("迷你窗需要已创建的Qt应用")
    native_filter = getattr(app, "_squad_input_transparent_filter", None)
    if native_filter is None:
        native_filter = _InputTransparentFilter()
        app.installNativeEventFilter(native_filter)
        app._squad_input_transparent_filter = native_filter
    return native_filter


def position_mini_window(window: QWindow):
    """Use QScreen logical available geometry, including negative desktop origins."""
    screens = QGuiApplication.screens()
    if not screens:
        return
    raw_monitor = window.property("miniMonitor")
    monitor = int(raw_monitor) if isinstance(raw_monitor, (int, float)) else 0
    screen = screens[monitor] if 0 <= monitor < len(screens) else screens[0]
    if window.screen() != screen:
        window.setScreen(screen)
    area = screen.availableGeometry()
    margin = 18
    corner = window.property("miniCorner") or "top-right"
    right = "right" in corner
    bottom = "bottom" in corner
    x = area.x() + (max(0, area.width() - window.width() - margin) if right else margin)
    y = area.y() + (max(0, area.height() - window.height() - margin) if bottom else margin)
    window.setPosition(x, y)


def verify_mini_window(window: QWindow) -> dict:
    """Inspect effective flags. This is not a claim of real-game compatibility."""
    flags = window.flags()
    expected = int(_REQUIRED_QT_FLAGS)
    qt_ok = ((int(flags) & ~int(Qt.WindowType_Mask)) & (expected & ~int(Qt.WindowType_Mask))
             == expected & ~int(Qt.WindowType_Mask)) and window.type() == Qt.Tool
    report = {"supported": _native_supported(), "qt_flags": int(flags),
              "qt_ok": bool(qt_ok), "native_ok": False, "ready": False,
              "native_ex_style": None, "hit_test_guard": False,
              "native_style": None, "native_owner": None, "topmost": False,
              "frameless": False, "independent": False,
              "capture_affinity": None, "capture_excluded": False,
              "qt_transient": window.transientParent() is not None,
              "visible": window.isVisible(), "active": window.isActive()}
    if report["supported"]:
        hwnd = int(window.winId())
        style = _get_ex_style(hwnd)
        normal_style = _get_window_long(hwnd, GWL_STYLE)
        owner = int(_user32().GetWindow(hwnd, GW_OWNER) or 0)
        frameless = not bool(normal_style & (WS_CAPTION | WS_THICKFRAME | WS_CHILD))
        independent = owner == 0 and window.transientParent() is None
        affinity = _capture_affinity(hwnd)
        guard = getattr(window, "_squad_mini_guard", None)
        native_filter = getattr(QGuiApplication.instance(), "_squad_input_transparent_filter", None)
        registered = native_filter is not None and hwnd in native_filter.windows and guard is not None
        report.update(hwnd=hwnd, native_ex_style=style, native_style=normal_style,
                      native_owner=owner, topmost=bool(style & WS_EX_TOPMOST),
                      frameless=frameless, independent=independent,
                      capture_affinity=affinity, capture_excluded=affinity == WDA_EXCLUDEFROMCAPTURE,
                      native_visible=bool(_user32().IsWindowVisible(hwnd)),
                      native_ok=((style & REQUIRED_EX_STYLE) == REQUIRED_EX_STYLE
                                 and not (style & WS_EX_APPWINDOW) and frameless and independent
                                 and affinity == WDA_EXCLUDEFROMCAPTURE),
                      hit_test_guard=registered,
                      maintenance_active=bool(guard and guard.maintenance.isActive()),
                      maintenance_interval_ms=TOPMOST_INTERVAL_MS)
    report["ready"] = report["supported"] and report["qt_ok"] and report["native_ok"] and report["hit_test_guard"]
    return report


class _MiniWindowGuard(QObject):
    failed = Signal(str)
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.hwnd = 0
        self.pending = False
        self.applying = False
        self.last_report = {}
        self.stopping = False
        self.maintenance = QTimer(self)
        self.maintenance.setInterval(TOPMOST_INTERVAL_MS)
        self.maintenance.setTimerType(Qt.CoarseTimer)
        self.maintenance.timeout.connect(self._maintain_topmost)
        self.sync_timer = QTimer(self)
        self.sync_timer.setSingleShot(True)
        self.sync_timer.timeout.connect(self._queued_sync)
        window.installEventFilter(self)
        window.screenChanged.connect(self._queue_sync)
        window.widthChanged.connect(self._queue_sync)
        window.heightChanged.connect(self._queue_sync)
        window.transientParentChanged.connect(self._queue_sync)
        window.visibleChanged.connect(self._visibility_changed)
        window.destroyed.connect(self._unregister)
        app = QGuiApplication.instance()
        app.aboutToQuit.connect(self.stop)
        app.screenAdded.connect(self._screen_added)
        app.screenRemoved.connect(self._queue_sync)
        for screen in app.screens():
            self._connect_screen(screen)

    def _connect_screen(self, screen):
        screen.availableGeometryChanged.connect(self._queue_sync)
        screen.logicalDotsPerInchChanged.connect(self._queue_sync)

    def _screen_added(self, screen):
        self._connect_screen(screen)
        self._queue_sync()

    def _unregister(self, *_):
        self.maintenance.stop()
        if self.hwnd and _native_supported():
            native_filter = getattr(QGuiApplication.instance(), "_squad_input_transparent_filter", None)
            if native_filter is not None:
                native_filter.unregister(self.hwnd)
        self.hwnd = 0

    def stop(self):
        self.stopping = True
        self.sync_timer.stop()
        self.pending = False
        self._unregister()

    def _visibility_changed(self, visible):
        if visible:
            self._queue_sync()
        else:
            self.maintenance.stop()

    def _fail_closed(self, error=None):
        self.maintenance.stop()
        message = str(error) if error else "悬浮窗原生检查失败，已保持关闭"
        self.last_report = dict(self.last_report, ready=False, error=message)
        logging.warning("Mini window disabled: %s", message)
        self.window.setProperty("nativeReady", False)
        self.window.hide()
        self.failed.emit(message)

    def _maintain_topmost(self):
        if self.stopping or not self.window.isVisible() or not _native_supported():
            self.maintenance.stop()
            return
        try:
            if self.hwnd != int(self.window.winId()):
                self.sync()
                return
            _place_topmost(self.hwnd)
            self.last_report = verify_mini_window(self.window)
            if not self.last_report["ready"]:
                self._fail_closed()
        except (OSError, RuntimeError) as exc:
            self._fail_closed(exc)

    def _queue_sync(self, *_):
        if not self.stopping and not self.pending and not self.applying:
            self.pending = True
            self.sync_timer.start(0)

    def _queued_sync(self):
        self.pending = False
        if self.stopping:
            return
        try:
            self.sync()
        except RuntimeError:
            # QObject may already be destroyed while a DPI update was queued.
            return
        except OSError as exc:
            self._fail_closed(exc)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.PlatformSurface:
            if event.surfaceEventType() == QPlatformSurfaceEvent.SurfaceAboutToBeDestroyed:
                self._unregister()
            else:
                self._queue_sync()
        elif event.type() in (QEvent.Show, QEvent.WinIdChange, QEvent.ScreenChangeInternal,
                              QEvent.DevicePixelRatioChange):
            self._queue_sync()
        return False

    def sync(self):
        if self.applying:
            return self.last_report
        if self.stopping:
            return dict(self.last_report, ready=False)
        self.applying = True
        try:
            window = self.window
            visible = window.isVisible()
            if window.transientParent() is not None:
                window.setTransientParent(None)
            flags = (window.flags() & ~Qt.WindowType_Mask) | _REQUIRED_QT_FLAGS
            if window.flags() != flags:
                window.setFlags(flags)
            if _native_supported():
                api = _user32()
                hwnd = int(window.winId())
                if self.hwnd != hwnd:
                    self._unregister()
                    self.hwnd = hwnd
                _native_filter().register(hwnd, window)
                # HWND_TOPMOST sets TOPMOST; input/visibility flags are applied separately.
                style = (_get_ex_style(hwnd) | (REQUIRED_EX_STYLE & ~WS_EX_TOPMOST)) & ~WS_EX_APPWINDOW
                _set_window_long(hwnd, GWL_EXSTYLE, style)
                _set_window_long(hwnd, GWL_STYLE,
                                 _get_window_long(hwnd, GWL_STYLE) & ~(WS_CAPTION | WS_THICKFRAME))
                if api.GetWindow(hwnd, GW_OWNER):
                    _set_window_long(hwnd, GWLP_HWNDPARENT, 0)
                _place_topmost(hwnd, frame_changed=True)
                _exclude_from_capture(hwnd)
                # No SetForegroundWindow, SetActiveWindow, raise, or requestActivate.
                if visible:
                    api.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
            position_mini_window(window)
            self.last_report = verify_mini_window(window)
            if not self.last_report["ready"]:
                self._fail_closed()
            elif window.isVisible():
                self.maintenance.start()
            return dict(self.last_report)
        finally:
            self.applying = False


def configure_mini_window(window: QWindow) -> dict:
    """Apply and retain output-only flags through show, screen and DPI changes."""
    if not isinstance(window, QWindow):
        raise TypeError("迷你窗必须为QWindow")
    guard = getattr(window, "_squad_mini_guard", None)
    if guard is None:
        guard = _MiniWindowGuard(window)
        window._squad_mini_guard = guard
    try:
        return guard.sync()
    except OSError as exc:
        guard._fail_closed(exc)
        return {"supported": _native_supported(), "qt_ok": False, "native_ok": False,
                "ready": False, "error": str(exc)}
