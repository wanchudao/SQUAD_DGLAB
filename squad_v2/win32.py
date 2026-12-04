"""Small Win32/DXGI binding. Coordinates are physical pixels, not GUI-scaled units."""
from __future__ import annotations
import ctypes as C
from ctypes import wintypes as W
import os
import uuid

U=C.WinDLL("user32",use_last_error=True); K=C.WinDLL("kernel32",use_last_error=True)
U.GetForegroundWindow.restype=W.HWND
U.IsWindowVisible.argtypes=[W.HWND]
U.GetWindowTextLengthW.argtypes=[W.HWND]
U.GetWindowTextW.argtypes=[W.HWND,W.LPWSTR,C.c_int]
U.GetMonitorInfoW.argtypes=[W.HMONITOR,C.c_void_p]
U.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
U.IsWindow.argtypes=[W.HWND]; U.IsIconic.argtypes=[W.HWND]
U.GetWindowRect.argtypes=[W.HWND,C.POINTER(W.RECT)]
U.GetClientRect.argtypes=[W.HWND,C.POINTER(W.RECT)]
U.ClientToScreen.argtypes=[W.HWND,C.POINTER(W.POINT)]
K.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD]; K.OpenProcess.restype=W.HANDLE
K.CloseHandle.argtypes=[W.HANDLE]
K.QueryFullProcessImageNameW.argtypes=[W.HANDLE,W.DWORD,W.LPWSTR,C.POINTER(W.DWORD)]

def enable_dpi():
    try:
        U.SetProcessDpiAwarenessContext.argtypes=[C.c_void_p]
        U.SetProcessDpiAwarenessContext(C.c_void_p(-4))
    except (AttributeError,OSError): pass

def window_info(hwnd):
    if not U.IsWindow(hwnd): return None
    n=U.GetWindowTextLengthW(W.HWND(hwnd)); title=C.create_unicode_buffer(n+1)
    U.GetWindowTextW(W.HWND(hwnd),title,n+1)
    pid=W.DWORD(); U.GetWindowThreadProcessId(hwnd,C.byref(pid)); process=""
    handle=K.OpenProcess(0x1000,False,pid.value)
    if handle:
        try:
            text=C.create_unicode_buffer(32768); size=W.DWORD(len(text))
            if K.QueryFullProcessImageNameW(handle,0,text,C.byref(size)): process=os.path.basename(text.value)
        finally: K.CloseHandle(handle)
    return {"hwnd":int(hwnd),"pid":pid.value,"title":title.value,"process":process,"minimized":bool(U.IsIconic(hwnd))}

def windows():
    result=[]
    @C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
    def callback(h,_):
        if U.IsWindowVisible(h):
            info=window_info(h)
            if info and info["title"] and info["pid"]!=os.getpid(): result.append(info)
        return True
    U.EnumWindows(callback,0)
    return result

def find_window(process,title=""):
    candidates=[w for w in windows() if w["process"].casefold()==process.casefold() and (not title or title in w["title"])]
    if len(candidates)!=1: raise RuntimeError("未找到唯一游戏窗口，请打开游戏并重新选择窗口")
    return candidates[0]

class MonitorInfo(C.Structure):
    _fields_=[("cbSize",W.DWORD),("rcMonitor",W.RECT),("rcWork",W.RECT),("dwFlags",W.DWORD),("szDevice",W.WCHAR*32)]

class DisplayDevice(C.Structure):
    _fields_=[('cb',W.DWORD),('name',W.WCHAR*32),('description',W.WCHAR*128),('flags',W.DWORD),('id',W.WCHAR*128),('key',W.WCHAR*128)]

U.EnumDisplayDevicesW.argtypes=[W.LPCWSTR,W.DWORD,C.c_void_p,W.DWORD]

def monitors():
    result=[]
    @C.WINFUNCTYPE(W.BOOL,W.HMONITOR,W.HDC,C.POINTER(W.RECT),W.LPARAM)
    def cb(h,dc,r,l):
        info=MonitorInfo(); info.cbSize=C.sizeof(info)
        if U.GetMonitorInfoW(h,C.byref(info)):
            b=info.rcMonitor
            device=DisplayDevice();device.cb=C.sizeof(device)
            persistent=device.id if U.EnumDisplayDevicesW(info.szDevice,0,C.byref(device),1) else ''
            result.append({"index":len(result)+1,"device":info.szDevice,"id":persistent or info.szDevice,"name":device.description or info.szDevice,"rect":(b.left,b.top,b.right,b.bottom),"width":b.right-b.left,"height":b.bottom-b.top,"primary":bool(info.dwFlags&1)})
        return True
    U.EnumDisplayMonitors(0,0,cb,0)
    return result

