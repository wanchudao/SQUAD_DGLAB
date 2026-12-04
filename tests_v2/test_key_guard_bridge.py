"""Protection gating uses live capture identity; never installs an OS hook."""
import copy,time,unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from squad_v2.config import DEFAULTS
from squad_v2.qt_bridge import Bridge

class GuardBridgeTests(unittest.TestCase):
    def setUp(self):
        self.cfg=copy.deepcopy(DEFAULTS);self.cfg['overlay_key_guard']={'enabled':True,'keys':['F3','Tab']}
        self.guard=Mock();self.guard.status.return_value={'installed':False,'active':False,'reason':'等待','error':''}
        self.bridge=SimpleNamespace(_services={'key_guard':self.guard},_cfg=self.cfg,_closing=False,_transition='',_guard_log_state=None)
        self.frame=SimpleNamespace(timestamp=time.monotonic(),generation=4,source='window:test')
        self.target={'hwnd':101,'pid':202,'process':'SquadGame-Win64-Shipping.exe'}
        self.capture=SimpleNamespace(target=self.target,read=lambda:(self.frame,''))
        self.engine=SimpleNamespace(capture=self.capture)
        self.state={'generation':4,'observations':{'source':'window:test'}}
        self.current=dict(self.target,minimized=False)
    def update(self):
        with patch('squad_v2.win32.window_info',return_value=self.current):
            Bridge._update_key_guard(self.bridge,self.engine,self.state,{'ready':True})
        return self.guard.update.call_args
    def test_only_fresh_current_squad_target_can_receive_permission(self):
        args=self.update();self.assertEqual(args.args[2],{'hwnd':101,'pid':202});self.assertTrue(args.kwargs['allow'])
        for changed in ({'pid':999},{'process':'browser.exe'},{'minimized':True}):
            self.current=dict(self.target,minimized=False,**changed) if 'minimized' not in changed else dict(self.target,**changed)
            args=self.update();self.assertFalse(args.kwargs['allow']);self.assertIsNone(args.args[2])
    def test_expired_frame_and_wrong_generation_or_source_release_keys(self):
        for field,value in (('timestamp',time.monotonic()-2),('generation',3),('source','old')):
            old=getattr(self.frame,field);setattr(self.frame,field,value)
            self.assertFalse(self.update().kwargs['allow']);setattr(self.frame,field,old)
    def test_disabled_pure_and_transition_do_not_resolve_target(self):
        for key,value in (('overlay_key_guard',{'enabled':False,'keys':[]}),):
            self.cfg[key]=value
            with patch('squad_v2.win32.window_info',side_effect=AssertionError('must not query')):
                Bridge._update_key_guard(self.bridge,self.engine,self.state,{'ready':True})
            self.assertFalse(self.guard.update.call_args.kwargs['allow'])
        self.cfg['overlay_key_guard']['enabled']=True;self.bridge._transition='已停止'
        self.assertFalse(self.update().kwargs['allow']);self.guard.clear.assert_called()
    def test_stop_during_snapshot_update_revokes_that_lease(self):
        self.guard.update.side_effect=lambda *a,**k:setattr(self.bridge,'_transition','正在停止')
        self.update();self.guard.clear.assert_called_with('暂停、停止或设置切换，按键全部放行')
    def test_ui_transition_clears_protection_synchronously(self):
        self.bridge._channel_floor=0;self.bridge._view={};self.bridge.provider=Mock();self.bridge.viewChanged=Mock()
        self.bridge.previewChanged = Mock()
        Bridge._mark_transition(self.bridge,'停止中')
        self.guard.clear.assert_called_with('暂停、停止或设置切换，按键全部放行')
        self.bridge.previewChanged.emit.assert_called_once()
        self.assertFalse(self.bridge._view['running'])

    def test_hidden_unrequested_overlay_failure_does_not_create_error_loop(self):
        self.bridge._ui={'mini':False};self.bridge.setPreference=Mock();self.bridge._set_error=Mock()
        Bridge._mini_failed(self.bridge,'test failure')
        self.bridge.setPreference.assert_not_called();self.bridge._set_error.assert_not_called()

    def test_visible_overlay_failure_turns_off_preference_and_reports_error(self):
        self.bridge._ui={'mini':True};self.bridge.setPreference=Mock();self.bridge._set_error=Mock()
        Bridge._mini_failed(self.bridge,'test failure')
        self.bridge.setPreference.assert_called_once_with('mini',False)
        self.bridge._set_error.assert_called_once_with('悬浮窗已关闭：test failure')

if __name__=='__main__':unittest.main()
