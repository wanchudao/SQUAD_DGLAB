"""Permission lifecycle checks with no system query, UAC or device output."""
from pathlib import Path
import queue
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from squad_v2.firewall_dialog import FirewallPanel
from squad_v2.gui import Desktop


class PermissionLifecycleTest(unittest.TestCase):
    def test_panel_does_not_launch_query_on_application_startup(self):
        root=tk.Tk();root.withdraw()
        service=SimpleNamespace(bundled_node=lambda:Path('C:/SQUAD/node.exe'),query_status=Mock(),authorize=Mock())
        try:
            panel=FirewallPanel(root,lambda:False,service=service)
            root.update()
            service.query_status.assert_not_called()
            service.authorize.assert_not_called()
            self.assertFalse(panel.has_queried)
        finally:root.destroy()

    def window(self, mutating):
        return SimpleNamespace(closing=False,permission_busy=True,
            permission_panel=SimpleNamespace(mutating=mutating,wait_for_idle=Mock()),
            start_button={},engine=None,api=None,transport=None,jobs=queue.Queue())

    def test_read_only_query_does_not_block_shutdown_or_show_uac_prompt(self):
        window=self.window(False)
        with patch('squad_v2.gui.messagebox.showinfo') as prompt:
            Desktop.shutdown(window)
            self.assertEqual(window.jobs.get(timeout=2),('closed',None))
            prompt.assert_not_called()
        window.permission_panel.wait_for_idle.assert_called_once()
        self.assertTrue(window.closing)

    def test_real_authorization_is_not_abandoned_on_window_close(self):
        window=self.window(True)
        with patch('squad_v2.gui.messagebox.showinfo') as prompt:
            Desktop.shutdown(window)
            prompt.assert_called_once()
        self.assertFalse(window.closing)
        window.permission_panel.wait_for_idle.assert_not_called()


if __name__=='__main__':unittest.main()