def foreground(): return int(U.GetForegroundWindow() or 0)

def monitor_client_crop(hwnd, monitor_rect):
    """Return the entire client in physical monitor-local pixels."""
    client = W.RECT()
    origin = W.POINT()
    if not U.GetClientRect(hwnd, C.byref(client)) or not U.ClientToScreen(hwnd, C.byref(origin)):
        raise RuntimeError("无法读取游戏客户区")
    left, top, right, bottom = monitor_rect
    x, y = origin.x - left, origin.y - top
    width, height = client.right - client.left, client.bottom - client.top
    if width <= 0 or height <= 0 or x < 0 or y < 0 or x + width > right - left or y + height > bottom - top:
        raise RuntimeError("请将游戏完整放入所选显示器，或使用游戏窗口采集")
    return x, y, x + width, y + height

def client_crop(hwnd,width,height):
    client=W.RECT(); origin=W.POINT(); outer=W.RECT()
    if not U.GetClientRect(hwnd,C.byref(client)) or not U.ClientToScreen(hwnd,C.byref(origin)):
        raise RuntimeError("无法读取游戏客户区")
    # WGC is aligned to the DWM extended frame, which excludes invisible resize margins.
    dwm=C.WinDLL("dwmapi"); dwm.DwmGetWindowAttribute.argtypes=[W.HWND,W.DWORD,C.c_void_p,W.DWORD]
    if dwm.DwmGetWindowAttribute(hwnd,9,C.byref(outer),C.sizeof(outer))!=0:
        if not U.GetWindowRect(hwnd,C.byref(outer)): raise RuntimeError("无法读取窗口边界")
    cw,ch=client.right-client.left,client.bottom-client.top
    x,y=origin.x-outer.left,origin.y-outer.top
    if (cw,ch)==(width,height): return (0,0,width,height)
    if abs((outer.right-outer.left)-width)>1 or abs((outer.bottom-outer.top)-height)>1:
        raise RuntimeError("窗口尺寸正在变化，丢弃旧纹理")
    if cw<=0 or ch<=0 or x<0 or y<0 or x+cw>width or y+ch>height:
        raise RuntimeError("窗口尺寸正在变化，等待新的完整客户区")
    return x,y,x+cw,y+ch

def adapters():
    class Desc(C.Structure):
        _fields_=[("name",W.WCHAR*128),("vendor",W.UINT),("device",W.UINT),("sub",W.UINT),("revision",W.UINT),("vram",C.c_size_t),("system",C.c_size_t),("shared",C.c_size_t),("luid",C.c_byte*8),("flags",W.UINT)]
    def call(obj,index,restype,*args):
        vtable=C.cast(obj,C.POINTER(C.POINTER(C.c_void_p))).contents
        f=C.WINFUNCTYPE(restype,C.c_void_p,*[t for t,v in args])(vtable[index])
        return f(obj,*[v for t,v in args])
    factory=C.c_void_p(); iid=(C.c_byte*16).from_buffer_copy(uuid.UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le)
    dxgi=C.WinDLL("dxgi"); dxgi.CreateDXGIFactory1.argtypes=[C.c_void_p,C.POINTER(C.c_void_p)]
    if dxgi.CreateDXGIFactory1(C.byref(iid),C.byref(factory))!=0: raise RuntimeError("无法枚举显卡")
    result=[]
    try:
        for index in range(64):
            adapter=C.c_void_p()
            if call(factory,12,C.c_long,(W.UINT,index),(C.POINTER(C.c_void_p),C.byref(adapter)))!=0: break
            try:
                d=Desc()
                if call(adapter,10,C.c_long,(C.POINTER(Desc),C.byref(d)))==0:
                    result.append({"index":index,"name":d.name,"vram":d.vram,"software":bool(d.flags&2) or "virtual" in d.name.lower()})
            finally: call(adapter,2,W.ULONG)
    finally: call(factory,2,W.ULONG)
    return result
