"""Offline Qt boundary checks: no game, relay, APP, hardware or firewall."""
import copy
import json
import logging
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QSize, QUrl
from PySide6.QtGui import QGuiApplication
import numpy as np

from squad_v2.config import DEFAULTS
from squad_v2.qt_bridge import Bridge, LiveImageProvider, RecentLogHandler
from squad_v2.qt_preferences import UiPreferences

APP = QGuiApplication.instance() or QGuiApplication([])


def until(predicate, timeout=3):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        APP.processEvents()
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError('Qt condition timed out')


class Preferences:
    def __init__(self):
        self.value = dict(motion='off', preview=True, mini=False)

    def snapshot(self):
        return dict(self.value)

    def update(self, key, value):
        self.value[key] = value
        return self.snapshot()


class Transport:
    ready = True
    paired = True
    epoch = 3
    error = ''
    caps = {'A': 65, 'B': 72}
    supports_continuous = True

    def __init__(self):
        self.last_effective_meta = {}
        self.current_request = None
        self.closed = False

    def qr_url(self, ip):
        return 'https://example.test/pair#ws://' + ip + '/actual-session' if ip else ''

    def close(self):
        self.closed = True

    def stop(self):
        self.current_request = None
        return True

    def continuous_cancel(self, *args):
        return True


class Engine:
    def __init__(self, cfg, transport):
        self.cfg = copy.deepcopy(cfg)
        self.transport = transport
        self.preview = None
        self.calls = []
        self.gate = None
        self.close_gate = None
        self.closed = False
        self.state = dict(status='等待开始', running=False, desired_running=False, generation=0,
                          model_ready=True, capture_ready=False, feedback_armed=False,
                          challenge_latched=False, vehicle={}, vehicle_share={})

    def status(self):
        return copy.deepcopy(self.state)

    def pairing_info(self):
        return {'pair_code': 'private-pair-code', 'port': 8766}

    def start(self):
        self.calls.append('start_enter')
        if self.gate:
            self.gate.wait(3)
        self.calls.append('start')
        self.state.update(status='运行中', running=True, desired_running=True, feedback_armed=True)

    def pause(self):
        self.calls.append('pause')
        self.state.update(status='已暂停', running=False, desired_running=False, feedback_armed=False)
        self.transport.current_request = None

    def stop_local_feedback(self):
        self.calls.append('stop')
        self.pause()

    def configure(self, cfg):
        self.calls.append('configure')
        self.pause()
        self.cfg = copy.deepcopy(cfg)
        self.state['generation'] += 1

    def start_share(self):
        self.calls.append('share_start')

    def stop_share(self):
        self.calls.append('share_stop')

    def new_vehicle(self):
        self.calls.append('new_vehicle')

    def close(self):
        self.calls.append('close_enter')
        if self.close_gate:
            self.close_gate.wait(3)
        self.closed = True


