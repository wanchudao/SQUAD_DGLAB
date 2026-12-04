"""Offline transport/permission regressions. Never elevate or change firewall rules."""
import base64
import copy
import ctypes
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from squad_v2.config import DEFAULTS, load, validate
from squad_v2 import firewall_access as fw
from squad_v2.plugin import HostTransport, host_config
from squad_v2.transport import Standalone
from squad_v2.waveforms import _builtins, catalog, pulse_for


class WaveformTest(unittest.TestCase):
    def test_all_official_templates_and_originals_are_valid(self):
        # Count the shipped built-ins, not whichever custom library the current
        # user profile happens to contain.
        items = _builtins()
        self.assertEqual(len(items), 19)
        self.assertEqual(sum(x['source'].startswith('DG-LAB') for x in items.values()), 16)
        old = json.loads((Path(__file__).resolve().parents[1]/'runtime/waveforms.json').read_text(encoding='utf-8'))
        for event in DEFAULTS['events']:
            self.assertEqual(pulse_for(event, {}), old[event])

    def test_rc1_configuration_keeps_strength_duration_and_waveforms(self):
        c = copy.deepcopy(DEFAULTS)
        for item in c['events'].values():
            item.pop('waveform')
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'settings.json'
            original = json.dumps(c)
            path.write_text(original, encoding='utf-8')
            result = load(path)
            self.assertEqual(path.read_text(encoding='utf-8'), original)
            for event in c['events']:
                self.assertEqual(result['events'][event], dict(c['events'][event], waveform=event))

    def test_selected_waveform_reaches_transport_without_changing_strength(self):
        client = Standalone(copy.deepcopy(DEFAULTS))
        client.ready = True
        client.request = Mock(return_value=True)
        profile = dict(strength=12, duration=2.5, waveform='official_combo')
        self.assertTrue(client.submit('bleeding', profile, 'B'))
        client.request.assert_called_once_with(dict(type='action', channel='B', strength=12,
            duration=2.5, pulse=catalog()['official_combo']['pulse']), output_scope=client._output_scope())
        for key in ('garbage', '', None, [], True):
            c = copy.deepcopy(DEFAULTS)
            c['events']['death']['waveform'] = key
            with self.assertRaises(ValueError): validate(c)

    def test_host_event_presets_and_legacy_fallback(self):
        ws = Mock()
        transport = HostTransport(ws)
        transport.ready = True
        transport.data = dict(preset='共同预设', bleeding_preset='流血预设', incap_preset='倒地预设')
        for event, expected in [('bleeding','流血预设'),('incap','倒地预设'),('death','共同预设')]:
            transport.submit(event, dict(duration=2), 'A')
            message = json.loads(ws.send.call_args.args[0])
            self.assertEqual(message['preset'], expected)
            self.assertEqual(message['action'], 'both')
        transport.data = {}
        transport.submit('death', dict(duration=2), 'both')
        self.assertEqual(json.loads(ws.send.call_args.args[0])['action'], 'strength')
        with self.assertRaises(ValueError): host_config({'death_preset': []})


