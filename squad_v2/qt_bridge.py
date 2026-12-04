"""Qt presentation boundary over the existing backend.

Commands run on one worker, observations on another. Neither invokes recognition,
arbitrates feedback, nor starts output without an explicit user operation.
"""
from __future__ import annotations

from collections import deque
import copy
import itertools
import json
import logging
import math
import os
from pathlib import Path
import queue
import secrets
import threading
import time
import tempfile
import zipfile

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot, Qt
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtQuick import QQuickImageProvider

from .config import ASR_DEFAULTS, local_personal_recognition, save, user_dir, validate
from .logging_utils import FriendlyFormatter, EVENT_LABELS, event_log, redact
from .suppression_models import GUIDE_INTRO, GUIDE_NOTE, model_choices, model_label, status_for_ui, suppression_allowed
from .vehicle_config import COMPONENTS, LABELS
from .waveform_import import IMPORT_HINT
from .waveforms import MAX_FRAMES, catalog, import_waveforms, is_custom, save_waveform, waveform_details


def receive_only(cfg):
    return (cfg.get('operation_mode') == 'vehicle' and cfg.get('vehicle_role') == 'gunner'
            and cfg.get('gunner_receive_only') is True)


def personal_status(available, pure, desired, fresh, classes, events):
    readings = dict.fromkeys(('bleeding', 'incap', 'death'))
    if not available:
        caption = '纯接收没有本机画面' if pure else '驾驶员本机人物识别未启用'
        return dict(available=False, state='unavailable', caption=caption, **readings)
    if fresh:
        for event in readings:
            signal = events.get(event)
            if signal is not None:
                readings[event] = signal.get('confirmed') if signal.get('observable') else None
            elif event != 'death':
                readings[event] = event in classes
        if any(value is not None for value in readings.values()):
            return dict(available=True, state='tracking', caption='正在识别人物 HUD', **readings)
        return dict(available=True, state='unobservable', caption='人物 HUD 暂不可判读', **readings)
    caption = '等待有效人物画面' if desired else '等待开始识别'
    return dict(available=True, state='waiting', caption=caption, **readings)