class BridgeTests(unittest.TestCase):
    def test_vehicle_permission_actions_use_only_shared_port_helper(self):
        with patch('squad_v2.firewall_access.vehicle_authorize') as authorize, \
             patch('squad_v2.firewall_access.vehicle_query_status',return_value={'matches':True,'present':True}) as query, \
             patch('squad_v2.firewall_access.authorize') as app_authorize, \
             patch('squad_v2.firewall_access.status_text',return_value='shared rule fixture'):
            self.bridge._permissions('permissions_vehicle_install')
            authorize.assert_called_once_with('configure',8766)
            query.assert_called_once_with(8766)
            app_authorize.assert_not_called()
    def test_vehicle_permission_changes_require_stopped_sharing(self):
        self.engine.state['vehicle_share']={'running':True}
        with patch('squad_v2.firewall_access.vehicle_authorize') as authorize, \
             patch('squad_v2.firewall_access.vehicle_query_status') as query:
            with self.assertRaises(RuntimeError):self.bridge._permissions('permissions_vehicle_install')
            authorize.assert_not_called();query.assert_not_called()
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.data_patch = patch.dict(os.environ, SQUAD_DATA_DIR=str(self.root / 'data'))
        self.data_patch.start()
        self.cfg = copy.deepcopy(DEFAULTS)
        self.transport = Transport()
        self.engine = Engine(self.cfg, self.transport)
        self.provider = LiveImageProvider()
        self.bridge = Bridge(self.cfg, self.provider, Preferences(), offline=True,
                             services=dict(engine=self.engine, transport=self.transport),
                             config_path=self.root / 'settings.json')
        until(lambda: self.bridge.view['canStart'])

    def tearDown(self):
        if self.engine.gate:
            self.engine.gate.set()
        if self.engine.close_gate:
            self.engine.close_gate.set()
        if not self.bridge._closed:
            self.bridge.shutdown()
            until(lambda: self.bridge._closed)
        self.data_patch.stop()
        self.temporary.cleanup()

    def test_independent_config_and_no_auto_start(self):
        self.assertEqual(self.engine.calls, [])
        draft = self.bridge.config
        draft['events']['bleeding']['strength'] = 199
        self.assertEqual(self.bridge.config['events']['bleeding']['strength'], 40)
        self.assertFalse(self.bridge.view['running'])

    def test_serial_commands_never_wait_on_gui(self):
        self.engine.gate = threading.Event()
        started = time.perf_counter()
        self.bridge.action('start')
        self.assertLess(time.perf_counter() - started, .1)
        until(lambda: 'start_enter' in self.engine.calls)
        self.bridge.action('stop')
        self.bridge.action('start')  # Repeated activation while transitioning is ignored.
        self.assertEqual(self.bridge.view['strength'], 0)
        self.assertEqual(self.bridge.view['channelA'], '—')
        self.engine.gate.set()
        until(lambda: not self.bridge.busy)
        self.assertLess(self.engine.calls.index('start'), self.engine.calls.index('stop'))
        self.assertFalse(self.bridge.view['running'])
        self.assertEqual(self.engine.calls.count('start'), 1)

    def test_stop_discards_a_start_still_waiting_in_the_command_queue(self):
        pending_start = []
        queue = self.bridge._command_queue
        put = queue.put

        def hold_start(item):
            if item[2] == 'start':
                pending_start.append(item)
            else:
                put(item)

        with patch.object(queue, 'put', side_effect=hold_start):
            self.bridge.action('start')
            self.assertEqual(len(pending_start), 1)
            self.bridge.action('stop')
            put(pending_start[0])
        until(lambda: not self.bridge.busy)
        self.assertNotIn('start_enter', self.engine.calls)
        self.assertIn('stop', self.engine.calls)
        self.bridge.action('start')
        until(lambda: not self.bridge.busy)
        self.assertEqual(self.engine.calls.count('start'), 1)

    def test_deep_merge_preserves_profiles_and_requires_manual_restart(self):
        self.bridge.applyConfig({'events': {'bleeding': {'strength': 19}}})
        until(lambda: not self.bridge.busy)
        self.assertEqual(self.bridge.config['events']['bleeding']['strength'], 19)
        self.assertEqual(self.bridge.config['events']['bleeding']['duration'], 2)
        self.assertEqual(self.bridge.config['events']['incap'], self.cfg['events']['incap'])
        self.assertNotIn('start', self.engine.calls)
        self.assertNotIn('share_start', self.engine.calls)
        self.assertEqual(json.loads((self.root / 'settings.json').read_text())['events']['bleeding']['strength'], 19)

    def test_invalid_draft_does_not_touch_backend_or_disk(self):
        self.bridge.applyConfig({'events': {'bleeding': {'strength': 201}}})
        self.assertTrue(self.bridge.lastError)
        self.assertEqual(self.engine.calls, [])
        self.assertFalse((self.root / 'settings.json').exists())
        self.bridge.applyConfig({'inventedSetting': True})
        self.assertIn('未知设置', self.bridge.lastError)

    def test_key_guard_save_persists_custom_keys_and_requires_manual_restart(self):
        self.bridge.action('start')
        until(lambda: not self.bridge.busy)
        self.bridge.applyConfig({'overlay_key_guard': {'enabled': True, 'keys': ['M', 'Tab', 'F3']}})
        until(lambda: not self.bridge.busy)
        expected = dict(enabled=True, keys=['M', 'Tab', 'F3'])
        self.assertEqual(self.bridge.config['overlay_key_guard'], expected)
        self.assertEqual(self.engine.cfg['overlay_key_guard'], expected)
        self.assertEqual(json.loads((self.root / 'settings.json').read_text())['overlay_key_guard'], expected)
        self.assertFalse(self.engine.state['desired_running'])
        self.assertFalse(self.bridge.view['running'])
        self.assertEqual(self.engine.calls.count('start'), 1)
        self.bridge.applyConfig({'overlay_key_guard': {'keys': ['Ctrl+M']}})
        self.assertTrue(self.bridge.lastError)
        self.assertEqual(self.bridge.config['overlay_key_guard'], expected)

    def test_save_failure_restores_old_paused_runtime_without_overwrite(self):
        old = self.bridge.config
        path = self.root / 'settings.json'
        path.write_text('original-file', encoding='utf-8')
        with patch('squad_v2.qt_bridge.save', side_effect=OSError('write denied')):
            self.bridge.applyConfig({'events': {'bleeding': {'strength': 55}}})
            until(lambda: not self.bridge.busy)
        self.assertEqual(self.bridge.config, old)
        self.assertEqual(self.engine.cfg, old)
        self.assertEqual(path.read_text(), 'original-file')
        self.assertFalse(self.engine.state['desired_running'])
        self.assertIn('write denied', self.bridge.lastError)

    def test_mode_switch_preserves_challenge_and_debounces(self):
        self.engine.state['challenge_latched'] = True
        self.bridge.switchMode('vehicle')
        self.bridge.switchMode('infantry')
        until(lambda: not self.bridge.busy)
        self.assertEqual(self.bridge.view['mode'], 'vehicle')
        self.assertTrue(self.bridge.config['vehicle_local_enabled'])
        self.assertTrue(self.bridge.view['challengeLatched'])
        self.assertEqual(self.engine.calls.count('configure'), 1)
        self.assertNotIn('start', self.engine.calls)

    def test_submitted_channels_require_connection_epoch_and_fresh_receipt(self):
        self.transport.last_effective_meta['A'] = dict(value=32, epoch=2, timestamp=time.monotonic())
        time.sleep(.22)
        APP.processEvents()
        self.assertEqual(self.bridge.view['channelA'], '—')
        self.transport.last_effective_meta['A'] = dict(value=32, epoch=3, timestamp=time.monotonic())
        until(lambda: self.bridge.view['channelA'] == '32')
        self.bridge.action('stop')
        until(lambda: not self.bridge.busy)
        self.assertEqual(self.bridge.view['strength'], 0)
        self.assertEqual(self.bridge.view['channelA'], '—')
        self.transport.ready = False
        until(lambda: not self.bridge.view['phoneReady'])
        self.assertEqual(self.bridge.view['channelA'], '—')

    def test_requested_target_is_separate_from_limited_app_submission(self):
        self.engine.state.update(running=True, desired_running=True, feedback_armed=True,
                                 feedback=dict(active=True, event='bleeding', strength=90, waveform='bleeding'))
        self.transport.last_effective_meta['A'] = dict(value=65, epoch=3, timestamp=time.monotonic())
        until(lambda: self.bridge.view['strength'] == 90)
        self.assertEqual(self.bridge.view['channelA'], '65')
        self.assertEqual(self.bridge.view['limitA'], 65)
        self.assertIn('非实体设备读数', self.bridge.view['strengthExplanation'])
        self.transport.ready = False
        until(lambda: self.bridge.view['strength'] == 0)

    def test_combined_tags_expire_and_uncertain_is_never_normal(self):
        self.bridge.applyConfig({'suppression_enabled': True})
        until(lambda: self.bridge.config['suppression_enabled'] and not self.bridge.busy)
        generation = self.engine.state['generation']
        self.engine.state.update(status='不确定', running=True, desired_running=True,
            observations=dict(classes=['bleeding'], timestamp=time.monotonic(), generation=generation),
            suppression=dict(model=DEFAULTS['suppression_model'], model_ready=True,
                             state='present', frame_age_ms=10, score=.98))
        until(lambda: '流血' in self.bridge.view['tags'])
        self.assertIn('受压制（BETA）', self.bridge.view['tags'])
        self.assertEqual(self.bridge.view['status'], '运行中')
        self.engine.state['observations']['timestamp'] -= 5
        self.engine.state['suppression']['frame_age_ms'] = 5000
        until(lambda: not self.bridge.view['tags'])
        self.assertEqual(self.bridge.view['suppression']['state'], 'waiting')
        self.assertIsNone(self.bridge.view['suppression']['score'])

    def test_suppression_feedback_labels_use_raw_keys_and_do_not_mark_other_events(self):
        self.bridge.applyConfig(dict(suppression_enabled=True, suppression_feedback_enabled=True))
        until(lambda: self.bridge.config['suppression_feedback_enabled'] and not self.bridge.busy)
        self.engine.state.update(running=True, desired_running=True, feedback_armed=True)
        for event, label, tags in (
                ('suppression', '压制（BETA）', ['受压制（BETA）']),
                ('bleeding_suppression', '流血 + 压制（BETA）', ['流血', '受压制（BETA）']),
                ('bleeding', '流血', ['流血']), ('incap', '濒死', ['濒死']), ('death', '死亡', ['死亡'])):
            with self.subTest(event=event):
                self.engine.state['feedback'] = dict(active=True, event=event, strength=30, waveform='bleeding')
                self.engine.state['suppression'] = dict(model=DEFAULTS['suppression_model'], model_ready=True,
                    state='present' if 'suppression' in event else 'absent', frame_age_ms=0)
                until(lambda: self.bridge.view['currentFeedbackEvent'] == event)
                self.assertEqual(self.bridge.view['currentFeedbackLabel'], label)
                self.assertEqual(self.bridge.view['tags'], tags)

    def test_suppression_panel_follows_the_selected_model_lifecycle(self):
        self.assertEqual(self.bridge.view['suppression']['state'], 'disabled')
        self.bridge.applyConfig(dict(suppression_enabled=True, suppression_model='round11_e5'))
        until(lambda: self.bridge.view['suppression']['state'] == 'loading')
        self.engine.state['suppression'] = dict(model=DEFAULTS['suppression_model'], model_ready=True)
        self.assertEqual(self.bridge.view['suppression']['model'], 'round11_e5')
        self.engine.state['suppression'] = dict(model='round11_e5', state='error', reason='测试加载错误')
        until(lambda: self.bridge.view['suppression']['state'] == 'error')
        self.assertEqual(self.bridge.view['suppression']['detail'], '测试加载错误')
        self.engine.state['suppression'] = dict(model='round11_e5', model_ready=True)
        until(lambda: self.bridge.view['suppression']['state'] == 'ready')
        self.engine.state.update(desired_running=True, running=True)
        self.engine.state['suppression'].update(state='absent', frame_age_ms=2, score=.5)
        until(lambda: self.bridge.view['suppression']['state'] == 'absent')
        self.assertEqual(self.bridge.view['suppression']['score'], .5)

    def test_vehicle_view_uses_personal_evidence_and_ignores_suppression(self):
        self.bridge.applyConfig(dict(operation_mode='vehicle', suppression_enabled=True,
                                     suppression_feedback_enabled=True))
        until(lambda: self.bridge.view['mode'] == 'vehicle' and not self.bridge.busy)
        generation = self.engine.state['generation']
        self.engine.state.update(running=True, desired_running=True, feedback_armed=True,
            observations=dict(classes=['bleeding'], timestamp=time.monotonic(), generation=generation),
            suppression=dict(model=DEFAULTS['suppression_model'], model_ready=True, state='present', frame_age_ms=1),
            feedback=dict(active=True, event='suppression', strength=30, waveform='bleeding'),
            feedback_engine=dict(events=dict(bleeding=dict(confirmed=True, observable=True),
                                             incap=dict(confirmed=False, observable=True),
                                             death=dict(confirmed=False, observable=False))))
        until(lambda: self.bridge.view['personalRecognition']['state'] == 'tracking')
        current = self.bridge.view
        self.assertTrue(current['personalRecognition']['bleeding'])
        self.assertFalse(current['personalRecognition']['incap'])
        self.assertIsNone(current['personalRecognition']['death'])
        self.assertEqual(current['suppression']['state'], 'unavailable')
        self.assertFalse(current['suppression']['model_ready'])
        self.assertEqual(current['currentFeedbackEvent'], '')
        self.assertEqual(current['tags'], ['流血'])
        self.engine.state['observations']['timestamp'] -= 5
        until(lambda: self.bridge.view['personalRecognition']['state'] == 'waiting')
        self.assertIsNone(self.bridge.view['personalRecognition']['bleeding'])

    def test_prefix_preference_updates_choices_and_status_without_reconfiguring(self):
        path = self.root / 'ui_settings.json'
        self.bridge._preferences = UiPreferences(path)
        options = self.bridge.suppressionModels
        self.assertEqual([item['value'] for item in options], ['s00', 'round9_e5', 'round11_e5'])
        self.assertEqual([(item['p'], item['n'], item['recommended']) for item in options],
                         [('70.3%', '98.6%', True), ('87.4%', '98.8%', False), ('90.4%', '98.4%', False)])
        self.assertTrue(any('ASR' in warning for warning in options[0]['warnings']))
        for option in options[1:]:
            dust_warnings = [warning for warning in option['warnings'] if '射击地面' in warning]
            self.assertEqual(len(dust_warnings), 1)
            self.assertIn({'text': dust_warnings[0], 'warning': True}, option['guide'])
        self.assertEqual(self.bridge.view['suppression']['label'], '雷霆 2.0 · 平衡增强')
        self.bridge.setShowThunderPrefix(False)
        self.assertEqual([item['label'] for item in self.bridge.suppressionModels],
                         ['雷霆 1.0', '平衡增强', '高灵敏'])
        self.assertEqual(self.bridge.view['suppression']['label'], '平衡增强')
        self.assertFalse(UiPreferences(path).snapshot()['showThunderPrefix'])
        self.assertEqual(self.engine.calls, [])
        self.assertEqual(self.bridge.config['suppression_model'], 'round9_e5')

    def test_import_edit_and_select_custom_waveform_for_all_four_events(self):
        path = self.root / '示例.pulse'
        path.write_text('Dungeonlab+pulse:5,1,8=0,20,0,1,1/50-1,100-1', encoding='utf-8')
        imported = self.bridge.importWaveform(QUrl.fromLocalFile(str(path)))
        self.assertTrue(imported['ok'], imported['error'])
        waveform_id = imported['id']
        self.assertTrue(self.bridge.waveformDetails(waveform_id)['custom'])
        self.assertEqual(self.bridge.waveformDetails(waveform_id)['rows'][-1]['amplitude'], [0] * 4)
        edited = self.bridge.saveWaveform(waveform_id, '编辑后的示例',
                                         [dict(frequency=[10] * 4, amplitude=[50] * 4)])
        self.assertTrue(edited['ok'], edited['error'])
        self.assertEqual(edited['id'], waveform_id)
        custom_events = {}
        for index, event in enumerate(self.cfg['events'], 1):
            result = self.bridge.saveWaveform('', event, [dict(frequency=[10] * 4, amplitude=[index] * 4)])
            self.assertTrue(result['ok'], result['error'])
            custom_events[event] = {'waveform': result['id']}
        self.bridge.applyConfig(dict(suppression_waveform=waveform_id, events=custom_events))
        until(lambda: not self.bridge.busy and self.bridge.config['suppression_waveform'] == waveform_id)
        from squad_v2.config import load
        from squad_v2.waveforms import pulse_for
        saved = load(self.root / 'settings.json')
        self.assertEqual(pulse_for('suppression', {'waveform': saved['suppression_waveform']}),
                         ['0A0A0A0A32323232'])
        for index, (event, profile) in enumerate(saved['events'].items(), 1):
            self.assertEqual(profile['waveform'], custom_events[event]['waveform'])
            self.assertEqual(pulse_for(event, profile), ['0A0A0A0A' + f'{index:02X}' * 4])

    def test_vehicle_zero_and_missing_are_distinct(self):
        self.engine.state['vehicle'] = dict(hud_valid=True, components={
            'hull': dict(present=True, readable=True, ratio=0., eligible=True),
            'ammo': dict(present=True, readable=False, ratio=None)})
        until(lambda: self.bridge.view['components'][0]['value'] == '0%')
        parts = self.bridge.view['components']
        self.assertEqual(parts[1]['value'], '暂不可读')
        self.assertEqual(parts[2]['value'], '未显示')
        self.assertIsNone(parts[2]['ratio'])

    def test_preview_hidden_stops_conversion_and_latest_frame_is_bounded(self):
        self.bridge.setWindowVisible(False)
        self.engine.preview = np.zeros((48, 80, 3), np.uint8)
        time.sleep(.25)
        APP.processEvents()
        self.assertEqual(self.provider.conversions, 0)
        self.bridge.setWindowVisible(True)
        until(lambda: self.provider.conversions == 1)
        started = time.monotonic()
        while time.monotonic() - started < .51:
            self.engine.preview = np.ones((48, 80, 3), np.uint8)
            APP.processEvents()
            time.sleep(.01)
        self.assertLessEqual(self.provider.conversions, 7)
        self.bridge.setPreference('preview', False)
        until(lambda: not self.bridge.view['previewUrl'])
        count = self.provider.conversions
        time.sleep(.2)
        self.assertEqual(self.provider.conversions, count)

    def test_preview_is_scoped_and_uses_preview_only_notification(self):
        preview_signals = []
        view_signals = []
        self.bridge.previewChanged.connect(lambda: preview_signals.append(1))
        self.bridge.viewChanged.connect(lambda: view_signals.append(1))
        self.bridge._consume_event(dict(kind='images', preview='image://live/test-preview'))
        self.assertEqual(len(preview_signals), 1)
        self.assertEqual(view_signals, [])
        self.assertEqual(self.bridge.view['previewUrl'], 'image://live/test-preview')

        self.bridge.setWindowVisible(True)
        self.bridge.setPreviewVisible(True)
        conversions_before = self.provider.conversions
        self.engine.preview = np.zeros((48, 80, 3), np.uint8)
        until(lambda: self.provider.conversions > conversions_before
              and self.bridge.view['previewUrl'] == self.bridge.previewUrl)

        self.bridge.setPreviewVisible(False)
        before = self.provider.conversions
        for index in range(8):
            self.engine.preview = np.full((48, 80, 3), index, np.uint8)
            time.sleep(.05)
            APP.processEvents()
        self.assertEqual(self.provider.conversions, before)
        self.bridge.setPreviewVisible(True)
        until(lambda: self.provider.conversions > before)
        self.assertEqual(self.bridge.config['preview'], self.cfg['preview'])

    def test_real_qr_provider_uses_transport_url(self):
        self.bridge.applyConfig({'lan_ip': '192.168.0.2'})
        until(lambda: not self.bridge.busy)
        until(lambda: bool(self.bridge.view['qrUrl']))
        self.assertEqual(self.bridge._qr_value, self.transport.qr_url('192.168.0.2'))
        size = QSize()
        image = self.provider.requestImage('qr?1', size, QSize())
        self.assertGreater(image.width(), 100)
        self.assertEqual(image.size(), size)

    def test_diagnostics_redact_pair_code_and_exclude_token_file(self):
        self.bridge.applyConfig({'vehicle_share': {'pair_code': 'private-entered-code'}})
        until(lambda: not self.bridge.busy)
        logging.warning('pair_code=private-entered-code; token=do-not-export')
        path = self.root / 'diagnostics.zip'
        self.bridge.exportDiagnostics(str(path))
        until(lambda: not self.bridge.busy)
        with zipfile.ZipFile(path) as archive:
            exported = '\n'.join(archive.read(name).decode('utf-8') for name in archive.namelist())
            self.assertFalse(any('api_token' in name for name in archive.namelist()))
        self.assertNotIn('private-entered-code', exported)
        self.assertNotIn('private-pair-code', exported)
        self.assertNotIn('do-not-export', exported)
        self.assertIn('REDACTED', exported)
        self.assertEqual(json.loads((self.root / 'settings.json').read_text())['vehicle_share']['pair_code'], '')

    def test_shutdown_waits_off_gui_until_all_services_close(self):
        complete = []
        self.bridge.shutdownComplete.connect(lambda: complete.append(True))
        self.engine.close_gate = threading.Event()
        started = time.perf_counter()
        self.bridge.shutdown()
        self.assertLess(time.perf_counter() - started, .1)
        until(lambda: 'close_enter' in self.engine.calls)
        self.assertEqual(complete, [])
        self.engine.close_gate.set()
        until(lambda: bool(complete))
        self.assertTrue(self.transport.closed)
        self.assertFalse(self.bridge._monitor.is_alive())

    def test_pure_receiver_never_enumerates_devices_or_targets(self):
        self.bridge.applyConfig(dict(operation_mode='vehicle', vehicle_role='gunner', gunner_receive_only=True))
        until(lambda: not self.bridge.busy)
        with (patch('squad_v2.win32.windows', side_effect=AssertionError('enumerated')),
              patch('squad_v2.win32.adapters', side_effect=AssertionError('enumerated'))):
            self.bridge.action('refresh_targets')
            until(lambda: not self.bridge.busy)
            self.bridge.action('refresh_devices')
            until(lambda: not self.bridge.busy)
        self.assertEqual(self.bridge.targets, [])
        self.assertEqual(self.bridge.devices, [])
        self.assertTrue(self.bridge.view['pure'])
        self.assertIn('不判断', self.bridge.view['sourceCaption'])

    def test_offline_permissions_never_mutate(self):
        with patch('squad_v2.firewall_access.authorize', side_effect=AssertionError('mutated')):
            self.bridge.action('permissions_install')
        self.assertIn('离线', self.bridge.lastError)

    def test_older_cached_generation_cannot_restore_feedback_after_mode_change(self):
        cached = copy.deepcopy(self.engine.state)
        cached.update(status='运行中', running=True, desired_running=True, feedback_armed=True,
                      feedback=dict(active=True, strength=90, event='bleeding', waveform='bleeding'))
        self.engine.generation = 0
        def configure(cfg):
            self.engine.cfg = copy.deepcopy(cfg)
            self.engine.generation += 1
        with (patch.object(self.engine, 'status', return_value=cached),
              patch.object(self.engine, 'configure', side_effect=configure)):
            self.bridge.switchMode('vehicle')
            until(lambda: not self.bridge.busy)
            self.assertEqual(self.bridge.view['mode'], 'vehicle')
            self.assertEqual(self.bridge.view['strength'], 0)
            self.assertFalse(self.bridge.view['running'])

    def test_expired_transport_request_cannot_remain_current_target(self):
        self.engine.state.update(running=True, desired_running=True, feedback_armed=True,
            feedback=dict(active=True, event='bleeding', strength=90, waveform='bleeding'))
        evidence = dict(ready=True, paired=True, epoch=3, request_evidence=True,
            request=dict(strength=90, event='bleeding', waveform='bleeding', epoch=3,
                         timestamp=time.monotonic(), expires=time.monotonic() + 10))
        with patch.object(self.bridge, '_transport_snapshot', side_effect=lambda: copy.deepcopy(evidence)):
            until(lambda: self.bridge.view['strength'] == 90)
            evidence['request']['expires'] = 0
            until(lambda: self.bridge.view['strength'] == 0)

    def test_export_is_background_and_safety_stop_is_queued_without_ui_wait(self):
        gate = threading.Event()
        entered = threading.Event()
        def export(*args):
            entered.set()
            gate.wait(3)
            return {'path': 'offline-export.txt'}
        try:
            with patch.object(self.bridge, '_export', side_effect=export):
                self.bridge.exportLogs(str(self.root / 'logs.txt'))
                until(entered.is_set)
                started = time.perf_counter()
                self.bridge.action('stop')
                self.assertLess(time.perf_counter() - started, .1)
                self.assertEqual(self.bridge.view['strength'], 0)
                gate.set()
                until(lambda: not self.bridge.busy)
            self.assertIn('stop', self.engine.calls)
        finally:
            gate.set()

    def test_blocking_finalizer_finishes_after_event_loop_is_stopped(self):
        self.assertTrue(self.bridge.close_blocking())
        self.assertTrue(self.engine.closed)
        self.assertTrue(self.transport.closed)
        self.assertFalse(self.bridge._worker.is_alive())

    def test_preview_preference_can_enable_imported_disabled_preview_without_reconfigure(self):
        self.engine.cfg['preview'] = False
        self.bridge._cfg['preview'] = False  # Imported legacy display-only setting.
        self.bridge.setPreference('preview', False)
        until(lambda: not self.bridge.busy)
        before = list(self.engine.calls)
        self.bridge.setPreference('preview', True)
        until(lambda: not self.bridge.busy)
        self.assertTrue(self.engine.cfg['preview'])
        self.assertEqual(self.engine.calls, before)
        self.engine.preview = np.ones((20, 30, 3), np.uint8)
        until(lambda: bool(self.bridge.view['previewUrl']))

    def test_cancelled_export_preserves_existing_destination_and_removes_partial(self):
        path = self.root / 'old-export.txt'
        path.write_text('preserved', encoding='utf-8')
        self.bridge._export_cancel.set()
        with self.assertRaisesRegex(RuntimeError, '导出已取消'):
            self.bridge._export(path, True)
        self.assertEqual(path.read_text(), 'preserved')
        self.assertEqual(list(self.root.glob('*.tmp')), [])

    def test_sharing_observation_can_explicitly_arm_own_feedback(self):
        self.bridge.applyConfig({'operation_mode': 'vehicle', 'vehicle_role': 'driver',
                                 'vehicle': {'feedback_enabled': True}})
        until(lambda: not self.bridge.busy)
        self.engine.state.update(running=True, desired_running=True, feedback_armed=False)
        until(lambda: self.bridge.view['canArmFeedback'])
        self.assertTrue(self.bridge.view['canStart'])
        self.assertFalse(self.bridge.view['feedbackArmed'])
        self.bridge.action('start')
        until(lambda: not self.bridge.busy)
        self.assertTrue(self.bridge.view['feedbackArmed'])
        self.assertFalse(self.bridge.view['canArmFeedback'])


