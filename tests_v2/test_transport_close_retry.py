import subprocess,unittest
from unittest.mock import Mock
from squad_v2.transport import Standalone


class TransportCloseRetryTests(unittest.TestCase):
    def transport(self):
        value=Standalone.__new__(Standalone)
        value.closed=False;value._close_complete=False
        value.stop=Mock();value.proc=Mock();value.app=Mock()
        value.drain_threads=[]
        return value

    def test_partial_process_cleanup_is_retried(self):
        value=self.transport()
        value.proc.wait.side_effect=[subprocess.TimeoutExpired('private-node',3),
                                    subprocess.TimeoutExpired('private-node',3),0]
        with self.assertRaises(subprocess.TimeoutExpired):value.close()
        self.assertTrue(value.closed)
        self.assertFalse(value._close_complete)
        value.close()
        self.assertTrue(value._close_complete)
        self.assertEqual(value.proc.wait.call_count,3)
        value.close()
        self.assertEqual(value.proc.wait.call_count,3)

    def test_live_connection_thread_does_not_report_complete(self):
        value=self.transport();value.thread=Mock()
        value.thread.is_alive.side_effect=[True,False]
        with self.assertRaisesRegex(RuntimeError,'连接线程'):value.close()
        self.assertFalse(value._close_complete)
        value.close();self.assertTrue(value._close_complete)

    def test_live_drain_thread_does_not_report_complete(self):
        value=self.transport();thread=Mock();value.drain_threads=[thread]
        thread.is_alive.side_effect=[True,False]
        with self.assertRaisesRegex(RuntimeError,'日志线程'):value.close()
        self.assertFalse(value._close_complete)
        value.close();self.assertTrue(value._close_complete)
