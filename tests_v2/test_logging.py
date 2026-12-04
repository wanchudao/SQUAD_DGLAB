"""Log regressions with hidden widgets and isolated files, never game/device capture."""
import copy
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import queue
import tempfile
import threading
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import Mock, patch
import zipfile

from squad_v2.config import DEFAULTS
from squad_v2.engine import Engine
from squad_v2.gui import Desktop
from squad_v2.logging_utils import RecentLogHandler,RedactingFormatter,FriendlyFormatter,event_log,EVENT_LOGGER
from squad_v2.plugin import HostTransport
from squad_v2.transport import Standalone


def record(message,level=logging.INFO):
    return logging.LogRecord('squad.test',level,__file__,1,message,(),None)


class LogTest(unittest.TestCase):
    def test_redaction_covers_query_header_json_and_traceback(self):
        secret='TEST-ONLY_secret.123+/='  # A nonfunctional fixture, never a real credential.
        message='ws://localhost/control?token='+secret+'&other=1 Authorization: Bearer '+secret+' {"api_token":"'+secret+'"}'
        for formatter in [RedactingFormatter('%(message)s'),FriendlyFormatter('%(levelname)s %(message)s')]:
            text=formatter.format(record(message))
            self.assertNotIn(secret,text)
            self.assertEqual(text.count('[REDACTED]'),3)
        try:raise RuntimeError('Bearer '+secret)
        except RuntimeError:
            import sys
            item=record('测试异常');item.exc_info=sys.exc_info()
            self.assertNotIn(secret,RedactingFormatter('%(message)s').format(item))

    def test_buffer_is_thread_safe_bounded_and_clear_preserves_cursor(self):
        handler=RecentLogHandler(capacity=25)
        def worker():
            for i in range(100):handler.handle(record('并发日志 '+str(i)))
        threads=[threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:thread.start()
        for thread in threads:thread.join()
        cursor,rows=handler.since(0)
        self.assertEqual(cursor,400);self.assertEqual(len(rows),25)
        self.assertEqual(handler.since(cursor),(cursor,[]))
        self.assertEqual(handler.clear_view(),400)
        handler.handle(record('清空后的新日志'))
        self.assertEqual(handler.since(400)[0],401)
        self.assertEqual(len(handler.since(400)[1]),1)

    def test_view_clear_keeps_file_and_file_is_redacted(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'desktop.log'
            file=RotatingFileHandler(path,maxBytes=1024,backupCount=2,encoding='utf-8')
            file.setFormatter(RedactingFormatter('%(message)s'))
            view=RecentLogHandler()
            EVENT_LOGGER.addHandler(file);EVENT_LOGGER.addHandler(view)
            try:
                event_log('测试','保留文件内容',原因='token=FIXTURE_SECRET')
                original=path.read_text(encoding='utf-8')
                view.clear_view()
                self.assertEqual(path.read_text(encoding='utf-8'),original)
                self.assertNotIn('FIXTURE_SECRET',original)
                self.assertIn('保留文件内容',original)
            finally:
                EVENT_LOGGER.removeHandler(file);EVENT_LOGGER.removeHandler(view);file.close();view.close()

    def test_repeated_detections_and_same_state_do_not_log_each_frame(self):
        engine=Engine.__new__(Engine)
        engine._last_detection_key=None
        engine.state=dict(status='等待游戏前台',error='',source='window',size=None,running=False,device='fixture')
        d=[dict(name='bleeding',score=.93)]
        with self.assertLogs('squad.events',level='INFO') as output:
            for _ in range(100):engine._record_detections(d,.85)
            engine._record_detections([], .85)
            for _ in range(100):engine._set_state(status='等待游戏前台')
            engine._set_state(status='已暂停')
        self.assertEqual(len(output.output),3)
        self.assertIn('0.930',output.output[0]);self.assertIn('已暂停',output.output[-1])

    def test_failure_is_never_logged_as_successful_feedback(self):
        client=Standalone(copy.deepcopy(DEFAULTS));client.ready=True;client.error='fixture failure';client.request=Mock(return_value=False)
        with self.assertLogs('squad.events',level='WARNING') as output:
            self.assertFalse(client.submit('bleeding',dict(strength=10,duration=2),'A'))
        self.assertIn('反馈提交失败',output.output[0]);self.assertNotIn('已提交',output.output[0])
        ws=Mock();ws.send.side_effect=RuntimeError('fixture failure')
        host=HostTransport(ws);host.ready=True
        with self.assertLogs('squad.events',level='WARNING') as output:
            self.assertFalse(host.submit('incap',dict(duration=4),'A'))
        self.assertIn('提交DGHUB失败',output.output[0]);self.assertNotIn('已提交',output.output[0])


class LogWidgetTest(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.withdraw()
        self.window=SimpleNamespace(log_handler=RecentLogHandler(),log_cursor=0,export_buttons=[],export_busy=False,
            export_thread=None,closing=False,cfg=copy.deepcopy(DEFAULTS),engine=None,jobs=queue.Queue(),
            export_diagnostics=Mock(),clear_log_view=Mock())
        Desktop.build_logs(self.window,ttk.Frame(self.root))

    def tearDown(self):
        if self.window.export_thread:self.window.export_thread.join(2)
        self.window.log_handler.close();self.root.destroy()

    def test_hidden_widget_appends_and_caps_history_and_clear(self):
        for batch in range(5):
            for i in range(300):self.window.log_handler.handle(record('日志 '+str(batch*300+i)))
            Desktop.refresh_logs(self.window)
        text=self.window.log_text.get('1.0','end-1c')
        self.assertIn('日志 1499',text);self.assertNotIn('日志 0\n',text)
        self.assertLessEqual(len(text.splitlines()),1000)
        self.assertEqual(str(self.window.log_text['state']),'disabled')
        Desktop.clear_log_view(self.window)
        self.assertEqual(self.window.log_text.get('1.0','end-1c'),'')

    def test_diagnostic_export_uses_worker_and_redacts_old_files(self):
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp);path=folder/'diagnostic.zip'
            (folder/'desktop.log').write_text('旧日志 token=OLD_FIXTURE_TOKEN',encoding='utf-8')
            (folder/'api_token.txt').write_text('DO_NOT_EXPORT',encoding='utf-8')
            self.window.log_handler.handle(record('当前日志 Bearer CURRENT_FIXTURE_TOKEN'))
            entered=threading.Event();release=threading.Event();original=Path.read_text
            def gated(file,*args,**kwargs):
                if file.name=='desktop.log':entered.set();release.wait(2)
                return original(file,*args,**kwargs)
            with patch('squad_v2.gui.filedialog.asksaveasfilename',return_value=str(path)),patch('squad_v2.gui.user_dir',return_value=folder),patch.object(Path,'read_text',gated):
                Desktop.export_diagnostics(self.window)
                self.assertTrue(entered.wait(1));self.assertTrue(self.window.export_thread.is_alive())
                release.set();self.window.export_thread.join(2)
            with zipfile.ZipFile(path) as archive:
                self.assertIn('运行日志.txt',archive.namelist());self.assertNotIn('api_token.txt',archive.namelist())
                contents=''.join(archive.read(name).decode('utf-8') for name in archive.namelist())
                for secret in ['OLD_FIXTURE_TOKEN','CURRENT_FIXTURE_TOKEN','DO_NOT_EXPORT']:
                    self.assertNotIn(secret,contents)
                self.assertIn('[REDACTED]',contents)


if __name__=='__main__':unittest.main()
