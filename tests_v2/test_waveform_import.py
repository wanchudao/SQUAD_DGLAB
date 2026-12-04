"""Compatibility checks against the DG-LAB raw/expectedV3 sample pairs."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from squad_v2.waveform_import import compile_dglab_pulse, read_waveform_file
from squad_v2.waveforms import catalog, import_waveforms, waveform_details


class WaveformImportTests(TestCase):
    def test_official_reference_vectors(self):
        source = Path(__file__).resolve().parents[1] / 'reports/rc2_20261020/official_waveforms_upstream.json'
        for waveform in json.loads(source.read_text(encoding='utf-8')):
            with self.subTest(name=waveform['name']):
                self.assertEqual(compile_dglab_pulse(waveform['raw']), waveform['expectedV3'])

    def test_app_speed_and_waveform_rest(self):
        for speed, active in (
            (1, ['0A0A0A0A19191919', '0A0A0A0A64646464']),
            (2, ['0A0A0A0A19196464']),
            (4, ['0A0A0A0A19640000']),
        ):
            self.assertEqual(compile_dglab_pulse(f'Dungeonlab+pulse:5,{speed},8=0,20,0,1,1/25-1,100-1'),
                             [*active, '0A0A0A0A00000000'])

    def test_game_hub_and_socket_formats(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'pulse.json5'
            path.write_text("// Game Hub\n[{id: 'demo', name:'示例', pulseData:['0a0a0a0a32323232',],},]",
                            encoding='utf-8')
            self.assertEqual(read_waveform_file(path), [('示例', ['0A0A0A0A32323232'])])
            path = path.with_name('Socket.txt')
            path.write_text('pulse-B:["0a0a0a0a32323232"]', encoding='utf-8')
            self.assertEqual(read_waveform_file(path), [('Socket', ['0A0A0A0A32323232'])])
            path.write_text(json.dumps(dict(type='msg', clientId='controller', targetId='app',
                                           message='pulse-A:["0a0a0a0a32323232"]')),
                            encoding='utf-8')
            self.assertEqual(read_waveform_file(path), [('Socket', ['0A0A0A0A32323232'])])

    def test_archive_import_is_all_or_nothing(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / 'waves.zip'
            valid = 'Dungeonlab+pulse:5,1,8=0,20,0,1,1/25-1,100-1'
            with patch('squad_v2.waveforms.user_dir', return_value=root):
                with ZipFile(path, 'w') as archive:
                    archive.writestr('a/pulse-示例.pulse', valid)
                    archive.writestr('b/broken.pulse', b'\xFF')
                with self.assertRaises(ValueError):
                    import_waveforms(path)
                self.assertFalse((root / 'waveform_library.json').exists())
                with ZipFile(path, 'w') as archive:
                    archive.writestr('a/pulse-示例.pulse', valid)
                    archive.writestr('b/pulse-第二项.pulse', valid)
                keys = import_waveforms(path)
                self.assertEqual([waveform_details(key)['name'] for key in keys], ['示例', '第二项'])
                self.assertEqual(catalog()[keys[0]]['pulse'], compile_dglab_pulse(valid))

    def test_reject_invalid_native_and_protocol_data(self):
        malformed = [
            'Dungeonlab+pulse:0,3,8=0,20,0,1,1/0-1,100-1',
            'Dungeonlab+pulse:0,1,8=0,20,0,1,0/0-1,100-1',
            'Dungeonlab+pulse:0,1,8=0,20,0,1,1/100.01-1,100-1',
            'Dungeonlab+pulse:0,20,0,1,1/0-1,100-1',
        ]
        for text in malformed:
            with self.subTest(text=text), self.assertRaises(ValueError):
                compile_dglab_pulse(text)
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'invalid.json'
            for frame in ('000A0A0A00000000', '0A0A0A0A65000000', 'F10A0A0A00000000'):
                path.write_text(json.dumps([frame]), encoding='utf-8')
                with self.subTest(frame=frame), self.assertRaises(ValueError):
                    read_waveform_file(path)
