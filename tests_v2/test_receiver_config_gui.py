"""Offline receiver startup/config/UI checks: no capture, network or device services."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from squad_v2 import config, gui
from squad_v2.plugin import host_config


class ReceiverConfigTests(unittest.TestCase):
    def test_default_remains_normal_and_switch_is_strict_bool(self):
        self.assertFalse(config.DEFAULTS['gunner_receive_only'])
        for value in (1, 'true', None):
            cfg=copy.deepcopy(config.DEFAULTS);cfg['gunner_receive_only']=value
            with self.assertRaises(ValueError):config.validate(cfg)
        cfg=copy.deepcopy(config.DEFAULTS)
        cfg.update(operation_mode='vehicle', vehicle_role='gunner', gunner_receive_only=True)
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'settings.json';config.save(cfg,path)
            self.assertTrue(config.load(path)['gunner_receive_only'])
            legacy=copy.deepcopy(cfg);legacy['vehicle_share']['pair_code']='old-session-secret'
            path.write_text(json.dumps(legacy),encoding='utf8')
            self.assertEqual(config.load(path)['vehicle_share']['pair_code'],'')
            self.assertNotIn('old-session-secret',path.read_text(encoding='utf8'))

    def test_schema7_inherited_read_only_and_no_pairing_secret_written(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{'LOCALAPPDATA':d},clear=False), patch.object(sys,'argv',['app']):
            os.environ.pop('SQUAD_DATA_DIR',None)
            src=Path(d)/'SQUAD_DGLAB_SharedVehicle_rc5'/'desktop'/'settings.json'
            src.parent.mkdir(parents=True)
            old=copy.deepcopy(config.DEFAULTS);old.pop('gunner_receive_only')
            old.update(operation_mode='vehicle',vehicle_role='driver',driver_local_personal=True,suppression_strength=47)
            old['vehicle']['feedback_enabled']=True
            old['vehicle_share'].update(enabled=True,pair_code='ephemeral-must-not-copy')
            original=json.dumps(old);src.write_text(original,encoding='utf8')
            standard=Path(d)/'SQUAD_DGLAB_UI_rc6_3'/'desktop'/'settings.json'
            standard.parent.mkdir(parents=True)
            standard.write_text('standard profile', encoding='utf8')
            cfg=config.load()
            self.assertEqual(standard.read_text(encoding='utf8'), 'standard profile')
            self.assertFalse(cfg['gunner_receive_only'])
            self.assertEqual(cfg['vehicle_role'],'driver');self.assertTrue(cfg['driver_local_personal'])
            self.assertEqual(cfg['suppression_strength'],47);self.assertTrue(cfg['vehicle']['feedback_enabled'])
            self.assertEqual(src.read_text(encoding='utf8'),original)
            out=Path(d)/'SQUAD_DGLAB_Infantry2K_exp3'/'desktop'
            self.assertTrue(list(out.glob('settings.v7.backup.*.json')))
            for path in out.glob('*.json'):
                self.assertNotIn('ephemeral-must-not-copy',path.read_text(encoding='utf8'))
            self.assertIn('手动开始',config.MIGRATION_NOTICE)

    def test_launcher_forces_pure_before_ui_and_keeps_driver_profile_separate(self):
        cfg=copy.deepcopy(config.DEFAULTS)
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{'SQUAD_DATA_DIR':d}), patch.object(sys,'argv',['app','--receive-only']), patch.object(gui,'load',return_value=cfg):
            result=gui.startup_config()
            self.assertTrue(gui.receive_only(result));self.assertTrue(result['vehicle_share']['enabled'])
            self.assertEqual(config.user_dir(),Path(d)/'desktop_receiver')
            self.assertFalse(cfg['gunner_receive_only']);self.assertEqual(cfg['vehicle_role'],'local')
        with patch.object(sys,'argv',['app']),patch.object(gui,'load',return_value=cfg):
            self.assertFalse(gui.receive_only(gui.startup_config()))

    def test_host_pure_does_not_require_monitor_and_never_enables_vehicle_output(self):
        with patch('squad_v2.win32.monitors',side_effect=AssertionError('no source enumeration')):
            cfg=host_config(dict(operation_mode='vehicle',vehicle_role='gunner',gunner_receive_only=True,capture_mode='monitor',vehicle_feedback_enabled=True))
        self.assertTrue(gui.receive_only(cfg));self.assertFalse(cfg['vehicle']['feedback_enabled'])


class ReceiverDesktopTests(unittest.TestCase):
    def test_full_pure_desktop_no_game_or_adapter_enumeration_and_no_stale_preview(self):
        cfg=copy.deepcopy(config.DEFAULTS)
        cfg.update(operation_mode='vehicle',vehicle_role='gunner',gunner_receive_only=True)
        original_init=tk.Tk.__init__
        def hidden_init(window,*args,**kwargs):
            original_init(window,*args,**kwargs);window.withdraw()
        with patch.object(tk.Tk,'__init__',hidden_init), \
             patch.object(gui.win32,'adapters',side_effect=AssertionError('no GPU enumeration')), \
             patch.object(gui.win32,'windows',side_effect=AssertionError('no window enumeration')), \
             patch.object(gui.win32,'monitors',side_effect=AssertionError('no monitor enumeration')), \
             patch.object(gui,'lan_addresses',return_value=[]),patch.object(gui,'event_log'), \
             patch.object(gui.Image,'fromarray',side_effect=AssertionError('no local preview')):
            window=gui.Desktop(cfg)
            try:
                self.assertEqual(str(window.mode_combo['state']),'disabled')
                self.assertIn('无需选择',window.target.get())
                self.assertEqual(window.adapters,[])
                self.assertFalse(window.permission_panel.has_queried)
                status=dict(status='纯接收 · 仅观察',error='',model_ready=True,source='',size=None,device='',latency_ms=None)
                window.engine=SimpleNamespace(status=lambda:status,pairing_info=lambda:{},preview=object())
                window.transport=SimpleNamespace(ready=False,paired=False,qr_url=lambda _: '')
                window.poll()
                self.assertEqual(str(window.start_button['state']),'disabled')
                self.assertIsNone(window.photo)
                self.assertIn('无本机画面',window.details.get())
                self.assertIn('无需本机游戏',window.vehicle_status.get())
                canvas_text=[window.canvas.itemcget(item,'text') for item in window.canvas.find_all()]
                self.assertTrue(any('不采集本机画面' in text for text in canvas_text))
                window.transport.ready=True;window.poll()
                self.assertEqual(str(window.start_button['state']),'normal')
                window.vehicle_role.set('驾驶员分享')
                self.assertFalse(window.gunner_receive_only.get())
                self.assertEqual(str(window.receiver_check['state']),'disabled')
            finally:window.destroy()


if __name__=='__main__':unittest.main()