class LogTests(unittest.TestCase):
    def test_bounded_rows_and_redaction(self):
        handler = RecentLogHandler(1000)
        for index in range(1100):
            handler.emit(logging.LogRecord('test', logging.WARNING, '', 1,
                'token=secret pair_code=private %s', (index,), None))
        rows = handler.snapshot()
        self.assertEqual(len(rows), 1000)
        self.assertEqual(rows[0]['seq'], 101)
        self.assertNotIn('token=secret', rows[-1]['text'])
        self.assertEqual(rows[-1]['level'], 'WARNING')


class PureLifecycleTests(unittest.TestCase):
    def test_real_engine_pure_lifecycle_has_no_model_or_capture(self):
        from squad_v2.engine import Engine as RealEngine
        cfg = copy.deepcopy(DEFAULTS)
        cfg.update(operation_mode='vehicle', vehicle_role='gunner', gunner_receive_only=True)
        transport = Transport()
        transport.ready = False
        with tempfile.TemporaryDirectory() as temporary:
            with (patch.dict(os.environ, SQUAD_DATA_DIR=temporary),
                  patch('squad_v2.inference.Detector', side_effect=AssertionError('model loaded')),
                  patch('squad_v2.capture.Capture', side_effect=AssertionError('capture created')),
                  patch('squad_v2.win32.adapters', side_effect=AssertionError('GPU enumerated')),
                  patch('squad_v2.win32.windows', side_effect=AssertionError('windows enumerated'))):
                engine = RealEngine(cfg, transport)
                bridge = Bridge(cfg, LiveImageProvider(), Preferences(), offline=True,
                                services=dict(engine=engine, transport=transport),
                                config_path=Path(temporary) / 'settings.json')
                try:
                    until(lambda: bridge.view['canStart'])
                    self.assertFalse(engine.desired)
                    bridge.action('start')
                    until(lambda: bridge.view['running'])
                    self.assertIsNone(engine.detector)
                    self.assertIsNone(engine.capture)
                    self.assertEqual(bridge.view['strength'], 0)
                    self.assertFalse(engine.output_armed)
                    bridge.action('stop')
                    until(lambda: not bridge.busy)
                    self.assertFalse(engine.desired)
                finally:
                    bridge.shutdown()
                    until(lambda: bridge._closed)
                    self.assertFalse(engine.thread.is_alive())
                    self.assertFalse(engine.lease_thread.is_alive())


