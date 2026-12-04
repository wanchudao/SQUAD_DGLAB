"""Connection permission panel. Opening/refreshing never changes a rule."""
import queue
import threading
import tkinter as tk
from tkinter import ttk

from . import firewall_access as access


class FirewallPanel(ttk.Frame):
    def __init__(self, parent, is_running, on_busy=lambda value: None,
                 on_return=lambda: None, *, service=access):
        super().__init__(parent, padding=18)
        self.service, self.is_running, self.on_busy = service, is_running, on_busy
        self.events = queue.Queue()
        self.busy = False
        self.mutating = False
        self.has_queried = False
        self.worker = None
        self.supported = False
        ttk.Label(self, text='一键配置连接权限', font=('Microsoft YaHei UI', 17, 'bold')).pack(anchor='w')
        ttk.Label(self, text='放行本包 node.exe 的专用网络、本地子网 TCP 入站连接。', wraplength=820).pack(anchor='w', pady=(12, 4))
        ttk.Label(self, text='不关闭防火墙、不切换网络类型、不开放公用网络；只管理本程序创建的规则。', wraplength=820).pack(anchor='w')
        ttk.Label(self, text='实际后端路径（可选中复制）：').pack(anchor='w', pady=(22, 4))
        self.path = tk.StringVar()
        try:
            self.path.set(str(service.bundled_node()))
            self.supported = True
        except (OSError, RuntimeError) as error:
            self.path.set(str(error))
        ttk.Entry(self, textvariable=self.path, state='readonly').pack(fill='x')
        self.status = tk.StringVar(value='尚未读取规则状态；打开此页或点击刷新状态读取。' if self.supported else self.path.get())
        ttk.Label(self, textvariable=self.status, wraplength=820).pack(anchor='w', pady=22)
        ttk.Label(self, text='点击配置或撤销时，Windows 会请求管理员授权；取消授权不修改规则。\n'
                  '请在自己信任的专用网络使用。规则状态不等于手机已经连接。\n'
                  '移动软件目录后，需要在新目录重新配置。运行识别期间请先停止，再修改连接权限。',
                  wraplength=820).pack(anchor='w')
        box = ttk.LabelFrame(self, text='驾驶员载具共享权限（独立规则）', padding=8)
        box.pack(fill='x', pady=(10, 0))
        self.vehicle_port = tk.StringVar(value='8766')
        self.vehicle_status = tk.StringVar(value='仅放行本程序 EXE 和指定端口的专用网络、本地子网 TCP 入站。')
        row = ttk.Frame(box); row.pack(fill='x')
        ttk.Label(row, text='共享端口：').pack(side='left')
        ttk.Entry(row, textvariable=self.vehicle_port, width=8).pack(side='left')
        self.vehicle_buttons = []
        for title, operation in (('查询', 'query'), ('配置', 'configure'), ('撤销', 'remove')):
            button = ttk.Button(row, text=title, command=lambda op=operation: self.vehicle_request(op))
            button.pack(side='left', padx=4); self.vehicle_buttons.append(button)
        ttk.Label(box, textvariable=self.vehicle_status, wraplength=820).pack(anchor='w')
        actions = ttk.Frame(self)
        actions.pack(side='bottom', fill='x', pady=(24, 0))
        self.configure_button = ttk.Button(actions, text='一键配置连接权限', command=lambda: self.request('configure'))
        self.configure_button.pack(side='left')
        self.remove_button = ttk.Button(actions, text='撤销本程序规则', command=lambda: self.request('remove'))
        self.remove_button.pack(side='left', padx=8)
        self.refresh_button = ttk.Button(actions, text='刷新状态', command=self.refresh)
        self.refresh_button.pack(side='left')
        self.return_button = ttk.Button(actions, text='返回运行与连接', command=on_return)
        self.return_button.pack(side='right')
        self.update_enabled()
        self.after(100, self.poll)

    def update_enabled(self):
        enabled = self.supported and not self.busy and not self.is_running()
        for button in (self.configure_button, self.remove_button, self.refresh_button):
            button.configure(state='normal' if enabled else 'disabled')
        for button in self.vehicle_buttons:
            button.configure(state='normal' if enabled else 'disabled')
        self.return_button.configure(state='disabled' if self.busy else 'normal')

    def _start(self, action):
        self.busy = True
        self.on_busy(True)
        self.update_enabled()
        def worker():
            try:
                self.events.put((True, action()))
            except Exception as error:
                self.events.put((False, str(error)))
        self.worker = threading.Thread(target=worker, daemon=True)
        self.worker.start()

    def refresh(self):
        if self.busy or not self.supported or self.is_running():
            return
        self.has_queried = True
        self.status.set('正在读取规则状态（不会修改防火墙）…')
        self._start(lambda: self.service.status_text(self.service.query_status()))

    def request(self, operation):
        if operation not in access.OPERATIONS:
            raise ValueError('Unsupported firewall operation')
        if self.busy or not self.supported or self.is_running():
            return
        hwnd = self.winfo_toplevel().winfo_id()
        self.mutating = True
        self.status.set('等待 Windows 授权／操作…可在授权窗口点“否”取消。')
        def action():
            self.service.authorize(operation, hwnd)
            value = self.service.query_status()
            if operation == 'configure' and not value['matches']:
                raise access.FirewallError('未确认规则配置完成，请刷新状态。')
            if operation == 'remove' and value['present']:
                raise access.FirewallError('规则仍然存在，未确认撤销完成。')
            prefix = '配置完成。' if operation == 'configure' else '本程序管理的规则已撤销；手动规则未删除。'
            return prefix + self.service.status_text(value)
        self._start(action)

    def vehicle_request(self, operation):
        if self.busy or not self.supported or self.is_running(): return
        try:
            port = int(self.vehicle_port.get())
            if not 1024 <= port <= 65535: raise ValueError()
        except ValueError:
            self.vehicle_status.set('端口须为 1024 到 65535 的整数。'); return
        hwnd = self.winfo_toplevel().winfo_id()
        self.vehicle_status.set('正在查询或等待 Windows 授权…')
        def action():
            if operation != 'query': self.service.vehicle_authorize(operation, port, hwnd)
            value = self.service.vehicle_query_status(port)
            if operation == 'configure' and not value['matches']: raise access.FirewallError('未确认规则配置完成。')
            if operation == 'remove' and value['present']: raise access.FirewallError('未确认规则撤销完成。')
            return self.service.status_text(value)
        self._start(action)

    def poll(self):
        try:
            ok, result = self.events.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = False
            self.mutating = False
            self.on_busy(False)
            self.status.set(result if ok else '未确认完成：' + result)
            self.vehicle_status.set(result if ok else '未确认完成：' + result)
        self.update_enabled()
        self.after(100, self.poll)

    def wait_for_idle(self):
        # Called by the application's shutdown worker, never the Tk thread.
        # The read-only subprocess has its own 30-second timeout and cleanup.
        if self.worker:
            self.worker.join(35)
            if self.worker.is_alive():
                raise RuntimeError('连接权限任务尚未退出，请稍后重试关闭')
