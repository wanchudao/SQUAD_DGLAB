"""A child must actually terminate; service-close flags alone are insufficient."""
import json,os,subprocess,sys,tempfile,unittest
from pathlib import Path


class ProcessExitTests(unittest.TestCase):
    def test_real_window_close_terminates_process(self):
        source=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            env=os.environ.copy()
            env.update(QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software',
                       PYTHONDONTWRITEBYTECODE='1',SQUAD_DATA_DIR=str(Path(tmp)/'data'))
            for case in ('main','logs','both','repeat','cleanup-retry','pending'):
                with self.subTest(case=case):
                    output=Path(tmp)/case/'complete.json'
                    result=subprocess.run([sys.executable,str(source/'qt_desktop.py'),
                        '--self-check-exit','--exit-case',case,'--output',str(output)],
                        cwd=source,env=env,capture_output=True,text=True,encoding='utf-8',
                        errors='replace',timeout=30,creationflags=0x08000000 if os.name=='nt' else 0)
                    self.assertEqual(result.returncode,0,result.stderr[-4000:])
                    report=json.loads(output.read_text(encoding='utf-8'))
                    self.assertEqual(report['state'],'passed')
                    self.assertTrue(report['event_loop_returned'])
                    self.assertEqual(report['windows_remaining'],0)


if __name__=='__main__':unittest.main()
