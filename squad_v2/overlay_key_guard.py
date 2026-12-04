"""Fail-open foreground keyboard guard. Import and construction install no hooks.

Only externally validated target identities are accepted. The hook is best effort;
games consuming Raw Input need separate real-game verification.
"""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
import itertools
import math
import os
import threading
import time


KEY_NAME_TO_VK = {**{chr(v): v for v in range(65, 91)},
                  **{str(v): 48 + v for v in range(10)},
                  **{f'F{i}': 111 + i for i in range(1, 13)},
                  'Tab': 9, 'CapsLock': 20, 'Space': 32, 'Backspace': 8,
                  'Insert': 45, 'Delete': 46, 'Home': 36, 'End': 35,
                  'PageUp': 33, 'PageDown': 34, 'Up': 38, 'Down': 40,
                  'Left': 37, 'Right': 39}
SUPPORTED_KEY_NAMES = tuple(KEY_NAME_TO_VK)
MAX_KEYS = 8
_MODIFIERS = frozenset((16, 17, 18, 91, 92, 160, 161, 162, 163, 164, 165))
_SYSTEM_MODIFIERS = _MODIFIERS
_REASONS = {
    'disabled': '按键屏蔽已关闭', 'cleared': '按键已全部放行',
    'updating': '正在核对按键屏蔽条件', 'closed': '按键屏蔽已退出',
    'not_allowed': '当前状态不允许屏蔽，按键全部放行',
    'invalid_config': '按键配置无效，按键全部放行',
    'no_keys': '尚未选择屏蔽按键', 'receive_only': '纯接收模式，按键全部放行',
    'not_running': '识别未运行，按键全部放行',
    'state_error': '识别出现错误，按键全部放行',
    'invalid_target': '未确认目标窗口，按键全部放行',
    'invalid_identity': '画面来源无效，按键全部放行',
    'retired_identity': '旧画面来源或代次，按键全部放行',
    'invalid_or_retired_identity': '画面来源或代次已失效，按键全部放行',
    'observation_mismatch': '识别结果与当前画面不一致，按键全部放行',
    'stale_frame': '画面已停更或过期，按键全部放行',
    'old_frame': '收到较旧画面，按键全部放行',
    'no_condition': '当前未确认流血或濒死',
    'ready': '仅在目标游戏前台屏蔽所选按键',
    'invalid_snapshot': '当前状态无效，按键全部放行',
    'hook_error': '键盘监听失败，按键全部放行；请关闭再开启或更改按键后重试',
    'not_foreground': '目标游戏不在前台，按键全部放行',
    'target_unavailable': '无法核对前台窗口，按键全部放行',
    'close_timeout': '键盘监听线程尚未退出，按键已全部放行',
}


def normalize_keys(value):
    """Validate canonical single-key names; no defaults or inferred bindings."""
    if not isinstance(value, list) or len(value) > MAX_KEYS:
        raise ValueError('keys must be a list of at most eight canonical key names')
    if any(not isinstance(k, str) or k not in KEY_NAME_TO_VK for k in value):
        raise ValueError('unsupported key name')
    if len(set(value)) != len(value):
        raise ValueError('duplicate key name')
    return tuple(value)


@dataclass(frozen=True)
class _Lease:
    hwnd: int
    pid: int
    generation: int
    source: str
    timestamp: float
    expires: float
    keys: frozenset
    revision: int


