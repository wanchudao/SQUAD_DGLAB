import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from squad_v2 import config
from squad_v2.gui import Desktop
from squad_v2.plugin import HostTransport, host_config
from squad_v2.vehicle_config import defaults

class VehicleConfigGuiTests(unittest.TestCase):
    def test_v5_migration_preserves_thunder_and_backs_up_once(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'settings.json';old=copy.deepcopy(config.DEFAULTS)
            old.pop('vehicle');old.pop('operation_mode');old['schema_version']=5
            old.update(suppression_enabled=True,suppression_feedback_enabled=True,suppression_strength=37,suppression_blend='sum')
            original=json.dumps(old);path.write_text(original,encoding='utf8')
            new=config.load(path=path,legacy=Path(d)/'missing.ini')
            self.assertEqual(new['schema_version'],7);self.assertEqual(new['operation_mode'],'infantry')
            self.assertEqual(new['vehicle'],defaults());self.assertFalse(new['vehicle']['feedback_enabled'])
            self.assertTrue(new['suppression_enabled']);self.assertTrue(new['suppression_feedback_enabled'])
            self.assertEqual(new['suppression_strength'],37);self.assertEqual(new['suppression_blend'],'sum')
            backups=list(Path(d).glob('settings.v5.backup.*.json'))
            self.assertEqual(len(backups),1);self.assertEqual(backups[0].read_text(encoding='utf8'),original)
            self.assertEqual(config.load(path=path),new);self.assertEqual(len(list(Path(d).glob('settings.v5.backup.*.json'))),1)

    def test_independent_dir_inherits_valid_thunder_read_only(self):
        with tempfile.TemporaryDirectory() as d, patch.dict('os.environ',{'LOCALAPPDATA':d},clear=False):
            import os
            os.environ.pop('SQUAD_DATA_DIR',None);root=Path(d)
            src=root/'SQUAD_DGLAB_Thunder'/'desktop'/'settings.json';src.parent.mkdir(parents=True)
            old=copy.deepcopy(config.DEFAULTS);old['schema_version']=5;old.pop('vehicle');old.pop('operation_mode')
            old['suppression_strength']=44;blob=json.dumps(old);src.write_text(blob,encoding='utf8')
            c=config.load();self.assertEqual(c['suppression_strength'],44);self.assertEqual(c['operation_mode'],'infantry')
            self.assertEqual(src.read_text(encoding='utf8'),blob)
            self.assertTrue((root/'SQUAD_DGLAB_Infantry2K_exp3'/'desktop'/'settings.inherited.backup.json').is_file())
            os.environ['SQUAD_DATA_DIR']=str(root/'override');self.assertEqual(config.user_dir(),root/'override'/'desktop')

    def test_vehicle_format_does_not_render_null_as_zero(self):
        text=Desktop.format_vehicle({'hud_valid':True,'components':{'hull':{'ratio':None},'engine':{'ratio':.48}}})
        self.assertIn('车体 不可读',text);self.assertIn('发动机 可见48%',text);self.assertNotIn('车体 可见0%',text)
        self.assertIn('等待有效画面',Desktop.format_vehicle({'hud_valid':False,'components':{'hull':{'ratio':0}}}))

    def test_host_vehicle_observation_forced_off_and_vehicle_events_blocked(self):
        c=host_config({'operation_mode':'vehicle','vehicle_feedback_enabled':True,'vehicle':{'feedback_enabled':True}})
        self.assertEqual(c['operation_mode'],'vehicle');self.assertFalse(c['vehicle']['feedback_enabled'])
        class Socket:
            def __init__(self):self.messages=[]
            def send(self,x):self.messages.append(x)
        ws=Socket();t=HostTransport(ws);t.ready=True;t.data={'operation_mode':'vehicle'}
        self.assertFalse(t.submit('vehicle_damage',{'duration':1},'A'));self.assertEqual(ws.messages,[])
        self.assertTrue(t.submit('bleeding',{'duration':1},'A'));self.assertEqual(len(ws.messages),1)

if __name__=='__main__':unittest.main()