def deep_merge(base, patch):
    """Return an independent draft. A patch may not add unknown config fields."""
    if not isinstance(patch, dict):
        raise ValueError('设置草稿必须为对象')
    result = copy.deepcopy(base)
    for key, value in patch.items():
        if key not in result:
            raise ValueError('未知设置：' + str(key))
        if isinstance(result[key], dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def sanitized(value):
    """Secrets remain available to the pairing view but never to exports."""
    if isinstance(value, dict):
        return {str(k): ('[REDACTED]' if any(s in str(k).lower()
                for s in ('token', 'secret', 'pair_code', 'pairing_code', 'sharecode'))
                else sanitized(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitized(v) for v in value]
    return redact(value) if isinstance(value, str) else value


class RecentLogHandler(logging.Handler):
    """Bounded redacted rows; worker logging never touches a Qt model."""
    def __init__(self, capacity=1000, secrets_provider=None):
        super().__init__(logging.INFO)
        self.rows = deque(maxlen=capacity)
        self.sequence = 0
        self.rows_lock = threading.Lock()
        self.secrets_provider = secrets_provider or (lambda: ())
        self.setFormatter(FriendlyFormatter('%(asctime)s [%(levelname)s] %(message)s',
                                            datefmt='%H:%M:%S'))

    def emit(self, record):
        try:
            text = self.format(record)[:4096]
            for secret in self.secrets_provider():
                if secret:
                    text = text.replace(str(secret), '[REDACTED]')
            with self.rows_lock:
                self.sequence += 1
                self.rows.append(dict(seq=self.sequence, text=text, level=record.levelname))
        except Exception:
            self.handleError(record)

    def snapshot(self):
        with self.rows_lock:
            return list(self.rows)

    def clear_view(self):
        with self.rows_lock:
            self.rows.clear()


class LiveImageProvider(QQuickImageProvider):
    """Only complete, detached QImages are published; one latest image per ID."""
    def __init__(self):
        super().__init__(QQuickImageProvider.ImageType.Image)
        self._lock = threading.Lock()
        self._images = {}
        self._serials = {'preview': 0, 'qr': 0}
        self.conversions = 0

    def publish(self, key, image):
        with self._lock:
            self._images[key] = image.copy()
            self._serials[key] += 1
            return 'image://live/' + key + '?' + str(self._serials[key])

    def clear(self, key):
        with self._lock:
            self._images.pop(key, None)

    def publish_bgr(self, frame):
        import numpy as np
        pixels = np.ascontiguousarray(frame[:, :, :3])
        image = QImage(pixels.data, pixels.shape[1], pixels.shape[0], pixels.strides[0],
                       QImage.Format.Format_BGR888).copy()
        self.conversions += 1
        return self.publish('preview', image)

    def publish_qr(self, url):
        import qrcode
        image = qrcode.make(url).get_image().convert('RGB')
        pixels = image.tobytes()
        return self.publish('qr', QImage(pixels, image.width, image.height,
                                        image.width * 3, QImage.Format.Format_RGB888))

    def requestImage(self, image_id, size, requested_size):
        key = image_id.split('?', 1)[0]
        with self._lock:
            image = self._images.get(key, QImage()).copy()
        if image.isNull():
            image = QImage(1, 1, QImage.Format.Format_ARGB32)
            image.fill(Qt.GlobalColor.transparent)
        if size is not None:
            size.setWidth(image.width())
            size.setHeight(image.height())
        if requested_size.width() > 0 and requested_size.height() > 0:
            image = image.scaled(requested_size, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        return image


class Bridge(QObject):
    viewChanged = Signal()
    configChanged = Signal()
    uiChanged = Signal()
    logsChanged = Signal()
    devicesChanged = Signal()
    targetsChanged = Signal()
    addressesChanged = Signal()
    waveformsChanged = Signal()
    thunderPrefixChanged = Signal()
    previewChanged = Signal()
    busyChanged = Signal()
    lastErrorChanged = Signal()
    diagnosticsChanged = Signal()
    permissionStateChanged = Signal()
    shutdownComplete = Signal()
    commandFinished = Signal(str)
    _event = Signal(object)

    def __init__(self, cfg, image_provider, preferences, offline=False, *, services=None,
                 service_factory=None, config_path=None, parent=None):
        super().__init__(parent)
        # Role is validated before importing Engine, DirectML or target enumeration.
        self._cfg = validate(cfg)
        self._preferences = preferences
        self._ui = dict(preferences.snapshot())
        self.provider = image_provider
        self.offline = bool(offline)
        self.config_path = Path(config_path) if config_path else None
        self._services = self._normalize_services(services)
        self._service_factory = service_factory or self._create_services
        self._busy = False
        self._closing = False
        self._closed = False
        self._restart_required = False
        self._last_error = ''
        self._diagnostics = '{}'
        self._permission_state = '尚未检查；只有点击授权才会请求修改本程序规则。'
        self._targets = []
        self._devices = []
        self._addresses = []
        self._logs = []
        self._latest_state = {}
        self._latest_transport = {}
        self._latest_pair = {}
        self._snapshot_floor = 0.
        self._minimum_generation = 0
        self._known_secrets = tuple(filter(None, [self._cfg['vehicle_share']['pair_code']]))
        self._channel_floor = time.monotonic()
        self._window_visible = True
        self._preview_visible = True
        self._preview_url = ''
        self._qr_url = ''
        self._qr_value = ''
        self._preview_frame = None
        self._mini_window = None
        self._export_path = ''
        self._transition = ''
        self._guard_log_state = None
        self._stop_monitor = threading.Event()
        self._shutdown_succeeded = threading.Event()
        self._export_cancel = threading.Event()
        self._start_cancel = threading.Event()
        self._command_queue = queue.PriorityQueue()
        self._pending_names = set()
        self._sequence = itertools.count()
        self.log_handler = RecentLogHandler(1000, lambda: self._known_secrets)
        logging.getLogger().addHandler(self.log_handler)
        self._waveforms = []
        self._refresh_waveforms()
        self._view = self._make_view({}, {})
        self._event.connect(self._consume, Qt.ConnectionType.QueuedConnection)
        self._worker = threading.Thread(target=self._command_loop, name='SQUAD-Qt-commands', daemon=True)
        self._monitor = threading.Thread(target=self._monitor_loop, name='SQUAD-Qt-observer', daemon=True)
        self._worker.start()
        self._monitor.start()
        if not self._services and not self.offline:
            self._enqueue('initialize', self._initialize)
        elif self._services:
            self._enqueue('preview_preference', self._sync_preview)

    @staticmethod
    def _normalize_services(value):
        if not value:
            return {}
        if isinstance(value, dict):
            return value
        transport, engine, api = value
        return dict(transport=transport, engine=engine, api=api)

    @Property('QVariantMap', notify=viewChanged)
    def view(self):
        return copy.deepcopy(self._view)

    @Property('QVariantMap', notify=configChanged)
    def config(self):
        return copy.deepcopy(self._cfg)

    @Property('QVariantMap', notify=uiChanged)
    def ui(self):
        return dict(self._ui)

    @Property('QVariantList', notify=logsChanged)
    def logs(self):
        return list(self._logs)

    @Property('QVariantList', notify=devicesChanged)
    def devices(self):
        return copy.deepcopy(self._devices)

    @Property('QVariantList', notify=targetsChanged)
    def targets(self):
        return copy.deepcopy(self._targets)

    @Property('QVariantList', notify=addressesChanged)
    def addresses(self):
        return list(self._addresses)

    @Property('QVariantList', notify=waveformsChanged)
    def waveforms(self):
        return list(self._waveforms)

    def _refresh_waveforms(self):
        self._waveforms = [dict(label=item['name'], value=key, custom=is_custom(key))
                           for key, item in catalog().items()]

    @Property(str, constant=True)
    def waveformImportHint(self):
        return IMPORT_HINT

    @Property(int, constant=True)
    def waveformMaxFrames(self):
        return MAX_FRAMES

    @Property(str, constant=True)
    def version(self):
        from . import VERSION
        return VERSION

    @Property('QVariantMap', constant=True)
    def asrDefaults(self):
        return dict(ASR_DEFAULTS)

    @Slot(str, result='QVariantMap')
    def waveformDetails(self, waveform_id):
        return waveform_details(waveform_id)

    @Slot(QUrl, result='QVariantMap')
    def importWaveform(self, url):
        if not url.isLocalFile():
            return dict(ok=False, id='', error='请选择本地波形文件')
        try:
            keys = import_waveforms(url.toLocalFile())
        except (OSError, ValueError) as exc:
            return dict(ok=False, id='', error=self._redact_text(str(exc)))
        self._refresh_waveforms()
        self.waveformsChanged.emit()
        return dict(ok=True, id=keys[0], count=len(keys), error='')

    @Slot(str, str, 'QVariantList', result='QVariantMap')
    def saveWaveform(self, waveform_id, name, rows):
        try:
            key = save_waveform(waveform_id, name, rows)
        except (OSError, ValueError) as exc:
            return dict(ok=False, id='', error=self._redact_text(str(exc)))
        self._refresh_waveforms()
        self.waveformsChanged.emit()
        return dict(ok=True, id=key, error='')

    @Property(bool, notify=thunderPrefixChanged)
    def showThunderPrefix(self):
        return self._ui.get('showThunderPrefix', True)

    @Slot(bool)
    def setShowThunderPrefix(self, enabled):
        self.setPreference('showThunderPrefix', enabled)

    @Property('QVariantList', notify=thunderPrefixChanged)
    def suppressionModels(self):
        return model_choices(self.showThunderPrefix)

    @Property(str, constant=True)
    def suppressionGuideIntro(self):
        return GUIDE_INTRO

    @Property(str, constant=True)
    def suppressionGuideNote(self):
        return GUIDE_NOTE

    @Property(bool, notify=busyChanged)
    def busy(self):
        return self._busy

    @Property(str, notify=lastErrorChanged)
    def lastError(self):
        return self._last_error

    @Property(str, notify=previewChanged)
    def previewUrl(self):
        return self._preview_url

    @Property(str, notify=diagnosticsChanged)
    def diagnostics(self):
        return self._diagnostics

    @Property(str, notify=permissionStateChanged)
    def permissionState(self):
        return self._permission_state

    def _set_error(self, value):
        message = self._redact_text(str(value))
        if message != self._last_error:
            self._last_error = message
            self.lastErrorChanged.emit()
        self._view.update(error=message)
        self.viewChanged.emit()

    def _redact_text(self, text):
        for secret in self._known_secrets:
            if secret:
                text = text.replace(str(secret), '[REDACTED]')
        return redact(text)

    def _set_busy(self, value):
        if self._busy != value:
            self._busy = value
            self.busyChanged.emit()
        self._view.update(busy=value, canStart=False if value else self._view.get('canStart', False))
        self.viewChanged.emit()

    def _enqueue(self, name, fn, *, priority=10, force=False):
        if self._closed or (self._closing and name != 'shutdown'):
            return False
        if name in self._pending_names:
            return False
        if self._busy and not force:
            return False
        self._set_error('')
        self._set_busy(True)
        self._pending_names.add(name)
        if name == 'start':
            self._start_cancel.clear()
        elif name in ('pause', 'stop', 'shutdown'):
            self._start_cancel.set()
            engine = self._services.get('engine')
            request_stop = getattr(engine, 'request_output_stop', None)
            if request_stop:
                request_stop()
        elif name == 'share_stop':
            engine = self._services.get('engine')
            request_stop = getattr(engine, 'request_share_stop', None)
            if request_stop and request_stop():
                self._start_cancel.set()
        if name.startswith('export_'):
            self._export_cancel.clear()
        elif name in ('pause', 'stop', 'share_stop', 'shutdown'):
            self._export_cancel.set()
        self._command_queue.put((priority, next(self._sequence), name, fn))
        return True

    def _command_loop(self):
        while True:
            _, _, name, fn = self._command_queue.get()
            if self._closing and name != 'shutdown':
                continue
            message = dict(kind='done', name=name)
            try:
                message['result'] = fn()
            except Exception as error:
                logging.exception('Qt desktop command failed: %s', name)
                message['error'] = str(error)
            engine = self._services.get('engine')
            if engine and name != 'shutdown':
                try:
                    message.update(state=engine.status(), transport=self._transport_snapshot(),
                                   pair=engine.pairing_info() or {}, sampled_at=time.monotonic())
                    message['generation'] = getattr(engine, 'generation', message['state'].get('generation', 0))
                except Exception as error:
                    message.setdefault('error', str(error))
            self._event.emit(message)
            if name == 'shutdown' and 'error' not in message:
                return

    def _create_services(self, cfg):
        from .transport import Standalone
        from .engine import Engine
        from .api import API
        transport = Standalone(cfg)
        engine = None
        api = None
        key_guard = None
        try:
            # Engine owns its single model loader; it runs concurrently with relay startup.
            runtime_cfg = copy.deepcopy(cfg)
            runtime_cfg['preview'] = bool(self._ui.get('preview', cfg['preview']))
            engine = Engine(runtime_cfg, transport)
            if not receive_only(cfg):
                from .overlay_key_guard import OverlayKeyGuard
                key_guard = OverlayKeyGuard()
            self._services = dict(transport=transport, engine=engine, api=None, key_guard=key_guard)
            transport.start()
            token = secrets.token_hex(32)
            self._known_secrets = tuple(set(self._known_secrets + (token,)))
            (user_dir() / 'api_token.txt').write_text(token, encoding='ascii')
            try:
                api = API(engine, cfg['api_port'], token)
            except OSError:
                event_log('兼容接口', '兼容API端口不可用，本机界面仍可使用；更改端口后重启。', level=logging.WARNING)
            return dict(transport=transport, engine=engine, api=api, key_guard=key_guard)
        except Exception:
            for service in (key_guard, api, engine, transport):
                if service:
                    try:
                        service.close()
                    except Exception:
                        logging.exception('Partial Qt startup cleanup failed')
            self._services = {}
            raise

    def _initialize(self):
        self._services = self._normalize_services(self._service_factory(copy.deepcopy(self._cfg)))
        self._sync_preview()
        # Pure receiver intentionally performs no GPU/window/monitor enumeration.
        targets = self._enumerate_targets(self._cfg['capture_mode']) if not receive_only(self._cfg) else []
        devices = self._enumerate_devices() if not receive_only(self._cfg) else []
        from .transport import lan_addresses
        return dict(targets=targets, devices=devices, addresses=lan_addresses())

    def _transport_snapshot(self):
        transport = self._services.get('transport')
        if transport is None:
            return {}
        if hasattr(transport, 'ui_status'):
            return transport.ui_status()
        # Offline injected services can implement the same receipt evidence explicitly.
        return copy.deepcopy(dict(ready=getattr(transport, 'ready', False),
            paired=getattr(transport, 'paired', False), error=getattr(transport, 'error', ''),
            caps=getattr(transport, 'caps', None), epoch=getattr(transport, 'epoch', None),
            applied=getattr(transport, 'last_effective_meta', {}),
            request=getattr(transport, 'current_request', None)))

    def _monitor_loop(self):
        next_status = 0.
        previous_critical = None
        while not self._stop_monitor.wait(.05):
            try:
                engine = self._services.get('engine')
                if engine is None:
                    rows = self.log_handler.snapshot()
                    if rows != self._logs:
                        self._event.emit(dict(kind='logs', rows=rows))
                    continue
                now = time.monotonic()
                transport = self._transport_snapshot()
                critical = (transport.get('ready'), transport.get('paired'), transport.get('epoch'),
                            transport.get('error'))
                if now >= next_status or critical != previous_critical:
                    state = engine.status()
                    self._update_key_guard(engine, state, transport)
                    pair = engine.pairing_info() or {}
                    code = pair.get('pair_code')
                    if code and code not in self._known_secrets:
                        self._known_secrets = self._known_secrets + (code,)
                    self._event.emit(dict(kind='snapshot', state=state, transport=transport, pair=pair, sampled_at=now))
                    next_status = now + .2
                    previous_critical = critical
                self._refresh_images(engine)
            except Exception as error:
                guard = self._services.get('key_guard')
                if guard:
                    guard.clear('状态读取失败，按键全部放行')
                self._event.emit(dict(kind='observer_error', error=str(error)))
                self._stop_monitor.wait(.2)
            rows = self.log_handler.snapshot()
            if rows != self._logs:
                self._event.emit(dict(kind='logs', rows=rows))

    def _update_key_guard(self, engine, state, transport):
        guard = self._services.get('key_guard')
        if not guard:
            return
        target = None
        allowed = not self._closing and not self._transition and bool(transport.get('ready'))
        if allowed and not receive_only(self._cfg) and self._cfg.get('overlay_key_guard', {}).get('enabled'):
            capture = getattr(engine, 'capture', None)
            expected = getattr(capture, 'target', None)
            if expected:
                from . import win32
                current = win32.window_info(expected['hwnd'])
                frame, error = capture.read()
                now = time.monotonic()
                if (current and not current['minimized'] and current['pid'] == expected['pid']
                        and current['process'] == expected['process'] and not error and frame is not None
                        and current['process'].casefold() in ('squadgame.exe', 'squadgame-win64-shipping.exe')
                        and frame.generation == state.get('generation')
                        and frame.source == (state.get('observations') or {}).get('source')
                        and 0 <= now - frame.timestamp <= 1):
                    target = dict(hwnd=current['hwnd'], pid=current['pid'])
        guard.update(self._cfg, state, target, allow=bool(allowed and target))
        # A UI stop can arrive while the observer was validating the snapshot.
        # Revoke any lease from that earlier read before publishing its status.
        if self._closing or self._transition:
            guard.clear('暂停、停止或设置切换，按键全部放行')
        value = guard.status()
        signature = (value.get('active'), value.get('installed'), value.get('error'))
        if signature != self._guard_log_state:
            self._guard_log_state = signature
            event_log('按键保护', value.get('reason') or '按键保护状态更新',
                      level=logging.WARNING if value.get('error') else logging.INFO,
                      已安装=value.get('installed'),保护中=value.get('active'),错误=value.get('error') or None)

    def _refresh_images(self, engine):
        now = time.monotonic()
        active = (self._window_visible and self._preview_visible
                  and self._ui.get('preview', True)
                  and not receive_only(self._cfg)
                  and not self._closing and not self._transition)
        frame = getattr(engine, 'preview', None) if active else None
        if frame is None:
            if self._preview_url:
                self.provider.clear('preview')
                self._preview_url = ''
                self._preview_frame = None
                self._event.emit(dict(kind='images', preview=''))
        elif frame is not self._preview_frame and now - getattr(self, '_preview_time', 0) >= .1:
            self._preview_frame = frame
            self._preview_time = now
            self._preview_url = self.provider.publish_bgr(frame)
            self._event.emit(dict(kind='images', preview=self._preview_url))
        transport = self._services.get('transport')
        ip = self._cfg.get('lan_ip') or (self._addresses[0] if self._addresses else '')
        url = transport.qr_url(ip) if transport and not self._restart_required else ''
        if url != self._qr_value:
            self._qr_value = url
            if url:
                self._qr_url = self.provider.publish_qr(url)
            else:
                self.provider.clear('qr')
                self._qr_url = ''
            self._event.emit(dict(kind='images', qr=self._qr_url))

    def _make_view(self, state, transport, pair=None):
        pair = pair or {}
        if state.get('generation', 0) < self._minimum_generation:
            # Engine.status deliberately returns its last immutable cache when
            # an output lock is occupied. Never render that older generation.
            state = dict(state, status='设置已更改，请点击开始', running=False,
                         desired_running=False, feedback_armed=False, feedback={},
                         suppression={}, vehicle={}, observations={}, source='')
        cfg = self._cfg
        pure = receive_only(cfg)
        ready = bool(transport.get('ready'))
        running = bool(state.get('running'))
        desired = bool(state.get('desired_running'))
        now = time.monotonic()
        feedback = state.get('feedback') or {}
        request = transport.get('request') or {}
        valid_request = (ready and running and desired and not self._transition
                         and state.get('feedback_armed', True))
        strength = 0
        waveform = '—'
        current_event = None
        live_request = (request.get('epoch') == transport.get('epoch')
                        and request.get('timestamp', 0) >= self._channel_floor
                        and request.get('expires', 0) > now)
        if (valid_request and feedback.get('active')
                and (live_request or not transport.get('request_evidence'))):
            strength = int(feedback.get('strength') or 0)
            waveform = feedback.get('waveform') or '—'
            current_event = feedback.get('event')
        elif valid_request and live_request:
            strength = int(request.get('strength') or 0)
            waveform = request.get('waveform') or '—'
            current_event = request.get('event')
        if not suppression_allowed(cfg) and current_event in ('suppression', 'bleeding_suppression'):
            strength, waveform, current_event = 0, '—', None
        observations = state.get('observations') or {}
        classes = observations.get('classes', [])
        observed_stamp = observations.get('timestamp')
        available_b = local_personal_recognition(cfg)
        fresh_b = (available_b and running and desired and not self._transition
                   and observations.get('generation') == state.get('generation')
                   and isinstance(observed_stamp, (int, float))
                   and 0 <= now - observed_stamp <= max(1., cfg['frame_interval'] + .25))
        feedback_engine = state.get('feedback_engine') or {}
        personal = personal_status(available_b, pure, desired and not self._transition,
                                   fresh_b, classes, feedback_engine.get('events') or {})
        tags = [EVENT_LABELS[e] for e in ('bleeding', 'incap') if personal[e] is True]
        suppression = state.get('suppression') or {}
        suppression_view = status_for_ui(cfg, suppression, feedback, desired=desired and not self._transition,
                                         running=running and not self._transition,
                                         show_prefix=self.showThunderPrefix)
        suppression_view['detail'] = self._redact_text(suppression_view['detail'])
        if current_event == 'bleeding_suppression' and '流血' not in tags:
            tags.append('流血')
        if suppression_view['state'] == 'present' or current_event in ('suppression', 'bleeding_suppression'):
            tags.append('受压制（BETA）')
        if current_event and current_event not in ('suppression', 'bleeding_suppression'):
            label = EVENT_LABELS.get(current_event)
            if label and label not in tags:
                tags.append(label)
        vehicle = state.get('vehicle') or {}
        components = []
        for key in COMPONENTS:
            item = (vehicle.get('components') or {}).get(key) or {}
            ratio = item.get('ratio')
            readable = bool(vehicle.get('hud_valid') and item.get('readable')
                            and isinstance(ratio, (int, float)) and math.isfinite(ratio) and 0 <= ratio <= 1)
            components.append(dict(key=key, label=LABELS[key],
                value=(str(round(ratio * 100)) + '%') if readable else ('未显示' if not item.get('present') else '暂不可读'),
                ratio=ratio if readable else None, readable=readable,
                low=bool(item.get('low')) if readable else False,
                eligible=bool(item.get('eligible')) if readable else False))
        shared = state.get('vehicle_share') or {}
        caps = transport.get('caps') or {}
        channels = {}
        for channel in ('A', 'B'):
            item = (transport.get('applied') or {}).get(channel) or {}
            enabled = cfg['channel'] in (channel, 'both')
            # A zero sent during a stop remains valid after the UI command's
            # time floor moves. The transport clears this evidence on reconnect.
            cleared = item.get('cleared') is True and item.get('value') == 0
            fresh = (ready and enabled and not self._transition
                     and item.get('epoch') == transport.get('epoch')
                     and (cleared or item.get('timestamp', 0) >= self._channel_floor))
            channels[channel] = str(item['value']) if fresh and 'value' in item else '—'
        status = state.get('status') or ('离线界面检查 · 未启动服务' if self.offline else '后台正在初始化')
        if self._transition:
            status = self._transition
        elif self._restart_required:
            status = '端口已保存，请退出并重新打开软件'
        elif self._closing:
            status = '正在停止反馈并退出…'
        elif '不确定' in status:
            status = '运行中' if running else '等待有效画面'
        connection = ('APP 已就绪' if ready else '已配对 · 等待 APP 上限' if transport.get('paired') else 'APP 未连接')
        share_label = ('共享已连接' if shared.get('connected') else '共享等待连接' if shared.get('running') else '共享未启动')
        if shared.get('error'):
            share_label += ' · ' + self._redact_text(str(shared['error']))
        can_observe = cfg['operation_mode'] == 'vehicle' and (cfg['vehicle_role'] == 'driver' or not cfg['vehicle']['feedback_enabled'])
        supports_output = (cfg['vehicle']['feedback_enabled'] if pure else
                           cfg['vehicle']['feedback_enabled'] or cfg['driver_local_personal']
                           if cfg['vehicle_role'] == 'driver' else True)
        can_arm = bool(desired and not state.get('feedback_armed') and ready and supports_output)
        can_start = bool(self._services.get('engine') and state.get('model_ready')
                         and (ready or can_observe) and not self._busy and not self._closing
                         and not self._restart_required and (not desired or can_arm))
        source = ('纯接收 · 无需本机游戏；不判断本人的流血、濒死、死亡或压制（BETA）' if pure
                  else state.get('source') or ('窗口 · ' + cfg['window_process'] if cfg['capture_mode'] == 'window'
                                               else '显示器 · ' + (cfg['monitor_device'] or '尚未选择')))
        age = shared.get('data_age')
        share_ip = cfg.get('lan_ip') or (self._addresses[0] if self._addresses else '')
        share_address = (f"ws://{share_ip}:{pair.get('port', cfg['vehicle_share']['port'])}"
                         if cfg['vehicle_role'] == 'driver' and share_ip and shared.get('running')
                         else cfg['vehicle_share'].get('peer_address', '') if cfg['vehicle_role'] == 'gunner' else '')
        guard = self._services.get('key_guard')
        guard_status = guard.status() if guard else dict(installed=False, active=False,
            reason='纯接收不使用本机按键保护' if pure else '离线检查不安装按键拦截' if self.offline else '等待后台初始化',
            error='', blocked_count=0)
        return dict(mode=cfg['operation_mode'], modeTitle='步兵模式' if cfg['operation_mode'] == 'infantry' else '载具模式',
            keyGuardStatus=guard_status,
            suppression=suppression_view,
            feedbackEngine=feedback_engine, personalRecognition=personal,
            currentFeedbackEvent=current_event or '',
            currentFeedbackLabel=EVENT_LABELS.get(current_event, ''),
            status=status, tags=tags, strength=strength, channelA=channels['A'], channelB=channels['B'],
            waveform=waveform, connectionLabel=connection, phoneReady=ready, shareLabel=share_label,
            sourceCaption=source, pure=pure, role=cfg['vehicle_role'], components=components,
            canStart=can_start, running=running and not bool(self._transition), previewUrl=self._preview_url,
            qrUrl=self._qr_url, error=self._last_error or self._redact_text(str(state.get('error') or transport.get('error') or '')),
            busy=self._busy, challengeLatched=bool(state.get('challenge_latched')), device=state.get('device') or '—',
            channelAEnabled=cfg['channel'] in ('A', 'both'), channelBEnabled=cfg['channel'] in ('B', 'both'),
            limitA=caps.get('A') if ready else None, limitB=caps.get('B') if ready else None,
            channelACap=caps.get('A') if ready else None, channelBCap=caps.get('B') if ready else None,
            strengthExplanation='当前获选反馈的请求目标 · 非实体设备读数',
            shareAddress=share_address, shareCode=pair.get('pair_code') or '', shareAge=age,
            shareRunning=bool(shared.get('running')), shareConnected=bool(shared.get('connected')),
            shareError=shared.get('error', ''),
            sourceAgeMs=age * 1000 if isinstance(age, (int, float)) else vehicle.get('frame_age_ms'),
            exportPath=self._export_path, restartRequired=self._restart_required,
            feedbackArmed=bool(state.get('feedback_armed')), canArmFeedback=can_arm and can_start)

    @Slot(object)
    def _consume(self, message):
        try:
            self._consume_event(message)
        except Exception as error:
            logging.exception('Qt presentation update failed; stopping local output')
            self.action('stop')
            self._set_error('界面更新失败，正在停止本机反馈：' + str(error))

    def _consume_event(self, message):
        kind = message['kind']
        if self._closed:
            return
        if kind == 'snapshot':
            if message.get('sampled_at', 0) < self._snapshot_floor:
                return
            self._latest_state = message['state']
            self._latest_transport = message['transport']
            self._latest_pair = message['pair']
            view = self._make_view(message['state'], message['transport'], message['pair'])
            if view != self._view:
                self._view = view
                self.viewChanged.emit()
            diagnostics = self._redact_text(json.dumps(sanitized(message['state']), ensure_ascii=False, indent=2))
            if diagnostics != self._diagnostics:
                self._diagnostics = diagnostics
                self.diagnosticsChanged.emit()
        elif kind == 'images':
            preview_changed = False
            if 'preview' in message:
                # Keep view['previewUrl'] for existing readers, but notify only
                # the preview consumer. A 10 Hz image must not invalidate every
                # binding on the active page or interfere with scrolling/stop.
                url = '' if self._closing or self._transition else message['preview']
                self._view['previewUrl'] = url
                self._preview_url = url
                preview_changed = True
            if 'qr' in message:
                self._view['qrUrl'] = message['qr']
                self.viewChanged.emit()
            if preview_changed:
                self.previewChanged.emit()
        elif kind == 'logs':
            if self._logs != message['rows']:
                self._logs = message['rows']
                self.logsChanged.emit()
        elif kind == 'observer_error':
            self._set_error(message['error'])
        elif kind == 'done':
            name = message['name']
            self._pending_names.discard(name)
            self._minimum_generation = max(self._minimum_generation, message.get('generation', 0))
            error = message.get('error')
            result = message.get('result')
            if result is None:
                result = {}
            if error:
                self._set_error(error)
                if name == 'shutdown':
                    self._closing = False
                if name.startswith('permissions'):
                    self._permission_state = '未确认完成：' + self._redact_text(error)
                    self.permissionStateChanged.emit()
            elif name == 'shutdown':
                self._closed = True
                self._set_busy(False)
                self.shutdownComplete.emit()
                return
            elif name == 'initialize':
                self._targets = result.get('targets', [])
                self._devices = result.get('devices', [])
                self._addresses = result.get('addresses', [])
                self.targetsChanged.emit()
                self.devicesChanged.emit()
                self.addressesChanged.emit()
            elif name in ('apply_config', 'switch_mode'):
                self._cfg = result['cfg']
                self._restart_required = result['restart']
                self._channel_floor = result['floor']
                self._targets = result.get('targets', self._targets)
                if receive_only(self._cfg):
                    self._targets = []
                    self._devices = []
                    self.devicesChanged.emit()
                self.configChanged.emit()
                self.targetsChanged.emit()
            elif name == 'refresh_targets':
                self._targets = result
                self.targetsChanged.emit()
            elif name == 'refresh_devices':
                self._devices = result
                self.devicesChanged.emit()
            elif name.startswith('permissions'):
                self._permission_state = result['text']
                self.permissionStateChanged.emit()
            elif name.startswith('export_'):
                self._export_path = result['path']
                self._view['exportPath'] = self._export_path
                self.viewChanged.emit()
            elif name == 'preview_preference' and not error:
                if result.get('enabled') != bool(self._ui.get('preview', True)):
                    self._enqueue('preview_preference', self._sync_preview, force=True)
            if not self._closing:
                if not self._pending_names:
                    self._transition = ''
                    self._set_busy(False)
                if 'state' in message:
                    self._latest_state = message['state']
                    self._latest_transport = message['transport']
                    self._latest_pair = message['pair']
                    self._snapshot_floor = message['sampled_at']
                self._view = self._make_view(self._latest_state, self._latest_transport, self._latest_pair)
                self.viewChanged.emit()
            self.commandFinished.emit(name)

    def _engine(self):
        engine = self._services.get('engine')
        if engine is None:
            raise RuntimeError('后台尚未就绪，请等待真实模型与中继初始化')
        return engine

    def _mark_transition(self, label, *, reset_channels=True):
        self._transition = label
        guard = self._services.get('key_guard')
        if guard:
            guard.clear('暂停、停止或设置切换，按键全部放行')
        if reset_channels:
            self._channel_floor = float('inf')
        personal = personal_status(local_personal_recognition(self._cfg), receive_only(self._cfg), False, False, (), {})
        self._view.update(status=label, strength=0, waveform='—', channelA='—', channelB='—',
                          personalRecognition=personal, currentFeedbackEvent='', currentFeedbackLabel='',
                          previewUrl='', running=False, canStart=False)
        self.provider.clear('preview')
        self._preview_frame = None
        self._preview_url = ''
        self.previewChanged.emit()
        self.viewChanged.emit()

    @Slot(str)
    def action(self, name):
        if name == 'clear_log_view':
            self.log_handler.clear_view()
            self._logs = []
            self.logsChanged.emit()
            return
        if name in ('copy_share_address', 'copy_pair_code'):
            key = 'shareCode' if name == 'copy_pair_code' else 'shareAddress'
            text = self._view.get(key, '')
            if text and QGuiApplication.instance():
                QGuiApplication.clipboard().setText(text)
            return
        if name == 'refresh_targets':
            self.refreshTargets(self._cfg['capture_mode'])
            return
        if name == 'refresh_devices':
            self._enqueue(name, self._enumerate_devices)
            return
        if name in ('export_diagnostics', 'export_logs'):
            stamp = time.strftime('%Y%m%d_%H%M%S') + '_' + str(time.time_ns() % 1000000)
            suffix = '.txt' if name == 'export_logs' else '.zip'
            path = user_dir() / 'exports' / ('SQUAD_' + stamp + suffix)
            self._enqueue(name, lambda: self._export(path, name == 'export_logs'))
            return
        if name == 'open_data_dir':
            self._enqueue(name, lambda: os.startfile(str(user_dir())))
            return
        if name.startswith('permissions_'):
            if self.offline:
                self._set_error('离线检查不读取或修改系统权限')
                return
            self._enqueue(name, lambda: self._permissions(name))
            return
        methods = {'start': 'start', 'pause': 'pause', 'stop': 'stop_local_feedback',
                   'share_start': 'start_share', 'share_stop': 'stop_share',
                   'new_vehicle': 'new_vehicle'}
        if name not in methods:
            self._set_error('未知操作：' + name)
            return
        if name == 'start' and (self._restart_required or self._closing):
            self._set_error('请先退出并重新打开软件')
            return
        reset_channels = name in ('pause', 'stop')
        safety = reset_channels or name == 'share_stop'
        if self._busy and not safety:
            return
        if safety:
            self._mark_transition('正在停止共享…' if name == 'share_stop' else '正在停止本机反馈…',
                                  reset_channels=reset_channels)
        def execute():
            if name == 'start' and self._start_cancel.is_set():
                return {}
            if name in ('start', 'new_vehicle'):
                self._channel_floor = time.monotonic()
            result = getattr(self._engine(), methods[name])()
            if reset_channels:
                self._channel_floor = time.monotonic()
            return result
        self._enqueue(name, execute, force=safety, priority=1 if safety else 10)

    def _apply_configuration(self, patch):
        candidate = validate(deep_merge(self._cfg, patch))
        previous = copy.deepcopy(self._cfg)
        engine = self._services.get('engine')
        # Reconfigure stops feedback and sharing using the original Engine path.
        # Persist only after validation/configure succeeds. On write failure restore
        # the old runtime draft without ever rearming feedback or restarting sharing.
        if engine:
            engine.configure(copy.deepcopy(candidate))
            self._sync_preview()
        try:
            save(candidate, self.config_path)
        except Exception:
            if engine:
                try:
                    engine.configure(previous)
                    self._sync_preview()
                except Exception:
                    logging.exception('Could not restore previous paused configuration')
            raise
        restart = self._restart_required or (not engine and not self.offline) or any(candidate[k] != previous[k] for k in ('relay_port', 'api_port'))
        if candidate['vehicle_share']['pair_code']:
            self._known_secrets = tuple(set(self._known_secrets + (candidate['vehicle_share']['pair_code'],)))
        return dict(cfg=candidate, restart=restart, floor=time.monotonic(), targets=[] if receive_only(candidate) else self._targets)

    @Slot('QVariantMap')
    def applyConfig(self, patch):
        if self._busy or self._closing:
            return
        try:
            # Validate an independent draft before hiding any valid live state.
            validate(deep_merge(self._cfg, patch))
        except Exception as error:
            self._set_error(error)
            self.commandFinished.emit('apply_config')
            return
        self._mark_transition('正在应用设置 · 完成后请手动开始')
        self._enqueue('apply_config', lambda: self._apply_configuration(copy.deepcopy(patch)))

    @Slot(str)
    def switchMode(self, mode):
        if mode not in ('infantry', 'vehicle'):
            self._set_error('运行模式无效')
            return
        if self._busy or self._closing or mode == self._cfg['operation_mode']:
            return
        self._mark_transition('正在切换模式 · 完成后请手动开始')
        patch = dict(operation_mode=mode)
        if mode == 'vehicle' and self._cfg['vehicle_role'] == 'local':
            patch['vehicle_local_enabled'] = True
        self._enqueue('switch_mode', lambda: self._apply_configuration(patch))

    def _sync_preview(self):
        engine = self._services.get('engine')
        if engine:
            lock = getattr(engine, 'lock', None)
            if lock:
                with lock:
                    enabled = bool(self._ui.get('preview', True))
                    engine.cfg['preview'] = enabled
            else:
                enabled = bool(self._ui.get('preview', True))
                engine.cfg['preview'] = enabled
        else:
            enabled = bool(self._ui.get('preview', True))
        return dict(enabled=enabled)

    @Slot(str, 'QVariant')
    def setPreference(self, key, value):
        if self._closed:
            return
        try:
            self._ui = dict(self._preferences.update(key, value))
            if key == 'preview':
                self._enqueue('preview_preference', self._sync_preview, force=True)
            if key in ('miniCorner', 'miniMonitor', 'miniOpacity') and self._mini_window:
                from .qt_window_tools import configure_mini_window
                configure_mini_window(self._mini_window)
            if key == 'showThunderPrefix':
                suppression = self._view.get('suppression')
                if suppression and suppression.get('model'):
                    suppression['label'] = model_label(suppression['model'], value)
                    self.viewChanged.emit()
                self.thunderPrefixChanged.emit()
            self.uiChanged.emit()
        except Exception as error:
            self._set_error(error)

    @Slot(bool)
    def setWindowVisible(self, visible):
        self._window_visible = bool(visible)

    @Slot(bool)
    def setPreviewVisible(self, visible):
        """Scope image conversion to the page that actually shows preview."""
        self._preview_visible = bool(visible)

    @Slot(QObject, result='QVariantMap')
    def registerMini(self, window):
        self._mini_window = window
        try:
            from .qt_window_tools import configure_mini_window
            result = configure_mini_window(window)
            guard = getattr(window, '_squad_mini_guard', None)
            if guard is not None and not getattr(guard, '_bridge_failure_connected', False):
                guard.failed.connect(self._mini_failed, Qt.ConnectionType.QueuedConnection)
                guard._bridge_failure_connected = True
            if not result.get('ready'):
                requested = bool(self._ui.get('mini'))
                self.setPreference('mini', False)
                if requested:
                    self._set_error('悬浮窗未通过原生检查，已保持关闭：' + str(result.get('error') or '请查看诊断日志'))
            return result
        except Exception as error:
            self.setPreference('mini', False)
            self._set_error('迷你窗保持关闭：' + str(error))
            return dict(ready=False, supported=False, qt_ok=False, native_ok=False)

    @Slot(str)
    def _mini_failed(self, message):
        if not self._ui.get('mini'):
            return
        self.setPreference('mini', False)
        self._set_error('悬浮窗已关闭：' + str(message))

    def _enumerate_targets(self, mode):
        if self.offline or receive_only(self._cfg):
            return []
        from . import win32
        if mode == 'window':
            return [dict(label=w['process'] + ' · ' + w['title'],
                         value=dict(window_process=w['process'], window_title=w['title']))
                    for w in win32.windows()]
        return [dict(label=f"{m['index']} · {m['name']} · {m['width']}×{m['height']}",
                     value=dict(monitor_device=m['id'])) for m in win32.monitors()]

    def _enumerate_devices(self):
        if self.offline or receive_only(self._cfg):
            return []
        from .win32 import adapters
        return [dict(label='自动选择独立显卡', value=-1)] + [
            dict(label=f"{a['index']} · {a['name']} · {a['vram'] // (1024 * 1024)} MiB", value=a['index'])
            for a in adapters() if not a.get('software')]

    @Slot(str)
    def refreshTargets(self, mode):
        if mode not in ('window', 'monitor'):
            self._set_error('来源模式无效')
            return
        self._enqueue('refresh_targets', lambda: self._enumerate_targets(mode))

    @Slot(int, str)
    def selectTarget(self, index, mode):
        if 0 <= index < len(self._targets):
            self.applyConfig(dict(capture_mode=mode, **self._targets[index]['value']))

    def _permissions(self, name):
        from . import firewall_access as access
        state = self._engine().status()
        if state.get('desired_running') or (state.get('vehicle_share') or {}).get('running'):
            raise RuntimeError('请先暂停本机反馈并停止共享，再检查或更改连接权限')
        vehicle = name.startswith('permissions_vehicle_')
        operation = name.rsplit('_', 1)[-1]
        operation = {'install': 'configure', 'remove': 'remove', 'status': 'query'}.get(operation)
        if operation is None:
            raise ValueError('权限操作无效')
        if vehicle:
            port = self._cfg['vehicle_share']['port']
            if operation != 'query':
                access.vehicle_authorize(operation, port)
            value = access.vehicle_query_status(port)
        else:
            if operation != 'query':
                access.authorize(operation)
            value = access.query_status()
        if operation == 'configure' and not value['matches']:
            raise access.FirewallError('未确认规则配置完成，请刷新状态')
        if operation == 'remove' and value['present']:
            raise access.FirewallError('规则仍然存在，未确认撤销完成')
        text=access.status_text(value)
        return dict(text=text.replace('手机','接收端') if vehicle else text)

    def _export(self, path, logs_only=False):
        path = Path(path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        def check_cancel():
            if self._export_cancel.is_set():
                raise RuntimeError('导出已取消，优先处理停止或退出操作')
        def write_chunks(stream, data):
            for position in range(0, len(data), 65536):
                check_cancel()
                stream.write(data[position:position + 65536])
        check_cancel()
        logs = self._redact_text('\n'.join(row['text'] for row in self.log_handler.snapshot()) + '\n')
        handle, temporary_name = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
        os.close(handle)
        temporary = Path(temporary_name)
        try:
            if logs_only:
                with temporary.open('wb') as stream:
                    write_chunks(stream, logs.encode('utf-8'))
            else:
                with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED) as archive:
                    def entry(name, text):
                        with archive.open(name, 'w') as stream:
                            write_chunks(stream, text.encode('utf-8'))
                    for name, value in [('status.json', self._latest_state), ('settings.json', self._cfg)]:
                        entry(name, self._redact_text(json.dumps(sanitized(value), ensure_ascii=False, indent=2)))
                    entry('运行日志.txt', logs)
                    for file in user_dir().glob('*.log*'):
                        check_cancel()
                        try:
                            entry('logs/' + file.name, self._redact_text(file.read_text(encoding='utf-8', errors='replace')))
                        except FileNotFoundError:
                            pass
            check_cancel()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        event_log('诊断', '脱敏导出已保存', 路径=str(path))
        return dict(path=str(path))

    @Slot(str)
    def exportDiagnostics(self, path):
        self._enqueue('export_diagnostics', lambda: self._export(path))

    @Slot(str)
    def exportLogs(self, path):
        self._enqueue('export_logs', lambda: self._export(path, True))

    def _close_services(self):
        event_log('软件', '正在关闭后台服务')
        failures = []
        # Close compatibility endpoint before releasing the one owned Engine.
        for name in ('key_guard', 'api', 'engine', 'transport'):
            service = self._services.get(name)
            if service:
                try:
                    event_log('软件', '正在关闭服务', 服务=name)
                    service.close()
                    event_log('软件', '后台服务已关闭', 服务=name)
                except Exception as error:
                    failures.append(name + ': ' + str(error))
        if failures:
            raise RuntimeError('退出尚未确认完成：' + '；'.join(failures))
        self._stop_monitor.set()
        self._monitor.join(2)
        if self._monitor.is_alive():
            raise RuntimeError('状态观察线程仍在退出，请重试关闭')
        logging.getLogger().removeHandler(self.log_handler)
        self.log_handler.close()
        self._shutdown_succeeded.set()
        return {}

    @Slot()
    def shutdown(self):
        if self._closing or self._closed:
            return
        self._closing = True
        self._mark_transition('正在停止反馈、共享和后台服务…')
        self._enqueue('shutdown', self._close_services, priority=0, force=True)

    def close_blocking(self, timeout=20.):
        """Final process-exit cleanup after the Qt event loop has already stopped.

        This is never called by a normal QML interaction. Shutdown still executes
        on the existing serialized command worker; no second close worker exists.
        """
        if not self._shutdown_succeeded.is_set():
            self.shutdown()
        self._worker.join(timeout)
        if self._worker.is_alive() or not self._shutdown_succeeded.is_set():
            raise RuntimeError('后台服务退出尚未确认，请保留进程并重试关闭')
        self._closed = True
        return True
