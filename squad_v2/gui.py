"""Dedicated desktop UI. All Tk objects are accessed exclusively by its main thread."""
from __future__ import annotations
import copy
import json
import logging
import os
import queue
import secrets
import sys
import threading
import time
from pathlib import Path
import tkinter as tk
from tkinter import ttk,messagebox,filedialog
import zipfile
from PIL import Image,ImageTk
import qrcode
from . import VERSION,win32
from .config import load,save,validate,user_dir
from .transport import Standalone,lan_addresses
from .logging_utils import RecentLogHandler,event_log,redact
from .suppression_models import CLASSIC_MODEL, MODEL_CHOICES, MODELS_BY_ID, model_guide


def receive_only(cfg):
    return cfg.get('operation_mode') == 'vehicle' and cfg.get('vehicle_role') == 'gunner' and cfg.get('gunner_receive_only') is True


def startup_config():
    cfg = load()
    if '--receive-only' in sys.argv:
        # Apply before any desktop enumeration or Engine construction. Never auto-start.
        cfg = copy.deepcopy(cfg)
        cfg.update(operation_mode='vehicle', vehicle_role='gunner', gunner_receive_only=True)
        cfg['vehicle_share']['enabled'] = True
    return validate(cfg)


class Desktop(tk.Tk):
    def report_callback_exception(self,exc,value,tb):
        logging.error('Desktop callback failed',exc_info=(exc,value,tb))
        # Windowed builds have no stderr. Keep the error visible and stop output off the UI thread.
        try:self.summary.set('界面发生错误，正在停止反馈；详情见诊断日志')
        except tk.TclError:pass
        if self.engine:threading.Thread(target=self.engine.stop,daemon=True).start()

    def __init__(self,cfg):
        super().__init__();self.cfg=cfg;self.engine=None;self.transport=None;self.api=None;self.closing=False
        self.log_handler=RecentLogHandler();logging.getLogger().addHandler(self.log_handler);self.log_cursor=0
        self.export_buttons=[];self.export_busy=False;self.export_thread=None
        self.jobs=queue.Queue();self.photo=None;self.qr_photo=None;self.qr_value=None;self.background_busy=False;self.restart_required=False;self.permission_busy=False
        self.title('SQUAD DG-LAB  '+VERSION);self.geometry('1120x760');self.minsize(960,680)
        self.configure(background='#eef2f6'); self.option_add('*Font',('Microsoft YaHei UI',10))
        style=ttk.Style(self);style.theme_use('vista');style.configure('Header.TLabel',font=('Microsoft YaHei UI',18,'bold'))
        style.configure('State.TLabel',font=('Microsoft YaHei UI',11,'bold'))
        self.protocol('WM_DELETE_WINDOW',self.shutdown)
        outer=ttk.Frame(self,padding=16);outer.pack(fill='both',expand=True)
        ttk.Label(outer,text='SQUAD DG-LAB',style='Header.TLabel').pack(anchor='w')
        self.summary=tk.StringVar(value='正在初始化，请稍候…')
        ttk.Label(outer,textvariable=self.summary,style='State.TLabel').pack(anchor='w',pady=(6,12))
        notebook=ttk.Notebook(outer);notebook.pack(fill='both',expand=True);self.notebook=notebook
        self.home=ttk.Frame(notebook,padding=12);settings=ttk.Frame(notebook,padding=16);diag=ttk.Frame(notebook,padding=16)
        self.permissions_tab=ttk.Frame(notebook)
        self.logs_tab=ttk.Frame(notebook,padding=16)
        self.vehicle_tab=ttk.Frame(notebook,padding=12)
        notebook.add(self.home,text='运行与连接');notebook.add(self.vehicle_tab,text='载具');notebook.add(settings,text='反馈与设置');notebook.add(self.permissions_tab,text='连接权限');notebook.add(self.logs_tab,text='运行日志');notebook.add(diag,text='诊断与说明')
        sources=ttk.LabelFrame(self.home,text='识别来源',padding=10);sources.pack(fill='x')
        self.mode=tk.StringVar(value='游戏窗口' if cfg['capture_mode']=='window' else '显示器')
        self.mode_combo=ttk.Combobox(sources,textvariable=self.mode,values=['游戏窗口','显示器'],state='readonly',width=12)
        self.mode_combo.grid(row=0,column=0,padx=(0,8))
        self.target=tk.StringVar();self.target_combo=ttk.Combobox(sources,textvariable=self.target,state='readonly',width=55)
        self.target_combo.grid(row=0,column=1,sticky='ew');sources.columnconfigure(1,weight=1)
        self.refresh_source_button=ttk.Button(sources,text='刷新目标',command=self.refresh_targets);self.refresh_source_button.grid(row=0,column=2,padx=8)
        self.apply_source_button=ttk.Button(sources,text='应用来源',command=self.apply_source);self.apply_source_button.grid(row=0,column=3)
        self.mode.trace_add('write',lambda *_:self.refresh_targets())
        body=ttk.Frame(self.home);body.pack(fill='both',expand=True,pady=12);body.columnconfigure(0,weight=1);body.rowconfigure(0,weight=1)
        preview=ttk.LabelFrame(body,text='识别预览',padding=8);preview.grid(row=0,column=0,sticky='nsew',padx=(0,12))
        self.canvas=tk.Canvas(preview,bg='#17232f',highlightthickness=0,width=640,height=320)
        self.canvas.pack(fill='both',expand=True);self.canvas.create_text(300,170,text='纯接收模式：不采集本机画面' if receive_only(cfg) else '等待有效游戏画面',fill='#c5d2df',font=('Microsoft YaHei UI',14),tags='placeholder')
        self.details=tk.StringVar(value='纯接收 · 无本机识别' if receive_only(cfg) else 'B模型 · 门槛0.85 · 完整画面1280输入')
        ttk.Label(preview,textvariable=self.details).pack(anchor='w',pady=(8,0))
        self.suppression_status=tk.StringVar(value='雷霆压制（BETA）已关闭')
        ttk.Label(preview,textvariable=self.suppression_status,wraplength=680).pack(anchor='w',pady=(6,0))
        self.preview=tk.BooleanVar(value=cfg['preview'])
        ttk.Checkbutton(preview,text='显示识别预览',variable=self.preview,command=self.toggle_preview).pack(anchor='w')
        connection=ttk.LabelFrame(body,text='手机连接',padding=10);connection.grid(row=0,column=1,sticky='ns')
        self.connection=tk.StringVar(value='中继初始化中');ttk.Label(connection,textvariable=self.connection,wraplength=235).pack(anchor='w')
        self.lan=tk.StringVar(value=cfg['lan_ip'] or next(iter(lan_addresses()),''))
        ttk.Label(connection,text='配对使用的电脑局域网地址').pack(anchor='w',pady=(12,4))
        ttk.Combobox(connection,textvariable=self.lan,values=lan_addresses(),width=23).pack(fill='x')
        ttk.Button(connection,text='更新二维码',command=self.update_qr).pack(fill='x',pady=6)
        self.qr_label=ttk.Label(connection,text='等待中继');self.qr_label.pack(pady=4)
        ttk.Label(connection,text='电脑与手机连接同一局域网。\n请在APP中设置合适的强度上限。',wraplength=235).pack(anchor='w',pady=8)
        ttk.Button(connection,text='配置连接权限',command=lambda:notebook.select(self.permissions_tab)).pack(fill='x',pady=4)
        controls=ttk.Frame(self.home);controls.pack(fill='x')
        self.start_button=ttk.Button(controls,text='开始本机反馈',state='disabled',command=lambda:self.operation(self.engine.start if self.engine else None))
        self.start_button.pack(side='left',ipadx=16)
        ttk.Button(controls,text='暂停',command=lambda:self.operation(self.engine.pause if self.engine else None)).pack(side='left',padx=8)
        ttk.Button(controls,text='停止本机反馈',command=lambda:self.operation(self.engine.stop_local_feedback if self.engine else None)).pack(side='left')
        self.source_note=tk.StringVar(value='窗口模式可后台运行；显示器模式切出游戏暂停。')
        ttk.Label(controls,textvariable=self.source_note).pack(side='right')
        self.build_settings(settings);self.build_vehicle(self.vehicle_tab);self.build_diagnostics(diag);self.build_logs(self.logs_tab)
        from .firewall_dialog import FirewallPanel
        self.permission_panel=FirewallPanel(self.permissions_tab,
            lambda:self.closing or self.background_busy or bool(self.engine and self.engine.status()['desired_running']),
            lambda value:setattr(self,'permission_busy',value),lambda:notebook.select(self.home))
        self.permission_panel.pack(fill='both',expand=True)
        notebook.bind('<<NotebookTabChanged>>',lambda _:
            self.permission_panel.refresh() if notebook.select()==str(self.permissions_tab) and not self.permission_panel.has_queried else None)
        self.refresh_targets();self.update_idletasks()
        max_width,max_height=self.winfo_screenwidth()-48,self.winfo_screenheight()-64
        required_width,required_height=self.winfo_reqwidth(),self.winfo_reqheight()
        self.minsize(min(max(960,required_width),max_width),min(max(680,required_height),max_height))
        self.geometry(f'{min(max(1120,required_width),max_width)}x{min(max(760,required_height),max_height)}')
        self.after(100,self.poll)
        event_log('软件','桌面界面已打开',版本=VERSION)
    def destroy(self):
        if hasattr(self,'log_handler'):
            logging.getLogger().removeHandler(self.log_handler);self.log_handler.close()
        super().destroy()
    def build_settings(self,frame):
        self.backend=tk.StringVar(value='显卡 DirectML')
        ttk.Label(frame,text='推理设备').grid(row=0,column=0,sticky='w',pady=8)
        ttk.Label(frame,text='显卡 DirectML').grid(row=0,column=1,sticky='w')
        self.adapters=[] if receive_only(self.cfg) else win32.adapters();self.adapter=tk.StringVar(value='自动选择独立显卡')
        choices=['自动选择独立显卡']+[f"{a['index']} · {a['name']}" for a in self.adapters if not a['software']]
        if self.cfg['adapter_index']>=0:self.adapter.set(next((v for v in choices if v.startswith(str(self.cfg['adapter_index'])+' ·')),choices[0]))
        ttk.Combobox(frame,textvariable=self.adapter,values=choices,state='readonly',width=48).grid(row=0,column=2,padx=12)
        self.interval=tk.StringVar(value=str(self.cfg['frame_interval']));self.confidence=tk.StringVar(value=str(self.cfg['confidence']))
        ttk.Label(frame,text='识别间隔（秒）').grid(row=1,column=0,sticky='w',pady=8);ttk.Entry(frame,textvariable=self.interval,width=12).grid(row=1,column=1,sticky='w')
        ttk.Label(frame,text='置信度门槛（默认0.85）').grid(row=2,column=0,sticky='w',pady=8);ttk.Entry(frame,textvariable=self.confidence,width=12).grid(row=2,column=1,sticky='w')
        self.channel=tk.StringVar(value=self.cfg['channel'])
        ttk.Label(frame,text='反馈通道').grid(row=3,column=0,sticky='w',pady=8);ttk.Combobox(frame,textvariable=self.channel,values=['A','B','both'],state='readonly',width=12).grid(row=3,column=1,sticky='w')
        self.relay_port=tk.StringVar(value=str(self.cfg['relay_port']));self.api_port=tk.StringVar(value=str(self.cfg['api_port']))
        ttk.Label(frame,text='服务端口（重启生效）').grid(row=4,column=0,sticky='w',pady=8)
        ports=ttk.Frame(frame);ports.grid(row=4,column=1,columnspan=2,sticky='w')
        ttk.Label(ports,text='中继').pack(side='left');ttk.Entry(ports,textvariable=self.relay_port,width=8).pack(side='left',padx=8)
        ttk.Label(ports,text='兼容API').pack(side='left');ttk.Entry(ports,textvariable=self.api_port,width=8).pack(side='left',padx=8)
        from .waveforms import catalog
        self.waveform_names={key:item['name'] for key,item in catalog().items()}
        self.waveform_keys={name:key for key,name in self.waveform_names.items()}
        self.profiles={}
        for row,(event,label) in enumerate((('bleeding','流血'),('incap','倒地'),('death','死亡')),5):
            ttk.Label(frame,text=label).grid(row=row,column=0,sticky='w',pady=10)
            strength=tk.StringVar(value=str(self.cfg['events'][event]['strength']));duration=tk.StringVar(value=str(self.cfg['events'][event]['duration']))
            waveform=tk.StringVar(value=self.waveform_names[self.cfg['events'][event].get('waveform',event)])
            self.profiles[event]=(strength,duration,waveform)
            cell=ttk.Frame(frame);cell.grid(row=row,column=1,columnspan=2,sticky='w')
            ttk.Label(cell,text='强度（0～200整数）').pack(side='left');ttk.Entry(cell,textvariable=strength,width=7).pack(side='left',padx=8)
            ttk.Label(cell,text='持续秒数').pack(side='left');duration_entry=ttk.Entry(cell,textvariable=duration,width=8);duration_entry.pack(side='left',padx=8)
            if event=='death':self.death_duration_entry=duration_entry
            ttk.Label(cell,text='波形模板').pack(side='left',padx=(12,0))
            ttk.Combobox(cell,textvariable=waveform,values=list(self.waveform_keys),state='readonly',width=22).pack(side='left',padx=8)
        ttk.Label(frame,text='死亡反馈模式').grid(row=8,column=0,sticky='w',pady=8)
        self.death_mode=tk.StringVar(value='一次也不能死（需重启软件清除）' if self.cfg['death_mode']=='challenge' else '定时反馈（默认5秒）')
        self.death_combo=ttk.Combobox(frame,textvariable=self.death_mode,values=['定时反馈（默认5秒）','一次也不能死（需重启软件清除）'],state='readonly',width=34)
        self.death_combo.grid(row=8,column=1,columnspan=2,sticky='w')
        self.death_mode.trace_add('write',lambda *_:self.death_duration_entry.configure(state='disabled' if self.death_mode.get().startswith('一次') else 'normal'))
        self.death_duration_entry.configure(state='disabled' if self.cfg['death_mode']=='challenge' else 'normal')
        ttk.Label(frame,text='实际强度受APP各通道上限限制。波形可分别选择；挑战触发后暂停或停止不会清除记录。',wraplength=850).grid(row=9,column=0,columnspan=3,sticky='w',pady=(8,0))
        self.suppression_enabled=tk.BooleanVar(value=self.cfg.get('suppression_enabled',False))
        ttk.Checkbutton(frame,text='启用雷霆压制识别（BETA，可仅观察）',variable=self.suppression_enabled).grid(row=10,column=0,columnspan=3,sticky='w',pady=8)
        self.suppression_feedback_enabled=tk.BooleanVar(value=self.cfg['suppression_feedback_enabled'])
        cell=ttk.Frame(frame);cell.grid(row=11,column=0,columnspan=3,sticky='w')
        ttk.Checkbutton(cell,text='压制反馈（BETA）：有压制时持续，结束即停',variable=self.suppression_feedback_enabled,command=lambda:self.suppression_enabled.set(True) if self.suppression_feedback_enabled.get() else None).pack(side='left')
        self.suppression_strength=tk.StringVar(value=str(self.cfg['suppression_strength']))
        ttk.Label(cell,text='强度0～200').pack(side='left',padx=(10,0));ttk.Entry(cell,textvariable=self.suppression_strength,width=6).pack(side='left',padx=6)
        self.suppression_waveform=tk.StringVar(value=self.waveform_names[self.cfg['suppression_waveform']])
        ttk.Combobox(cell,textvariable=self.suppression_waveform,values=list(self.waveform_keys),state='readonly',width=20).pack(side='left')
        cell=ttk.Frame(frame);cell.grid(row=12,column=0,columnspan=3,sticky='w',pady=6)
        ttk.Label(cell,text='流血＋压制（BETA）强度').pack(side='left')
        self.suppression_blend=tk.StringVar(value='取较高值' if self.cfg['suppression_blend']=='max' else '相加后限幅')
        ttk.Combobox(cell,textvariable=self.suppression_blend,values=['取较高值','相加后限幅'],state='readonly',width=14).pack(side='left',padx=6)
        ttk.Label(cell,text='共存时用压制波形，压制结束切回流血；濒死／死亡优先。').pack(side='left')
        cell=ttk.Frame(frame);cell.grid(row=13,column=0,columnspan=3,sticky='w',pady=6)
        ttk.Label(cell,text='压制识别模型').pack(side='left')
        self.suppression_model_choices={model['label']:model['value'] for model in MODEL_CHOICES}
        self.suppression_model=tk.StringVar(value=MODELS_BY_ID[self.cfg['suppression_model']]['label'])
        ttk.Combobox(cell,textvariable=self.suppression_model,values=list(self.suppression_model_choices),state='readonly',width=28).pack(side='left',padx=6)
        ttk.Button(cell,text='模型选择指南（BETA）',command=lambda:messagebox.showinfo(
            '雷霆 2.0（BETA）｜模型选择指南',model_guide().split('\n\n',1)[1].replace('## ',''),parent=self)).pack(side='left')
        ttk.Label(frame,text='保存设置会暂停当前识别，之后请重新点击开始。').grid(row=14,column=0,columnspan=3,sticky='w',pady=(8,4))
        ttk.Button(frame,text='保存并应用设置',command=self.apply_settings).grid(row=15,column=0,columnspan=2,sticky='w')
        from .config import MIGRATION_NOTICE
        if MIGRATION_NOTICE:ttk.Label(frame,text=MIGRATION_NOTICE,wraplength=850).grid(row=16,column=0,columnspan=3,sticky='w',pady=8)
    def build_vehicle(self,frame):
        from .vehicle_config import COMPONENTS, LABELS
        self.vehicle_labels=LABELS; self.vehicle_parts=copy.deepcopy(self.cfg['vehicle']['components'])
        self.vehicle_mode=tk.StringVar(value='载具' if self.cfg['operation_mode']=='vehicle' else '步兵')
        top=ttk.Frame(frame);top.pack(fill='x')
        ttk.Label(top,text='运行模式').pack(side='left')
        ttk.Combobox(top,textvariable=self.vehicle_mode,values=('步兵','载具'),state='readonly',width=8).pack(side='left',padx=8)
        ttk.Label(top,text='应用后暂停识别，需重新点击开始').pack(side='left')
        ttk.Button(top,text='应用模式',command=self.apply_vehicle_mode).pack(side='left',padx=8)
        ttk.Button(top,text='新载具（重建基线）',command=lambda:self.operation(self.engine.new_vehicle if self.engine else None)).pack(side='left')
        share=ttk.Frame(frame);share.pack(fill='x',pady=4)
        roles={'local':'本机','driver':'驾驶员分享','gunner':'炮手接收'}
        self.vehicle_role=tk.StringVar(value=roles.get(self.cfg.get('vehicle_role'),'本机'))
        ttk.Label(share,text='角色').pack(side='left')
        ttk.Combobox(share,textvariable=self.vehicle_role,values=list(roles.values()),state='readonly',width=11).pack(side='left',padx=4)
        self.vehicle_local_enabled=tk.BooleanVar(value=self.cfg.get('vehicle_local_enabled',False))
        self.driver_local_personal=tk.BooleanVar(value=self.cfg.get('driver_local_personal',False))
        self.share_enabled=tk.BooleanVar(value=self.cfg.get('vehicle_share',{}).get('enabled',False))
        ttk.Checkbutton(share,text='本机载具HUD自用',variable=self.vehicle_local_enabled).pack(side='left')
        ttk.Checkbutton(share,text='驾驶员本机人物',variable=self.driver_local_personal).pack(side='left')
        ttk.Checkbutton(share,text='启用共享',variable=self.share_enabled).pack(side='left')
        receiver=ttk.Frame(frame);receiver.pack(fill='x',pady=4)
        self.gunner_receive_only=tk.BooleanVar(value=self.cfg.get('gunner_receive_only',False))
        self.receiver_check=ttk.Checkbutton(receiver,text='纯接收（无需本机游戏）',variable=self.gunner_receive_only)
        self.receiver_check.pack(side='left')
        ttk.Label(receiver,text='仅炮手接收可用；不识别本机流血、倒地、死亡或压制（BETA）。保存后手动启动共享；反馈需APP就绪后手动开始。',wraplength=700).pack(side='left',padx=8)
        self.vehicle_role.trace_add('write',lambda *_:self.update_receiver_option())
        self.update_receiver_option()
        link=ttk.Frame(frame);link.pack(fill='x',pady=4)
        self.share_address=tk.StringVar(value=self.cfg.get('vehicle_share',{}).get('peer_address',''))
        self.share_code=tk.StringVar(value=self.cfg.get('vehicle_share',{}).get('pair_code',''))
        self.share_port=tk.StringVar(value=str(self.cfg.get('vehicle_share',{}).get('port',8766)))
        for label,var,width in (('驾驶员地址',self.share_address,20),('配对码（重启重填）',self.share_code,28),('端口',self.share_port,6)):
            ttk.Label(link,text=label).pack(side='left');ttk.Entry(link,textvariable=var,width=width).pack(side='left',padx=3)
        ttk.Button(link,text='启动共享/连接',command=lambda:self.operation(self.engine.start_share if self.engine else None)).pack(side='left',padx=3)
        ttk.Button(link,text='停止共享',command=lambda:self.operation(self.engine.stop_share if self.engine else None)).pack(side='left')
        self.share_status=tk.StringVar(value='共享：未启动')
        ttk.Label(frame,textvariable=self.share_status,wraplength=930).pack(anchor='w')
        self.vehicle_status=tk.StringVar(value='载具：等待观察')
        ttk.Label(frame,textvariable=self.vehicle_status,wraplength=930).pack(anchor='w',pady=8)
        self.vehicle_feedback=tk.BooleanVar(value=self.cfg['vehicle']['feedback_enabled'])
        row=ttk.Frame(frame);row.pack(fill='x')
        ttk.Checkbutton(row,text='启用载具反馈（默认关闭）',variable=self.vehicle_feedback).pack(side='left')
        self.vehicle_interval=tk.StringVar(value=str(self.cfg['vehicle']['frame_interval']))
        ttk.Label(row,text='识别间隔：固定0.2秒').pack(side='left',padx=(16,4))
        self.vehicle_selected=tk.StringVar(value=LABELS[COMPONENTS[0]]);self.vehicle_previous=COMPONENTS[0]
        ttk.Label(row,text='编辑模块').pack(side='left',padx=(16,4))
        selector=ttk.Combobox(row,textvariable=self.vehicle_selected,values=[LABELS[k] for k in COMPONENTS],state='readonly',width=12);selector.pack(side='left')
        selector.bind('<<ComboboxSelected>>',self.switch_vehicle_part)
        ttk.Label(frame,text='圆环反馈实验版：车体、弹药架、炮塔、发动机与行走装置分别设置。比例是HUD可见填充；缺失或不可读不触发，载具反馈默认关闭。',wraplength=920).pack(anchor='w',pady=5)
        box=ttk.Frame(frame);box.pack(fill='x');self.vehicle_vars={}
        fields=(('enabled','启用'),('damage_enabled','下降反馈'),('low_enabled','低档反馈'),
                ('damage_max_strength','下降最大强度'),('damage_full_scale_pp','满强度下降比例点'),('damage_duration','下降时长'),('damage_waveform','下降波形'),
                ('low_threshold_pct','低档阈值%（退出+5）'),('low_strength','低档持续强度'),('low_waveform','低档波形'),
                ('entry_strength','进入低档强度'),('entry_duration','进入低档时长'),('entry_waveform','进入低档波形'),
                ('worsen_strength','低档恶化强度'),('worsen_duration','低档恶化时长'),('worsen_waveform','低档恶化波形'))
        for i,(key,label) in enumerate(fields):
            r=i//4;col=(i%4)*2
            if key in ('enabled','damage_enabled','low_enabled'):
                var=tk.BooleanVar();ttk.Checkbutton(box,text=label,variable=var).grid(row=r,column=col,columnspan=2,sticky='w',padx=4,pady=6)
            else:
                var=tk.StringVar();ttk.Label(box,text=label).grid(row=r,column=col,sticky='w',padx=4,pady=6)
                if key.endswith('_waveform'):
                    ttk.Combobox(box,textvariable=var,values=list(self.waveform_keys),state='readonly',width=13).grid(row=r,column=col+1,sticky='w')
                else:ttk.Entry(box,textvariable=var,width=8).grid(row=r,column=col+1,sticky='w')
            self.vehicle_vars[key]=var
        self.load_vehicle_part(COMPONENTS[0])
        ttk.Label(frame,text='强度范围 0～200；保存会暂停识别。不可读和首次建立基线不会视为受损。').pack(anchor='w',pady=8)
        ttk.Button(frame,text='保存并应用载具设置',command=self.apply_vehicle_settings).pack(anchor='w')
    def store_vehicle_part(self,key):
        for field,var in self.vehicle_vars.items():self.vehicle_parts[key][field]=var.get()
    def load_vehicle_part(self,key):
        for field,var in self.vehicle_vars.items():
            value=self.vehicle_parts[key][field]
            var.set(self.waveform_names.get(value,value) if field.endswith('_waveform') else value)
    def switch_vehicle_part(self,_event=None):
        self.store_vehicle_part(self.vehicle_previous);self.vehicle_previous=next(k for k,v in self.vehicle_labels.items() if v==self.vehicle_selected.get());self.load_vehicle_part(self.vehicle_previous)
    def apply_vehicle_mode(self):
        try:
            c=copy.deepcopy(self.cfg);c['operation_mode']='vehicle' if self.vehicle_mode.get()=='载具' else 'infantry';self.apply_cfg(c)
        except Exception as e:messagebox.showerror('模式无效',str(e),parent=self)
    def apply_vehicle_settings(self):
        try:
            self.store_vehicle_part(self.vehicle_previous);c=copy.deepcopy(self.cfg)
            c['vehicle_role']={'本机':'local','驾驶员分享':'driver','炮手接收':'gunner'}[self.vehicle_role.get()]
            c['gunner_receive_only']=self.gunner_receive_only.get() and c['vehicle_role']=='gunner'
            c['vehicle_local_enabled']=self.vehicle_local_enabled.get();c['driver_local_personal']=self.driver_local_personal.get()
            c['vehicle_share'].update(enabled=self.share_enabled.get(),peer_address=self.share_address.get().strip(),pair_code=self.share_code.get().strip(),port=int(self.share_port.get()))
            c['vehicle']['feedback_enabled']=self.vehicle_feedback.get();c['vehicle']['frame_interval']=float(self.vehicle_interval.get())
            for name,part in self.vehicle_parts.items():
                for key,value in part.items():
                    if key.endswith('_waveform'):value=self.waveform_keys.get(value,value)
                    elif key not in ('enabled','damage_enabled','low_enabled'):value=float(value)
                    c['vehicle']['components'][name][key]=value
            self.apply_cfg(c)
        except Exception as e:messagebox.showerror('载具设置无效',str(e),parent=self)
    def update_receiver_option(self):
        gunner=self.vehicle_role.get()=='炮手接收'
        self.receiver_check.configure(state='normal' if gunner else 'disabled')
        if not gunner:self.gunner_receive_only.set(False)
    @staticmethod
    def format_vehicle(value):
        from .vehicle_config import COMPONENTS, LABELS
        if not isinstance(value,dict) or not value.get('hud_valid'):return '载具：等待有效画面（完整1080p驾驶位）'
        parts=value.get('components') or {};output=[]
        for key in COMPONENTS:
            item=parts.get(key) or {};ratio=item.get('ratio')
            if isinstance(ratio,(int,float)) and not isinstance(ratio,bool) and 0<=ratio<=1:
                output.append(f"{LABELS[key]} 可见{ratio*100:.0f}%"+(' 低档' if item.get('low') else '')+('（仅观察）' if not item.get('feedback_eligible',False) else ''))
            else:output.append(f"{LABELS[key]} 不可读")
        return '载具：'+' · '.join(output)+(' · 基线就绪' if value.get('baseline_ready') else ' · 基线未就绪')
    def build_diagnostics(self,frame):
        ttk.Label(frame,text='B模型识别流血与倒地；死亡为连续画面规则判断。\n已知：地图遮挡流血时可能出现极短漏检。\nAMD为兼容目标，本包没有AMD实体显卡验证结论。').pack(anchor='w',pady=8)
        ttk.Label(frame,text='API：仅本机访问，POST /trigger需Bearer令牌；令牌保存在用户目录api_token.txt。').pack(anchor='w',pady=8)
        ttk.Button(frame,text='打开设置与日志目录',command=lambda:os.startfile(user_dir())).pack(anchor='w',pady=8)
        export=ttk.Button(frame,text='导出日志与诊断ZIP（不包含令牌）',command=self.export_diagnostics);export.pack(anchor='w',pady=8);self.export_buttons.append(export)
        self.diagnostic_text=tk.Text(frame,height=15,width=90,wrap='word');self.diagnostic_text.pack(fill='both',expand=True,pady=8)
    def build_logs(self,frame):
        ttk.Label(frame,text='运行日志',font=('Microsoft YaHei UI',16,'bold')).pack(anchor='w')
        ttk.Label(frame,text='查看识别结果、反馈提交、暂停与断连原因。仅记录状态变化，不逐帧刷屏。').pack(anchor='w',pady=(8,12))
        actions=ttk.Frame(frame);actions.pack(fill='x',pady=(0,10))
        self.log_autoscroll=tk.BooleanVar(value=True)
        ttk.Checkbutton(actions,text='自动滚动',variable=self.log_autoscroll).pack(side='left')
        ttk.Button(actions,text='清空显示',command=self.clear_log_view).pack(side='left',padx=8)
        ttk.Button(actions,text='打开日志目录',command=lambda:os.startfile(user_dir())).pack(side='left')
        export=ttk.Button(actions,text='导出日志与诊断',command=self.export_diagnostics);export.pack(side='right');self.export_buttons.append(export)
        content=ttk.Frame(frame);content.pack(fill='both',expand=True)
        self.log_text=tk.Text(content,state='disabled',wrap='word',height=18,width=90)
        scroll=ttk.Scrollbar(content,orient='vertical',command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');self.log_text.pack(side='left',fill='both',expand=True)
        self.log_text.tag_configure('warning',foreground='#8c5b00');self.log_text.tag_configure('error',foreground='#bd2525')
        ttk.Label(frame,text='界面最多显示1000行；清空显示不删除文件。后台程序日志自动轮换，导出不包含配对令牌。').pack(anchor='w',pady=(10,0))
    def clear_log_view(self):
        self.log_cursor=self.log_handler.clear_view()
        self.log_text.configure(state='normal');self.log_text.delete('1.0','end');self.log_text.configure(state='disabled')
    def refresh_logs(self):
        self.log_cursor,rows=self.log_handler.since(self.log_cursor)
        if not rows:return
        self.log_text.configure(state='normal')
        for text in rows:
            tag='error' if '[错误]' in text or '[严重错误]' in text else 'warning' if '[提醒]' in text else ''
            self.log_text.insert('end',text+'\n',tag)
        count=int(self.log_text.index('end-1c').split('.')[0])
        if count>1000:self.log_text.delete('1.0',f'{count-1000}.0')
        if self.log_autoscroll.get():self.log_text.see('end')
        self.log_text.configure(state='disabled')
    def refresh_targets(self):
        try:
            pure=receive_only(self.cfg)
            self.mode_combo.configure(state='disabled' if pure else 'readonly')
            self.target_combo.configure(state='disabled' if pure else 'readonly')
            self.refresh_source_button.configure(state='disabled' if pure else 'normal')
            self.apply_source_button.configure(state='disabled' if pure else 'normal')
            self.source_note.set('纯接收：无需游戏来源；共享可独立观察，反馈需手动开始。' if pure else '窗口模式可后台运行；显示器模式切出游戏暂停。')
            if pure:
                self.targets=[];self.target_combo['values']=[];self.target.set('纯接收模式：无需选择本机游戏来源')
                return
            if self.mode.get()=='游戏窗口':
                self.targets=win32.windows();labels=[f"{w['process']} · {w['title']}" for w in self.targets]
                selected=next((i for i,w in enumerate(self.targets) if w['process'].casefold()==self.cfg['window_process'].casefold() and (not self.cfg['window_title'] or self.cfg['window_title'] in w['title'])),None)
            else:
                self.targets=win32.monitors();labels=[f"{m['index']} · {m['name']} · {m['width']}×{m['height']}" for m in self.targets]
                selected=next((i for i,m in enumerate(self.targets) if self.cfg['monitor_device'] in (m['id'],m['device'])),0 if self.targets else None)
            self.target_combo['values']=labels
            if selected is not None:self.target_combo.current(selected)
            else:self.target.set('未找到游戏窗口，请打开游戏后刷新')
        except Exception as e:self.summary.set(str(e))
    def operation(self,fn):
        if fn is None or self.closing or self.background_busy or self.permission_busy:return
        self.background_busy=True
        def run():
            try:fn();self.jobs.put(('done',None))
            except Exception as e:logging.exception('Desktop operation failed');self.jobs.put(('error',str(e)))
        threading.Thread(target=run,daemon=True).start()
    def apply_cfg(self,c):
        c=validate(c)
        ports_changed=any(c[k]!=self.cfg[k] for k in ('relay_port','api_port'))
        if self.engine is None and not ports_changed:
            self.summary.set('后台尚未就绪，请稍后应用；端口冲突可在设置页修改后重启');return
        def apply():
            if self.engine:self.engine.configure(c)
            save(c)
            self.jobs.put(('cfg',c))
            if ports_changed:self.jobs.put(('restart',None))
        self.operation(apply)
    def apply_source(self):
        try:
            if receive_only(self.cfg):return
            index=self.target_combo.current()
            if index<0:raise ValueError('请选择有效目标')
            target=self.targets[index];c=copy.deepcopy(self.cfg)
            c['capture_mode']='window' if self.mode.get()=='游戏窗口' else 'monitor'
            if c['capture_mode']=='window':c['window_process']=target['process'];c['window_title']=target['title']
            else:c['monitor_device']=target['id']
            self.apply_cfg(c)
        except Exception as e:messagebox.showerror('来源设置',str(e),parent=self)
    def apply_settings(self):
        try:
            c=copy.deepcopy(self.cfg);c['backend']='directml';c['suppression_enabled']=self.suppression_enabled.get() or self.suppression_feedback_enabled.get()
            c['suppression_feedback_enabled']=self.suppression_feedback_enabled.get()
            c['suppression_model']=self.suppression_model_choices[self.suppression_model.get()]
            c['suppression_strength']=float(self.suppression_strength.get())
            c['suppression_waveform']=self.waveform_keys[self.suppression_waveform.get()]
            c['suppression_blend']='max' if self.suppression_blend.get()=='取较高值' else 'sum'
            c['death_mode']='challenge' if self.death_mode.get().startswith('一次') else 'timed'
            c['adapter_index']=-1 if self.adapter.get()=='自动选择独立显卡' else int(self.adapter.get().split(' ·')[0])
            c['frame_interval']=float(self.interval.get());c['confidence']=float(self.confidence.get());c['channel']=self.channel.get()
            c['relay_port']=float(self.relay_port.get());c['api_port']=float(self.api_port.get())
            for e,(s,d,w) in self.profiles.items():c['events'][e]={'strength':float(s.get()),'duration':float(d.get()),'waveform':self.waveform_keys[w.get()]}
            c['preview']=self.preview.get();c['lan_ip']=self.lan.get();self.apply_cfg(c)
        except Exception as e:messagebox.showerror('设置无效',str(e),parent=self)
    def toggle_preview(self):
        if self.background_busy:self.preview.set(self.cfg['preview']);return
        enabled=self.preview.get();self.cfg['preview']=enabled;c=copy.deepcopy(self.cfg)
        def apply():
            if self.engine:
                with self.engine.lock:self.engine.cfg['preview']=enabled
            save(c)
        self.operation(apply)
    def update_qr(self):
        import ipaddress
        if self.background_busy:return
        try:
            ip=ipaddress.ip_address(self.lan.get())
            if ip.version!=4 or ip.is_loopback or ip.is_unspecified:raise ValueError('请输入电脑的局域网IPv4地址')
            self.cfg['lan_ip']=str(ip);save(self.cfg)
        except ValueError as e:messagebox.showerror('局域网地址',str(e),parent=self)
        self.qr_value=None
    def export_diagnostics(self):
        if self.export_busy or self.closing:return
        destination=filedialog.asksaveasfilename(parent=self,defaultextension='.zip',initialfile='SQUAD诊断.zip',filetypes=[('ZIP','*.zip')])
        if not destination:return
        self.export_busy=True
        for button in self.export_buttons:button.configure(state='disabled')
        state=self.engine.status() if self.engine else {};cfg=copy.deepcopy(self.cfg)
        recent='\n'.join(self.log_handler.since(0)[1])+'\n'
        def export():
            try:
                with zipfile.ZipFile(destination,'w',zipfile.ZIP_DEFLATED) as z:
                    z.writestr('status.json',redact(json.dumps(state,ensure_ascii=False,indent=2)))
                    z.writestr('settings.json',redact(json.dumps(cfg,ensure_ascii=False,indent=2)))
                    z.writestr('运行日志.txt',recent)
                    for p in user_dir().glob('*.log*'):
                        try:z.writestr('logs/'+p.name,redact(p.read_text(encoding='utf-8',errors='replace')))
                        except FileNotFoundError:pass  # A concurrent rotation can retire this old file.
                event_log('诊断','日志与诊断已导出');self.jobs.put(('exported',destination))
            except Exception as e:
                event_log('诊断','导出失败',level=logging.ERROR,原因=str(e));self.jobs.put(('export_error',str(e)))
            finally:self.jobs.put(('export_done',None))
        self.export_thread=threading.Thread(target=export,daemon=True);self.export_thread.start()
    @staticmethod
    def format_suppression(value,feedback=None):
        labels={'disabled':'关闭','loading':'加载中','present':'受压制','absent':'未触发压制',
                'uncertain':'未触发压制','invalid':'等待有效画面','error':'识别异常'}
        state=value.get('state','disabled')
        age=value.get('frame_age_ms')
        if value.get('enabled') and isinstance(age,(int,float)) and age>1000:
            state='invalid'
        model=MODELS_BY_ID.get(value.get('model'),MODELS_BY_ID[CLASSIC_MODEL])['label']
        feedback=feedback or {}
        if feedback.get('enabled'):
            event=feedback.get('event') if feedback.get('active') else None
            from .logging_utils import EVENT_LABELS
            text=EVENT_LABELS.get(event,'待命').removesuffix('（BETA）')
            return f"{model}（BETA） · {labels.get(state,'识别异常')} · 当前反馈：{text}"
        return f"{model}（BETA） · {labels.get(state,'识别异常')} · 仅观察"
    def poll(self):
        try:
            while True:
                kind,value=self.jobs.get_nowait()
                if kind=='services':self.transport,self.engine,self.api=value;self.qr_value=None
                elif kind=='cfg':self.cfg=value;self.refresh_targets()
                elif kind=='restart':self.restart_required=True
                elif kind=='error':messagebox.showerror('操作失败',value,parent=self)
                elif kind=='exported' and not self.closing:messagebox.showinfo('日志与诊断已保存',value,parent=self)
                elif kind=='export_error' and not self.closing:messagebox.showerror('导出失败',value,parent=self)
                elif kind=='export_done':
                    self.export_busy=False
                    for button in self.export_buttons:button.configure(state='normal')
                elif kind=='closed':self.destroy();return
                if kind in ('done','error'):self.background_busy=False
        except queue.Empty:pass
        if self.engine:
            state=self.engine.status();self.summary.set(state['status']+(' · '+state['error'] if state['error'] else ''))
            pure=receive_only(self.cfg)
            if state.get('challenge_latched'):
                self.death_mode.set('一次也不能死（需重启软件清除）') if not self.death_mode.get().startswith('一次') else None
                self.death_combo.configure(state='disabled')
            self.start_button['state']='normal' if state['model_ready'] and (not pure or self.transport.ready) and not self.background_busy and not self.permission_busy and not self.closing and not self.restart_required else 'disabled'
            self.connection.set('手机已就绪' if self.transport.ready else '已配对，等待APP回传强度上限' if self.transport.paired else '等待手机扫码配对')
            self.details.set(f"{state['device']} · 来源：{state['source'] or '尚未开始'} · 尺寸：{state['size'] or '—'} · 推理：{state['latency_ms'] or '—'} ms")
            self.suppression_status.set(self.format_suppression(state.get('suppression',{}),state.get('feedback',{})))
            self.vehicle_status.set(self.format_vehicle(state.get('vehicle',{})))
            if pure:
                self.details.set('纯接收 · 无本机识别 · 无本机画面 · 仅接收驾驶员共享车况')
                self.suppression_status.set('本机流血／倒地／死亡／压制（BETA）识别：关闭')
                if not state.get('vehicle',{}).get('hud_valid'):self.vehicle_status.set('载具：等待驾驶员共享有效车况；无需本机游戏画面')
            shared=state.get('vehicle_share',{});pair=self.engine.pairing_info() or {}
            self.share_status.set('共享：'+('已连接' if shared.get('connected') else '等待连接' if shared.get('running') else '已停止')+(' · '+shared['error'] if shared.get('error') else '')+(' · 配对码：'+pair['pair_code'] if pair.get('pair_code') and shared.get('running') else ''))
            self.diagnostic_text.delete('1.0','end');self.diagnostic_text.insert('end',json.dumps(state,ensure_ascii=False,indent=2))
            # Worker publishes complete immutable images by reference; it never mutates them later.
            frame=self.engine.preview
            if frame is not None and self.preview.get() and not pure:
                im=Image.fromarray(frame[:,:,::-1]);im.thumbnail((max(self.canvas.winfo_width(),1),max(self.canvas.winfo_height(),1)))
                self.photo=ImageTk.PhotoImage(im,master=self);self.canvas.delete('all');self.canvas.create_image(self.canvas.winfo_width()/2,self.canvas.winfo_height()/2,image=self.photo)
            else:
                self.photo=None
                placeholder='纯接收模式：不采集本机画面\n等待驾驶员共享车况' if pure else '预览已关闭' if not self.preview.get() else '等待有效游戏画面'
                self.canvas.delete('all');self.canvas.create_text(self.canvas.winfo_width()/2,self.canvas.winfo_height()/2,text=placeholder,fill='#c5d2df',font=('Microsoft YaHei UI',14))
            qr=self.transport.qr_url(self.lan.get()) if not self.restart_required else ''
            if qr and qr!=self.qr_value:
                self.qr_value=qr;im=qrcode.make(qr).get_image().resize((220,220))
                self.qr_photo=ImageTk.PhotoImage(im,master=self);self.qr_label.configure(image=self.qr_photo,text='')
        if self.restart_required:
            self.summary.set('端口已保存，请关闭并重新打开软件');self.qr_label.configure(image='',text='请重启以应用新端口')
        if self.closing:self.summary.set('正在停止反馈并退出，请稍候…')
        self.refresh_logs()
        self.after(150,self.poll)
    def shutdown(self):
        if self.closing:return
        if self.permission_panel.mutating:
            messagebox.showinfo('连接权限操作进行中','请先完成或取消 Windows 授权，等待状态返回后再退出。',parent=self);return
        self.closing=True;self.start_button['state']='disabled'
        def close():
            try:
                if self.engine:self.engine.close()
                if self.api:self.api.close()
                if self.transport:self.transport.close()
                self.permission_panel.wait_for_idle()
                export_thread=getattr(self,'export_thread',None)
                if export_thread:
                    export_thread.join(10)
                    if export_thread.is_alive():raise RuntimeError('日志导出尚未完成，请稍后重试退出')
                self.jobs.put(('closed',None))
            except Exception as e:
                logging.exception('Shutdown failed');self.jobs.put(('error',str(e)));self.closing=False
        threading.Thread(target=close,daemon=True).start()

def run():
    cfg=startup_config();window=Desktop(cfg)
    def services():
        transport=None
        try:
            from .engine import Engine
            from .api import API
            transport=Standalone(cfg);transport.start();engine=Engine(cfg,transport)
            token=secrets.token_hex(32);p=user_dir()/'api_token.txt';p.write_text(token,encoding='ascii')
            try:api=API(engine,cfg['api_port'],token)
            except OSError as e:
                logging.warning('Compatibility API unavailable: %s',e);api=None
                window.jobs.put(('error','兼容API端口被占用；桌面功能仍可使用'))
            if window.closing:
                engine.close();transport.close()
                if api:api.close()
            else:window.jobs.put(('services',(transport,engine,api)))
        except Exception as e:
            logging.exception('Services initialization failed')
            if transport:transport.close()
            window.jobs.put(('error',str(e)))
    threading.Thread(target=services,daemon=True).start();window.mainloop()