class FirewallTest(unittest.TestCase):
    def test_scope_and_ownership_never_target_reference_project(self):
        node = Path("C:/SQUAD '$HOME $(echo bad)/node.exe")
        p = fw.policy(node)
        self.assertEqual(p['profile'], 'Private')
        self.assertEqual(p['remote_address'], 'LocalSubnet')
        self.assertEqual(p['name'], fw.policy(str(node).upper())['name'])
        self.assertTrue(p['name'].startswith('SQUAD_DGLAB_'))
        for operation in fw.OPERATIONS:
            script = fw.mutation_script(node, operation)
            self.assertIn('$a[0].Program -ine $program', script)
            self.assertIn('$r.Group -cne $group', script)
            self.assertIn('-Name $name', script)
            for text in ('HELLDIVER', 'Set-NetFirewallProfile', '-DisplayGroup', 'netsh', 'Public', 'Domain'):
                self.assertNotIn(text, script)
            if operation == 'configure':
                self.assertIn("Profile='Private'", script)
                self.assertIn("RemoteAddress='LocalSubnet'", script)
                self.assertNotIn('Remove-NetFirewallRule', script)
            else:
                self.assertNotIn('New-NetFirewallRule', script)

    def test_frozen_helper_derives_own_node_and_rejects_external_node(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            node=root/'_internal/runtime/node/node.exe'
            node.parent.mkdir(parents=True)
            node.touch()
            with patch.object(fw.sys,'frozen',True,create=True), patch.object(fw.sys,'executable',str(root/'SQUAD_DGLAB.exe')):
                with patch('squad_v2.config.resources',return_value=root/'_internal'):
                    self.assertEqual(fw.bundled_node(), node.resolve())
                with patch('squad_v2.config.resources',return_value=root/'other'):
                    with self.assertRaises(fw.FirewallError): fw.bundled_node()
        with patch.object(fw.sys,'frozen',False,create=True):
            with self.assertRaises(fw.FirewallError): fw.bundled_node()

    def test_invalid_operation_and_non_admin_never_mutate(self):
        with patch.object(fw,'run_powershell') as run:
            for op in ('all', '', None):
                with self.assertRaises(ValueError): fw.authorize(op)
                self.assertEqual(fw.run_helper(op), 50)
            with patch.object(fw,'bundled_node',return_value=Path('C:/own/node.exe')), patch.object(fw.ctypes.windll.shell32,'IsUserAnAdmin',return_value=False):
                self.assertEqual(fw.run_helper('configure'), 5)
            run.assert_not_called()

    def test_encoded_command_and_query_validation(self):
        with patch.object(fw,'_powershell_path',return_value=Path('powershell.exe')), patch.object(fw.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='{"present":false}',stderr='')) as run:
            fw.run_powershell('中文 literal $value')
            args,kwargs=run.call_args
            self.assertEqual(base64.b64decode(args[0][-1]).decode('utf-16-le'),'中文 literal $value')
            self.assertEqual(kwargs['timeout'], 30)
            self.assertNotIn('shell',kwargs)
        with patch.object(fw,'bundled_node',return_value=Path('C:/own/node.exe')), patch.object(fw,'run_powershell',return_value={'present':False}):
            with self.assertRaises(fw.FirewallError): fw.query_status()

    def test_helper_dispatch_bypasses_gui_model_relay_and_log(self):
        import desktop
        with patch.object(desktop.sys,'argv',['SQUAD_DGLAB.exe','--firewall-helper','configure']), patch.object(fw,'run_helper',return_value=5) as helper, patch.object(desktop,'RotatingFileHandler',side_effect=AssertionError('Main application started')):
            with self.assertRaises(SystemExit) as result: desktop.main()
            self.assertEqual(result.exception.code,5)
            helper.assert_called_once_with('configure')

    def test_uac_cancel_is_not_success(self):
        call=Mock(return_value=False)
        shell=SimpleNamespace(ShellExecuteExW=call)
        kernel=SimpleNamespace(**{name:Mock() for name in ('WaitForSingleObject','GetExitCodeProcess','CloseHandle')})
        def dll(name, **kwargs): return shell if name=='shell32' else kernel
        with patch.object(fw,'bundled_node',return_value=Path('C:/own/node.exe')), patch.object(fw.ctypes,'WinDLL',side_effect=dll), patch.object(fw.ctypes,'get_last_error',return_value=1223):
            with self.assertRaises(fw.AuthorizationCancelled): fw.authorize('configure')
        kernel.WaitForSingleObject.assert_not_called()

    def test_powershell_mutations_with_shadowed_cmdlets_only(self):
        node=Path("C:/隔离测试 ' literal/node.exe")
        p=fw.policy(node)
        fixture="""
$script:events=@()
function Import-Module {param($Name,$ErrorAction)}
function Get-NetFirewallRule {param($Name,$PolicyStore,$ErrorAction) if($script:rule){$script:rule}}
function Get-NetFirewallApplicationFilter {param([Parameter(ValueFromPipeline)]$InputObject) process {[pscustomobject]@{Program=$InputObject.Program}}}
function New-NetFirewallRule {param($Name,$DisplayName,$Group,$Description,$Enabled,$Profile,$Direction,$Action,$Program,$Protocol,$LocalPort,$RemotePort,$LocalAddress,$RemoteAddress,$EdgeTraversalPolicy,$Authentication,$Encryption,$OverrideBlockRules,$PolicyStore,$ErrorAction) $script:events+=@{op='new';name=$Name;profile=$Profile;remote=$RemoteAddress;program=$Program}}
function Set-NetFirewallRule {param($Name,$Enabled,$Profile,$Direction,$Action,$Program,$Protocol,$LocalPort,$RemotePort,$LocalAddress,$RemoteAddress,$EdgeTraversalPolicy,$Authentication,$Encryption,$OverrideBlockRules,$PolicyStore,$ErrorAction) $script:events+=@{op='set';name=$Name;profile=$Profile;remote=$RemoteAddress;program=$Program}}
function Remove-NetFirewallRule {param($Name,$PolicyStore,$Confirm,$ErrorAction) $script:events+=@{op='remove';name=$Name}}
"""
        for operation,existing,expected in [('configure',False,'new'),('configure',True,'set'),('remove',True,'remove'),('remove',False,None)]:
            with self.subTest(operation=operation,existing=existing):
                rule="$script:rule=$null\n"
                if existing:
                    rule="$script:rule=[pscustomobject]@{Group="+fw._quote(fw.GROUP)+";Description="+fw._quote(fw.MARKER)+";Program="+fw._quote(p['program'])+"}\n"
                script=fixture+rule+"$unused=& {\n"+fw.mutation_script(node,operation)+"\n}\nConvertTo-Json -InputObject @{events=@($script:events)} -Depth 5 -Compress"
                events=fw.run_powershell(script)['events']
                self.assertEqual(len(events),int(expected is not None))
                if events:
                    self.assertEqual(events[0]['op'],expected)
                    self.assertEqual(events[0]['name'],p['name'])
                    if operation=='configure':
                        self.assertEqual(events[0]['profile'],'Private')
                        self.assertEqual(events[0]['remote'],'LocalSubnet')
                        self.assertEqual(events[0]['program'],p['program'])
        for operation in fw.OPERATIONS:
            foreign="$script:rule=[pscustomobject]@{Group='Other application';Description='Foreign';Program="+fw._quote(p['program'])+"}\n"
            with self.assertRaises(fw.FirewallError) as error:
                fw.run_powershell(fixture+foreign+fw.mutation_script(node,operation))
            self.assertEqual(error.exception.code,183)


if __name__=='__main__': unittest.main()
