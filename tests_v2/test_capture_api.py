import copy
import json
import socket
import tempfile
import sys
import unittest
from types import SimpleNamespace
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from unittest.mock import patch
from ctypes import wintypes as W
import numpy as np
from squad_v2 import win32
from squad_v2.capture import Capture
from squad_v2.api import API

class CoordinatesTest(unittest.TestCase):
    def crop(self,outer,origin,client,texture):
        def rect(hwnd,p):p._obj.left=0;p._obj.top=0;p._obj.right=client[0];p._obj.bottom=client[1];return 1
        def screen(hwnd,p):p._obj.x=origin[0];p._obj.y=origin[1];return 1
        class Dwm:
            def __init__(self):
                def attr(hwnd,id,p,size):
                    p._obj.left,p._obj.top,p._obj.right,p._obj.bottom=outer;return 0
                self.DwmGetWindowAttribute=attr
        with patch.object(win32.U,'GetClientRect',rect),patch.object(win32.U,'ClientToScreen',screen),patch('squad_v2.win32.C.WinDLL',return_value=Dwm()):
            return win32.client_crop(1,*texture)
    def test_client_crop_negative_monitor_coordinates(self):
        self.assertEqual(self.crop((-1920,100,-1264,619),(-1912,131),(640,480),(656,519)),(8,31,648,511))
    def test_physical_pixels_at_high_dpi(self):
        self.assertEqual(self.crop((1920,0,2904,778),(1932,46),(960,720),(984,778)),(12,46,972,766))
    def test_fullscreen_has_no_borders(self):
        self.assertEqual(self.crop((0,0,1920,1080),(0,0),(1920,1080),(1920,1080)),(0,0,1920,1080))
    def test_resize_rejects_old_texture(self):
        with self.assertRaises(RuntimeError):self.crop((0,0,984,778),(12,46),(960,720),(800,600))

class MonitorCaptureTest(unittest.TestCase):
    """Synthetic WGC textures and physical window geometry. No desktop access."""

    def setUp(self):
        self.monitor = dict(id='screen', device='screen', index=1, rect=(-2560, 40, 0, 1480))
        self.origin = (-2560, 40)
        self.client = (2560, 1440)
        self.target = dict(hwnd=7, pid=4, process='game.exe', title='test', minimized=False)
        self.fg = 7
        self.cfg = dict(window_process='game.exe', window_title='test', capture_mode='monitor',
                        monitor_device='screen', frame_interval=.2)
        self.pixels = np.empty((1440, 2560, 4), np.uint8)
        self.pixels[:] = (4,5,6,255)
        self.pixels[140:1220, 200:2120] = (30,40,50,255)

        class WGC:
            def __init__(self, **kwargs):
                self.callbacks = {}
            def event(self, func):
                self.callbacks[func.__name__] = func
            def start_free_threaded(self):
                return SimpleNamespace(stop=lambda: None, wait=lambda: None)

        def get_client(hwnd, dst):
            dst._obj.left, dst._obj.top = 0, 0
            dst._obj.right, dst._obj.bottom = self.client
            return 1

        def client_to_screen(hwnd, dst):
            dst._obj.x, dst._obj.y = self.origin
            return 1

        patches = [patch.dict(sys.modules, {'windows_capture': SimpleNamespace(WindowsCapture=WGC)}),
                   patch.object(win32, 'find_window', return_value=self.target),
                   patch.object(win32, 'window_info', return_value=self.target),
                   patch.object(win32, 'foreground', side_effect=lambda: self.fg),
                   patch.object(win32, 'monitors', return_value=[self.monitor]),
                   patch.object(win32.U, 'GetClientRect', get_client),
                   patch.object(win32.U, 'ClientToScreen', client_to_screen)]
        for fixture in patches:
            fixture.start()
            self.addCleanup(fixture.stop)

    def start_capture(self):
        self.capture = Capture(self.cfg, 12)
        self.capture.start()
        self.addCleanup(self.capture.close)

    def deliver(self):
        self.capture.last_copy = 0
        self.capture.native.callbacks['on_frame_arrived'](
            SimpleNamespace(frame_buffer=self.pixels, width=2560, height=1440), None)
        return self.capture.read()[0]

    def test_borderless_then_contained_window_then_cross_screen(self):
        self.start_capture()
        original = self.deliver()
        self.assertEqual(original.pixels.shape, (1440, 2560, 3))
        self.assertEqual(self.capture.valid_target(), ('', False))
        self.client, self.origin = (1920, 1080), (-2360, 180)
        self.assertTrue(self.capture.valid_target()[0])
        self.assertIsNone(self.capture.read()[0])
        self.assertIsNone(self.deliver())
        cropped = self.deliver()
        self.assertGreater(cropped.geometry_epoch, original.geometry_epoch)
        self.assertEqual(cropped.pixels.shape, (1080, 1920, 3))
        np.testing.assert_array_equal(cropped.pixels, self.pixels[140:1220, 200:2120, :3])
        self.origin = (-20, 180)
        self.assertIsNone(self.deliver())
        self.assertTrue(self.capture.valid_target()[0])
        self.origin = (-2360, 180)
        self.assertIsNone(self.deliver())
        self.assertGreater(self.deliver().geometry_epoch, cropped.geometry_epoch)

    def test_same_size_move_and_focus_loss_expire_previous_frames(self):
        self.client = (1920,1080)
        self.start_capture()
        first = self.deliver()
        self.origin = (-2440, 100)
        self.assertTrue(self.capture.valid_target()[0])
        self.assertIsNone(self.deliver())
        moved = self.deliver()
        self.assertGreater(moved.geometry_epoch, first.geometry_epoch)
        self.fg = 99
        self.assertIn('前台', self.capture.valid_target()[0])
        self.assertIsNone(self.capture.read()[0])
        self.fg = 7
        self.assertIsNone(self.deliver())
        self.assertGreater(self.deliver().geometry_epoch, moved.geometry_epoch)

    def test_window_capture_keeps_client_crop_in_background(self):
        self.cfg['capture_mode'] = 'window'
        self.fg = 99
        self.start_capture()
        with patch.object(win32, 'client_crop', return_value=(200,140,2120,1220)):
            frame = self.deliver()
        self.assertEqual(self.capture.valid_target(), ('',False))
        np.testing.assert_array_equal(frame.pixels, self.pixels[140:1220,200:2120,:3])

class APItest(unittest.TestCase):
    def test_authentication_and_invalid_event(self):
        class Engine:
            def status(self):return {'running':False}
            def trigger(self,event):raise AssertionError('Stopped fixture must not trigger')
        api=API(Engine(),0,'secret')
        try:
            url=f'http://127.0.0.1:{api.server.server_address[1]}'
            self.assertFalse(json.load(urlopen(url+'/dglab/status'))['running'])
            req=Request(url+'/trigger',b'{"event":"bleeding"}',headers={'Content-Type':'application/json'})
            with self.assertRaises(HTTPError) as c:urlopen(req)
            self.assertEqual(c.exception.code,401)
            req=Request(url+'/trigger',b'{"event":"unknown"}',headers={'Authorization':'Bearer secret'})
            with self.assertRaises(HTTPError) as c:urlopen(req)
            self.assertEqual(c.exception.code,400)
        finally:api.close()

if __name__=='__main__':unittest.main()
