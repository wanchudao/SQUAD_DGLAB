"""Owned WGC capture. Copies only the latest eligible frame out of the native callback."""
from __future__ import annotations
from dataclasses import dataclass
import threading
import time
from . import win32

@dataclass(frozen=True)
class Frame:
    pixels: object
    timestamp: float
    generation: int
    source: str
    hud_occluded: bool = False
    hud_overlay: str = ''
    geometry_epoch: int | None = None

class Capture:
    def __init__(self,cfg,generation):
        self.cfg=cfg; self.generation=generation; self.lock=threading.Lock()
        self.latest=None; self.error=""; self.last_copy=0.; self.control=None
        self._geometry = None
        self._geometry_epoch = 0
        self._await_monitor_frame = False
        self.target=win32.find_window(cfg["window_process"],cfg["window_title"])
        self.monitor=None
        if cfg["capture_mode"]=="monitor":
            found=win32.monitors()
            self.monitor=next((m for m in found if cfg["monitor_device"] in (m['id'],m["device"])),None)
            if self.monitor is None: raise RuntimeError("请选择目标显示器")
        self.source=(f"窗口：{self.target['title']}" if self.monitor is None else f"显示器：{self.monitor['device']}")

    def _set_geometry(self, geometry):
        # Called with the capture lock held. Even a move away and back
        # must invalidate results already running against the earlier view.
        if geometry != self._geometry:
            self._geometry = geometry
            self._geometry_epoch += 1
            self._await_monitor_frame = self.monitor is not None
            self.latest = None

    def _monitor_crop(self):
        if win32.foreground() != self.target["hwnd"]:
            raise RuntimeError("显示器模式：游戏不在前台，暂停反馈")
        return win32.monitor_client_crop(self.target["hwnd"], self.monitor["rect"])

    def _refresh_monitor_crop(self):
        # Sample the geometry in lock order across callback and worker threads.
        try:
            crop = self._monitor_crop()
        except (OSError, RuntimeError):
            self._set_geometry(None)
            raise
        self._set_geometry(crop)
        return crop

    def start(self):
        from windows_capture import WindowsCapture
        kwargs={"window_hwnd":self.target["hwnd"]} if self.monitor is None else {"monitor_index":self.monitor["index"]}
        self.native=WindowsCapture(cursor_capture=False,**kwargs)
        if self.monitor is not None:
            with self.lock:
                try:
                    self._refresh_monitor_crop()
                    # Native capture has not started; its first frame is fresh.
                    self._await_monitor_frame = False
                except (OSError, RuntimeError) as exc:
                    self.error = str(exc)
        @self.native.event
        def on_frame_arrived(frame,control):
            now=time.monotonic()
            if now-self.last_copy < min(.1,self.cfg["frame_interval"]/2): return
            try:
                pixels=frame.frame_buffer
                if self.monitor is None:
                    x,y,x2,y2=win32.client_crop(self.target["hwnd"],frame.width,frame.height)
                else:
                    current=next((m for m in win32.monitors() if m["id"]==self.monitor["id"]),None)
                    if current is None or current["rect"]!=self.monitor["rect"]: raise RuntimeError("显示器已断开或尺寸发生变化，请重新选择")
                    left, top, right, bottom = current["rect"]
                    if (frame.width, frame.height) != (right-left, bottom-top):
                        raise RuntimeError("显示器尺寸正在变化，等待完整画面")
                with self.lock:
                    if self.monitor is not None:
                        x,y,x2,y2 = self._refresh_monitor_crop()
                        if self._await_monitor_frame:
                            # This texture may have been queued before the move.
                            self._await_monitor_frame = False
                            self.error = "游戏客户区位置或尺寸已变化，等待新画面"
                            return
                    else:
                        self._set_geometry((x2-x, y2-y))
                    if pixels.shape[:2] != (frame.height, frame.width):
                        raise RuntimeError("采集纹理尺寸不匹配，等待完整画面")
                    data = pixels[y:y2,x:x2,:3].copy()
                    if self.monitor is not None and self._refresh_monitor_crop() != (x,y,x2,y2):
                        self.error = "游戏客户区位置或尺寸已变化，等待新画面"
                        return
                    self.latest=Frame(data,now,self.generation,self.source,geometry_epoch=self._geometry_epoch)
                    self.error=""; self.last_copy=now
            except Exception as e:
                with self.lock:
                    self._set_geometry(None)
                    self.latest=None; self.error=str(e)
        @self.native.event
        def on_closed():
            with self.lock: self.latest=None; self.error="采集目标已关闭，请重新选择"
        self.control=self.native.start_free_threaded()
    def read(self):
        with self.lock: return self.latest,self.error
    def is_background(self):return win32.foreground()!=self.target['hwnd']
    def valid_target(self):
        current=win32.window_info(self.target["hwnd"])
        if not current or current["pid"]!=self.target["pid"] or current["process"]!=self.target["process"]:
            return "目标窗口身份已变化，请重新选择",True
        if current["minimized"]:
            with self.lock:
                self._set_geometry(None)
            return "游戏已最小化，暂停反馈",False
        if self.monitor is not None:
            with self.lock:
                try:
                    self._refresh_monitor_crop()
                except (OSError, RuntimeError) as exc:
                    return str(exc),False
                if self.latest is None: return "等待所选显示器上的完整游戏画面",False
        return "",False
    def close(self):
        if self.control:
            self.control.stop(); self.control.wait(); self.control=None
        with self.lock: self.latest=None