class _WindowsHook:
    """Win32 declarations are local to an explicitly started worker."""
    def __init__(self):
        if os.name != 'nt':
            raise OSError('keyboard guard requires Windows')
        self.user = C.WinDLL('user32', use_last_error=True)
        self.kernel = C.WinDLL('kernel32', use_last_error=True)
        # LRESULT, WPARAM and LPARAM must remain pointer-sized on x64.
        self.proc_type = C.WINFUNCTYPE(C.c_ssize_t, C.c_int, C.c_size_t, C.c_ssize_t)
        self.user.SetWindowsHookExW.argtypes = [C.c_int, self.proc_type, W.HINSTANCE, W.DWORD]
        self.user.SetWindowsHookExW.restype = W.HANDLE
        self.user.UnhookWindowsHookEx.argtypes = [W.HANDLE]
        self.user.UnhookWindowsHookEx.restype = W.BOOL
        self.user.CallNextHookEx.argtypes = [W.HANDLE, C.c_int, C.c_size_t, C.c_ssize_t]
        self.user.CallNextHookEx.restype = C.c_ssize_t
        self.user.GetForegroundWindow.argtypes = []
        self.user.GetForegroundWindow.restype = W.HWND
        self.user.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
        self.user.GetWindowThreadProcessId.restype = W.DWORD
        self.user.GetAsyncKeyState.argtypes = [C.c_int]
        self.user.GetAsyncKeyState.restype = C.c_short
        self.user.PeekMessageW.argtypes = [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT]
        self.user.PeekMessageW.restype = W.BOOL
        self.user.GetMessageW.argtypes = [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT]
        self.user.GetMessageW.restype = W.BOOL
        self.user.TranslateMessage.argtypes = [C.POINTER(W.MSG)]
        self.user.DispatchMessageW.argtypes = [C.POINTER(W.MSG)]
        self.user.DispatchMessageW.restype = C.c_ssize_t
        self.user.PostThreadMessageW.argtypes = [W.DWORD, W.UINT, C.c_size_t, C.c_ssize_t]
        self.user.PostThreadMessageW.restype = W.BOOL
        self.kernel.GetCurrentThreadId.argtypes = []
        self.kernel.GetCurrentThreadId.restype = W.DWORD
        self.kernel.GetModuleHandleW.argtypes = [W.LPCWSTR]
        self.kernel.GetModuleHandleW.restype = W.HMODULE

    def foreground(self):
        hwnd = int(self.user.GetForegroundWindow() or 0)
        pid = W.DWORD()
        if hwnd:
            self.user.GetWindowThreadProcessId(hwnd, C.byref(pid))
        return hwnd, pid.value

    def modifiers(self):
        return any(self.user.GetAsyncKeyState(v) & 0x8000 for v in _SYSTEM_MODIFIERS)

    def held_keys(self):
        return {v for v in KEY_NAME_TO_VK.values() if self.user.GetAsyncKeyState(v) & 0x8000}

    def prepare(self):
        msg = W.MSG()
        self.user.PeekMessageW(C.byref(msg), None, 0, 0, 0)
        return self.kernel.GetCurrentThreadId()

    def install(self, handler):
        class Keyboard(C.Structure):
            _fields_ = [('vkCode', W.DWORD), ('scanCode', W.DWORD),
                        ('flags', W.DWORD), ('time', W.DWORD), ('dwExtraInfo', C.c_size_t)]

        @self.proc_type
        def callback(code, message, data):
            # Negative nCode must bypass all inspection; never let Python errors
            # escape the C callback or accidentally suppress a keyboard event.
            if code >= 0 and message in (0x100, 0x101, 0x104, 0x105):
                try:
                    event = C.cast(data, C.POINTER(Keyboard)).contents
                    if handler(event.vkCode, message in (0x100, 0x104), event.flags):
                        return 1
                except Exception:
                    pass
            return self.user.CallNextHookEx(None, code, message, data)

        self.callback = callback  # Keep the callback alive until after unhook.
        handle = self.user.SetWindowsHookExW(13, callback, self.kernel.GetModuleHandleW(None), 0)
        if not handle:
            raise C.WinError(C.get_last_error())
        return handle

    def pump(self, stop):
        msg = W.MSG()
        while not stop.is_set():
            result = self.user.GetMessageW(C.byref(msg), None, 0, 0)
            if result == -1:
                raise C.WinError(C.get_last_error())
            if result == 0:
                break
            self.user.TranslateMessage(C.byref(msg))
            self.user.DispatchMessageW(C.byref(msg))

    def wake(self, thread_id):
        if thread_id:
            self.user.PostThreadMessageW(thread_id, 0x12, 0, 0)

    def uninstall(self, handle):
        if not self.user.UnhookWindowsHookEx(handle):
            raise C.WinError(C.get_last_error())


