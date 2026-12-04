"""Dedicated launcher presets do not start capture, sharing or feedback."""
import copy,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from squad_v2 import config
from squad_v2.qt_runner import startup_config

class Entries(unittest.TestCase):
    def test_driver_preset_is_share_only_without_feedback(self):
        cfg=copy.deepcopy(config.DEFAULTS)
        cfg['vehicle']['feedback_enabled']=True
        cfg['suppression_enabled']=cfg['suppression_feedback_enabled']=True
        with patch('sys.argv',['program','--driver-share']),patch('squad_v2.qt_runner.load',return_value=cfg):
            result=startup_config()
        self.assertEqual(result['operation_mode'],'vehicle');self.assertEqual(result['vehicle_role'],'driver')
        self.assertTrue(result['vehicle_share']['enabled'])
        self.assertFalse(result['vehicle']['feedback_enabled']);self.assertFalse(result['driver_local_personal'])
        self.assertFalse(result['suppression_enabled']);self.assertFalse(result['suppression_feedback_enabled'])
        self.assertTrue(cfg['vehicle']['feedback_enabled'])
        config.validate(result)
    def test_receiver_preset_remains_pure(self):
        with patch('sys.argv',['program','--receive-only']),patch('squad_v2.qt_runner.load',return_value=copy.deepcopy(config.DEFAULTS)):
            result=startup_config()
        self.assertEqual(result['vehicle_role'],'gunner');self.assertTrue(result['gunner_receive_only'])
        self.assertTrue(result['vehicle_share']['enabled']);config.validate(result)
    def test_roles_have_separate_data_directories(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict('os.environ',{'SQUAD_DATA_DIR':tmp}):
            with patch('sys.argv',['program','--driver-share']):driver=config.user_dir()
            with patch('sys.argv',['program','--receive-only']):receiver=config.user_dir()
            with patch('sys.argv',['program']):normal=config.user_dir()
            self.assertEqual(driver,Path(tmp)/'desktop_driver')
            self.assertEqual(receiver,Path(tmp)/'desktop_receiver')
            self.assertEqual(normal,Path(tmp)/'desktop')
    def test_conflicting_roles_rejected_before_loading_config(self):
        with patch('sys.argv',['program','--receive-only','--driver-share']),patch('squad_v2.qt_runner.load') as load:
            with self.assertRaises(ValueError):startup_config()
            load.assert_not_called()