class TransportEvidenceTests(unittest.TestCase):
    def test_read_only_request_evidence_does_not_schedule_output(self):
        from squad_v2.transport import Standalone
        transport = Standalone(copy.deepcopy(DEFAULTS))
        transport.ready = True
        transport.ws = object()
        profile = dict(strength=65, duration=.4, waveform='bleeding', _event='suppression')
        with patch.object(transport, 'request', return_value=True) as request:
            self.assertTrue(transport.continuous_begin('a' * 32, 4, profile, 'A'))
            evidence = transport.ui_status()['request']
            self.assertEqual(evidence['strength'], 65)
            self.assertEqual(evidence['event'], 'suppression')
            self.assertEqual(evidence['generation'], 4)
            self.assertTrue(transport.continuous_renew('a' * 32, 4))
            self.assertGreaterEqual(transport.ui_status()['request']['expires'], evidence['expires'])
            self.assertTrue(transport.continuous_cancel('a' * 32, 4))
            self.assertIsNone(transport.ui_status()['request'])
            self.assertTrue(transport.submit('bleeding', profile, 'A'))
            self.assertEqual(transport.ui_status()['request']['strength'], 65)
            self.assertTrue(transport.stop())
            self.assertIsNone(transport.ui_status()['request'])
            self.assertEqual(request.call_count, 5)


if __name__ == '__main__':
    unittest.main()