class OverlayKeyGuard:
    def __init__(self, *, _clock=time.monotonic, _backend_factory=_WindowsHook):
        self._clock = _clock
        self._backend_factory = _backend_factory
        self._lease = None
        self._reason = 'disabled'
        self._error = ''
        self._installed = False
        self._blocked_count = 0
        self._closed = False
        self._thread = None
        self._backend = None
        self._thread_id = None
        self._stop = threading.Event()
        self._control = threading.RLock()  # Never acquired by the hook callback.
        self._pressed = {}
        self._modifiers = set()
        self._identity = None
        self._retired = set()
        self._latest_stamp = None
        self._minimum_generation = -1
        self._revocations = itertools.count()
        self._revoke_version = next(self._revocations)
        self._failed_keys = None

    def clear(self, reason=''):
        # The immutable lease also carries this version. Even an in-flight update
        # publishing after clear cannot make its old lease effective again.
        self._revoke_version = next(self._revocations)
        self._lease = None
        self._reason = reason or 'cleared'

    def _observe_identity(self, state):
        gen, source = state.get('generation'), state.get('source')
        if type(gen) is not int or gen < 0:
            return False
        if gen < self._minimum_generation:
            return False
        self._minimum_generation = gen
        if not isinstance(source, str) or not source:
            return False
        identity = gen, source
        if identity in self._retired:
            return False
        if self._identity != identity:
            if self._identity is not None:
                self._retired.add(self._identity)
            self._identity = identity
            self._latest_stamp = None
        return True

    def _candidate(self, cfg, state, target, allow, revision):
        if not allow:
            return None, 'not_allowed'
        setting = cfg.get('overlay_key_guard', {})
        if not isinstance(setting, dict) or type(setting.get('enabled')) is not bool:
            return None, 'invalid_config'
        if not setting['enabled']:
            return None, 'disabled'
        keys = normalize_keys(setting.get('keys'))
        if not keys:
            return None, 'no_keys'
        if cfg.get('operation_mode') == 'vehicle' and cfg.get('vehicle_role') == 'gunner' and cfg.get('gunner_receive_only'):
            return None, 'receive_only'
        if state.get('running') is not True or state.get('desired_running') is not True:
            return None, 'not_running'
        if state.get('error'):
            return None, 'state_error'
        if not isinstance(target, dict) or any(type(target.get(k)) is not int or target[k] <= 0 for k in ('hwnd', 'pid')):
            return None, 'invalid_target'
        gen, source = state.get('generation'), state.get('source')
        if type(gen) is not int or gen < 0 or not isinstance(source, str) or not source:
            return None, 'invalid_identity'
        if not self._observe_identity(state):
            return None, 'retired_identity'
        observed = state.get('observations')
        if not isinstance(observed, dict) or observed.get('generation') != gen or observed.get('source') != source:
            return None, 'observation_mismatch'
        stamp = observed.get('timestamp')
        now = self._clock()
        if type(stamp) not in (int, float) or not math.isfinite(stamp) or not 0 <= now - stamp <= 1:
            return None, 'stale_frame'
        if self._latest_stamp is not None and stamp < self._latest_stamp:
            return None, 'old_frame'
        self._latest_stamp = stamp
        classes = observed.get('classes')
        if not isinstance(classes, (list, tuple, set, frozenset)) or not any(v in ('bleeding', 'incap') for v in classes):
            return None, 'no_condition'
        return _Lease(target['hwnd'], target['pid'], gen, source, stamp, stamp + 1,
                      frozenset(KEY_NAME_TO_VK[k] for k in keys), revision), 'ready'

    def update(self, cfg, state, target, allow=True):
        revision = self._revoke_version
        with self._control:
            if revision != self._revoke_version:
                return
            self._lease = None
            self._reason = 'updating'
            if self._closed:
                self._reason = 'closed'
                return
            try:
                setting = cfg.get('overlay_key_guard', {})
                if not isinstance(setting, dict) or type(setting.get('enabled')) is not bool:
                    self._reason = 'invalid_config'
                    self._request_stop_locked()
                    return
                if not setting['enabled']:
                    self._failed_keys = None
                    self._error = ''
                    self._reason = 'disabled'
                    self._request_stop_locked()
                    return
                keys = frozenset(KEY_NAME_TO_VK[k] for k in normalize_keys(setting.get('keys')))
                if self._failed_keys is not None and self._failed_keys != keys:
                    self._failed_keys = None
                    self._error = ''
                if not keys or (cfg.get('operation_mode') == 'vehicle' and cfg.get('vehicle_role') == 'gunner' and cfg.get('gunner_receive_only')):
                    self._reason = 'no_keys' if not keys else 'receive_only'
                    self._request_stop_locked()
                    return
                if self._failed_keys == keys:
                    self._reason = 'hook_error'
                    return
                # A paused/new generation also revokes older running snapshots.
                if not self._observe_identity(state):
                    self._reason = 'invalid_or_retired_identity'
                    return
                lease, reason = self._candidate(cfg, state, target, allow, revision)
                if revision != self._revoke_version:
                    return
                self._reason = reason
                if lease is None:
                    return
                self._error = ''
                self._lease = lease
                if self._thread is None or not self._thread.is_alive():
                    self._stop = threading.Event()
                    self._start_locked()
            except Exception as exc:
                self.clear('invalid_snapshot')
                self._error = str(exc)
                self._request_stop_locked()

    def _request_stop_locked(self):
        """Request asynchronous unhook; update never joins the worker."""
        self._stop.set()
        if self._backend is not None:
            try:
                self._backend.wake(self._thread_id)
            except Exception as exc:
                self._error = str(exc)

    def _start_locked(self):
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop, self._lease.keys),
                                        name='OverlayKeyGuard', daemon=True)
        self._thread.start()

    def _eligible(self, lease, foreground, now):
        return (lease is not None and self._lease is lease and not self._closed
                and lease.revision == self._revoke_version
                and 0 <= now - lease.timestamp <= 1 and now <= lease.expires
                and foreground == (lease.hwnd, lease.pid))

    def _decide(self, vk, down, flags, foreground, modifiers, now):
        """Hook-thread-only decision and pair bookkeeping; no locks or I/O."""
        if vk in _MODIFIERS:
            if down:
                self._modifiers.add(vk)
            else:
                self._modifiers.discard(vk)
            return False
        lease = self._lease
        eligible = (vk != 27 and not flags & (0x10 | 0x20)
                    and not modifiers and not self._modifiers.intersection(_SYSTEM_MODIFIERS)
                    and self._eligible(lease, foreground, now) and vk in lease.keys)
        prior = self._pressed.get(vk)
        if down:
            # A key whose original down passed must always complete its pair.
            blocked = bool(eligible and prior is not False)
            self._pressed[vk] = blocked
        else:
            self._pressed.pop(vk, None)
            blocked = bool(eligible and prior is True)
        if blocked:
            if self._lease is not lease or lease.revision != self._revoke_version:
                if down:
                    self._pressed[vk] = False
                return False
            self._blocked_count += 1
        return blocked

    def _on_key(self, vk, down, flags):
        try:
            backend = self._backend
            return self._decide(vk, down, flags, backend.foreground(), backend.modifiers(), self._clock())
        except Exception:
            # Remember pass-through so its subsequent keyup is never swallowed.
            if down:
                self._pressed[vk] = False
            else:
                self._pressed.pop(vk, None)
            return False

    def _run(self, stop, attempted_keys):
        handle = None
        backend = None
        try:
            backend = self._backend_factory()
            tid = backend.prepare()
            with self._control:
                if self._closed or stop.is_set() or self._lease is None or self._lease.revision != self._revoke_version:
                    return
                self._backend = backend
                self._thread_id = tid
                self._pressed = {v: False for v in backend.held_keys()}
                self._modifiers = set()
                handle = backend.install(self._on_key)
                self._installed = True
            backend.pump(stop)
            if not stop.is_set():
                raise RuntimeError('键盘消息循环意外退出')
        except Exception as exc:
            with self._control:
                self._failed_keys = attempted_keys
                self._error = str(exc)
                if self._lease is None or self._lease.keys == attempted_keys:
                    self.clear('hook_error')
        finally:
            if handle is not None:
                try:
                    backend.uninstall(handle)
                except Exception as exc:
                    with self._control:
                        self._error = str(exc)
                        self._failed_keys = attempted_keys
                        self.clear('hook_error')
            with self._control:
                self._installed = False
                self._thread_id = None
                self._backend = None
                self._thread = None
                # An update may arrive as a startup with a cleared lease exits.
                if (self._lease is not None and not self._closed
                        and self._lease.revision == self._revoke_version
                        and self._lease.keys != self._failed_keys
                        and self._clock() <= self._lease.expires):
                    self._start_locked()

    def status(self):
        lease = self._lease
        reason = self._reason
        active = False
        if lease is not None and self._installed:
            try:
                active = self._eligible(lease, self._backend.foreground(), self._clock())
                if not active:
                    reason = 'stale_frame' if self._clock() > lease.expires else 'not_foreground'
            except Exception:
                reason = 'target_unavailable'
        return dict(installed=self._installed, active=active, reason=_REASONS.get(reason, reason),
                    error=self._error, blocked_count=self._blocked_count)

    def close(self):
        with self._control:
            self._closed = True
            self.clear('closed')
            thread = self._thread
            self._request_stop_locked()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)
            if thread.is_alive():
                self._reason = 'close_timeout'
                raise RuntimeError(_REASONS['close_timeout'])
