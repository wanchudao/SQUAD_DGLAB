"""DGHub SDK v1 adapter: handshake before heavy imports; no GUI, Node or phone relay."""
from __future__ import annotations
import copy
import json
import logging
import os
import threading
import time
import websocket
from .config import DEFAULTS,resources,user_dir,number,validate
from .logging_utils import event_log,EVENT_LABELS
from .suppression_models import DEFAULT_MODEL, status_for_ui

def host_config(data):
    if data.get('suppression_feedback_enabled',False):raise ValueError('当前DGHUB SDK不支持随状态立即停止的持续反馈，雷霆暂仅提供观察')
    if data.get('death_mode','timed')!='timed':raise ValueError('当前DGHUB接口不支持可靠取消持续反馈，挑战模式暂不可用')
    c=copy.deepcopy(DEFAULTS)
    if not isinstance(data.get('suppression_enabled',False),bool):raise ValueError('压制观察开关必须为布尔值')
    c['suppression_enabled']=data.get('suppression_enabled',False)
    c['suppression_model']=data.get('suppression_model',DEFAULT_MODEL)
    c['operation_mode']=data.get('operation_mode','infantry')
    c['vehicle']['feedback_enabled']=False
    c['vehicle_role']=data.get('vehicle_role','local')
    c['gunner_receive_only']=data.get('gunner_receive_only',False)
    c['vehicle_local_enabled']=data.get('vehicle_local_enabled',False)
    c['driver_local_personal']=data.get('driver_local_personal',False)
    c['vehicle_share'].update(enabled=data.get('vehicle_share_enabled',False),port=data.get('vehicle_share_port',8766),peer_address=data.get('vehicle_peer_address',''),pair_code=data.get('vehicle_pair_code',''))
    for key in ('preset','bleeding_preset','incap_preset','death_preset'):
        if key in data and (not isinstance(data[key],str) or len(data[key])>512):
            raise ValueError('波形预设无效')
    for key in ('capture_mode','window_process','window_title','frame_interval','adapter_index','backend','monitor_device'):
        if key in data:c[key]=data[key]
    if c['backend']=='cpu':c['backend']='directml'
    c['confidence']=data.get('vision_confidence',.85);c['preview']=False
    c['channel']={'a':'A','b':'B','both':'both'}.get(data.get('channel','both'),'invalid')
    for e in c['events']:
        c['events'][e]['duration']=number(data.get(e+'_duration_s',c['events'][e]['duration']),.1,30,e+'时长')
        number(data.get(e+'_delta_pct',{'bleeding':15,'incap':30,'death':50}[e]),0,100,e+'增量',True)
    pure=c['operation_mode']=='vehicle' and c['vehicle_role']=='gunner' and c['gunner_receive_only'] is True
    if not pure and c['capture_mode']=='monitor' and not c['monitor_device']:
        from .win32 import monitors
        index=number(data.get('monitor_index',1),1,64,'显示器编号',True)
        selected=next((m for m in monitors() if m['index']==index),None)
        if selected is None:raise ValueError('所选显示器不存在')
        c['monitor_device']=selected['id']
    return validate(c)

def observer_status(value):
    """Observation fields only; this data never enters the feedback transport."""
    fields=('enabled','model','state','raw_state','score','excluded_fixed_seat','reason','frame_age_ms','feedback_blocked_reason',
            'latency_ms','model_ready','device','source','generation','timestamp')
    result={key:value[key] for key in fields if key in value}
    age=result.get('frame_age_ms')
    if result.get('enabled') and isinstance(age,(int,float)) and age>1000:
        result.update(state='invalid',reason='观察结果已过期（超过1000毫秒）')
    return result

class HostTransport:
    supports_continuous=False
    supports_continuous_update=False
    supports_native_feedback=False
    calibrated=False
    def __init__(self,ws):
        self.ws=ws;self.lock=threading.RLock();self.ready=False;self.paired=False;self.error='';self.epoch=0;self.data={};self.enabled=True
    def send(self,message):
        with self.lock:
            try:self.ws.send(json.dumps(message,ensure_ascii=False));return True
            except Exception as e:self.error=type(e).__name__;self.ready=False;return False
    def submit(self,event,profile,channel):
        with self.lock:
            if event not in ('bleeding','incap','death'):
                return False
            if not self.ready or not self.enabled:
                event_log('反馈','DGHUB未就绪，反馈未提交',level=logging.WARNING,事件=EVENT_LABELS.get(event,event));return False
            preset=self.data.get(event+'_preset') or self.data.get('preset','')
            message=dict(op='trigger',action='both' if preset else 'strength',strength_mode='rollback',delta_pct=self.data.get(event+'_delta_pct',{'bleeding':15,'incap':30,'death':50}[event]),duration_s=profile['duration'],channel=channel.lower(),label='SQUAD: '+event)
            if preset:message['preset']=preset
            # SDK v1 has no trigger acknowledgement; return only socket submission success.
            ok=self.send(message)
            event_log('反馈',EVENT_LABELS.get(event,event)+('反馈已提交DGHUB宿主（非设备执行确认）' if ok else '反馈提交DGHUB失败'),
                      level=logging.INFO if ok else logging.WARNING,通道=channel,增量百分比=message['delta_pct'],持续秒数=profile['duration'],
                      波形预设=preset or '未选择，仅调整强度',原因=None if ok else self.error)
            return ok
    def stop(self):
        # Never send unsupported global clear commands. Already submitted timed actions belong to DGHub.
        event_log('停止','DGHUB停止提交新事件；已提交的定时反馈由宿主按时结束')
        return True
    def close(self):
        with self.lock:self.enabled=False;self.ready=False
        self.ws.close()

def run():
    host=os.environ.get('DGHUB_HOST','127.0.0.1');port=int(os.environ.get('DGHUB_PORT','0'));token=os.environ.get('DGHUB_TOKEN','')
    if host not in ('127.0.0.1','localhost','::1') or not token or not 1<=port<=65535:raise RuntimeError('请从DGHUB启动插件')
    from urllib.parse import quote
    ws=websocket.create_connection(f'ws://{host}:{port}/ws/plugin?token={quote(token,safe="")}',timeout=1,enable_multithread=True,http_no_proxy=['127.0.0.1','localhost'])
    transport=HostTransport(ws);manifest=json.loads((resources()/'dghub/manifest.json').read_text(encoding='utf-8'))
    transport.send({'op':'hello','token':token,'manifest':manifest})
    accepted=False;data={};engine=None;pending_start=False;configured=False;last_status=0;last_state=None
    ephemeral_pair_code=''
    deadline=time.monotonic()+10
    try:
        while True:
            try:
                raw=ws.recv()
                if not raw:break
                message=json.loads(raw)
            except websocket.WebSocketTimeoutException:message={}
            except (ValueError,TypeError):continue
            op=message.get('op')
            if op=='hello_ack':
                if message.get('accepted') is not True:raise RuntimeError('DGHUB拒绝插件：'+str(message.get('reason','')))
                accepted=True
                event_log('连接','DGHUB握手已通过')
            elif op=='ping':transport.send({'op':'pong','t':message.get('t',0)})
            elif op=='stop':break
            elif op=='device_info':
                ready=message.get('connected') is True
                with transport.lock:
                    previous=transport.ready
                    if transport.ready and not ready:transport.epoch+=1;pending_start=False
                    transport.ready=ready;transport.paired=ready
                    if previous!=ready:event_log('连接','DGHUB报告设备已连接' if ready else 'DGHUB报告设备已断开',level=logging.INFO if ready else logging.WARNING)
            elif op in ('config','config_changed'):
                if not accepted:raise RuntimeError('配置到达前未通过握手')
                candidate=dict(data)
                if op=='config':candidate.update(message.get('data',{}))
                else:
                    candidate[message.get('key')]=message.get('value')
                    if message.get('key')=='monitor_index':candidate['monitor_device']=''
                transport.enabled=False
                try:
                    # Legacy/external host configurations may contain an enabled output flag.
                    # Normalize once, then echo the safe value so config_changed converges.
                    corrected=False
                    if candidate.get('vehicle_feedback_enabled') is True:
                        candidate['vehicle_feedback_enabled']=False
                        transport.send({'op':'set_config','key':'vehicle_feedback_enabled','value':False});corrected=True
                    if isinstance(candidate.get('vehicle'),dict) and candidate['vehicle'].get('feedback_enabled') is True:
                        candidate['vehicle']=dict(candidate['vehicle']);candidate['vehicle']['feedback_enabled']=False
                        transport.send({'op':'set_config','key':'vehicle','value':candidate['vehicle']});corrected=True
                    if corrected:
                        transport.send({'op':'status','fields':{'display_status':'DGHUB 载具仅观察，载具反馈已关闭'}})
                        event_log('设置','DGHUB 载具仅观察，已关闭外部载具反馈')
                    incoming_code=candidate.get('vehicle_pair_code','')
                    if incoming_code:
                        if not isinstance(incoming_code,str):raise ValueError('共享配对码无效')
                        ephemeral_pair_code=incoming_code
                        candidate['vehicle_pair_code']=''
                        transport.send({'op':'set_config','key':'vehicle_pair_code','value':''})
                    effective=dict(candidate,vehicle_pair_code=ephemeral_pair_code)
                    cfg=host_config(effective)
                    run_enabled=candidate.get('run_enabled',False)
                    if not isinstance(run_enabled,bool):raise ValueError('运行开关无效')
                    if candidate.get('backend')=='cpu':
                        backup=user_dir('dghub')/f'host_config.cpu.backup.{time.time_ns()}.json'
                        backup.write_text(json.dumps(candidate,ensure_ascii=False,indent=2),encoding='utf-8')
                        candidate['backend']='directml';candidate['run_enabled']=False;run_enabled=False
                        transport.send({'op':'set_config','key':'backend','value':'directml'})
                        transport.send({'op':'set_config','key':'run_enabled','value':False})
                        event_log('配置迁移','旧CPU配置已备份并迁移至DirectML，请在宿主重新开始',备份文件=str(backup))
                    if engine is None:
                        from .engine import Engine
                        engine=Engine(cfg,transport);pending_start=run_enabled
                    else:
                        changed_source=any(cfg[k]!=engine.cfg[k] for k in ('capture_mode','window_process','window_title','monitor_device'))
                        changed_observer=any(cfg[k]!=engine.cfg.get(k,DEFAULTS[k]) for k in ('suppression_enabled','suppression_model','operation_mode','vehicle_role','gunner_receive_only'))
                        engine.configure(cfg)
                        pending_start=run_enabled and not changed_source and not changed_observer
                        if changed_source or changed_observer:
                            candidate['run_enabled']=False
                            transport.send({'op':'set_config','key':'run_enabled','value':False})
                    data=candidate;transport.data=data;transport.enabled=True;configured=True
                    event_log('设置','DGHUB配置已应用',等待自动开始=pending_start)
                    if cfg['capture_mode']=='monitor' and not data.get('monitor_device'):
                        data['monitor_device']=cfg['monitor_device'];transport.send({'op':'set_config','key':'monitor_device','value':cfg['monitor_device']})
                except Exception as e:
                    pending_start=False;transport.enabled=False
                    if engine:
                        engine.pause()
                        with engine.lock:engine.state['error']='配置无效：'+str(e)
                        model_fields=('suppression_model','suppression_enabled')
                        if any(candidate.get(key,DEFAULTS[key])!=engine.cfg[key] for key in model_fields):
                            data=dict(data,run_enabled=False);transport.data=data
                            transport.send({'op':'set_config','key':'run_enabled','value':False})
                            for key in model_fields:
                                if candidate.get(key,DEFAULTS[key])!=engine.cfg[key]:
                                    transport.send({'op':'set_config','key':key,'value':engine.cfg[key]})
                    transport.send({'op':'status','fields':{'display_status':'配置错误，已暂停：'+str(e)}})
                    logging.exception('DGHub configuration rejected')
                    event_log('设置','DGHUB配置无效，已暂停',level=logging.ERROR,原因=str(e))
            if not configured and time.monotonic()>deadline:raise RuntimeError('DGHUB握手或配置超时')
            if engine:
                state=engine.status()
                vehicle_observation=(engine.cfg.get('operation_mode')=='vehicle' and
                                     engine.cfg.get('vehicle',{}).get('feedback_enabled') is False)
                if pending_start and state['model_ready'] and (transport.ready or vehicle_observation):
                    
                    if engine.cfg['vehicle_share']['enabled'] and engine.cfg['vehicle_role'] in ('driver','gunner'):engine.start_share()
                    engine.start();pending_start=False
                if time.monotonic()-last_status>1:
                    status=dict(display_status=state['status']+(' · '+state['error'] if state['error'] else ''),model_ready=state['model_ready'],source=state['source'],device=state['device'],latency_ms=state['latency_ms'],death_mode='timed',challenge_latched=False,death_mode_note='死亡事件仅观察',delivery='观察模式',error=state['error'],startup_check={'title':'SQUAD启动检查','steps':[{'key':'model','title':'B模型与DirectML','state':'ok' if state['model_ready'] else 'pending','detail':state['device'] or state['error'] or '加载中'},{'key':'source','title':'画面采集','state':'ok' if state['capture_ready'] else 'pending','detail':state['source'] or state['status'],'hint':'窗口模式可后台识别；显示器模式只在游戏前台时识别。'}]})
                    if engine.cfg['operation_mode']=='vehicle' and engine.cfg['vehicle_role']=='gunner' and engine.cfg['gunner_receive_only']:
                        status['startup_check']['steps']=[{'key':'receiver','title':'纯接收 · 无本机识别','state':'ok' if state['model_ready'] else 'pending','detail':'无需本机游戏、模型或画面采集；等待驾驶员共享车况。'}]
                    status['suppression']=observer_status(state.get('suppression',{}))
                    status['feedback_engine']=state.get('feedback_engine',{})
                    status['feedback_note']='DGHub SDK v1 中雷霆 2.0 仅提供观察。设备反馈使用独立桌面版。'
                    mode_status=status_for_ui(engine.cfg,status['suppression'],{},
                                              desired=bool(state.get('desired_running')),running=bool(state.get('running')))
                    status['suppression_status']=mode_status['label']+' · '+mode_status['caption']
                    status['vehicle']=state.get('vehicle',{})
                    status['vehicle_role']=state.get('vehicle_role');status['vehicle_share']=state.get('vehicle_share',{})
                    status['vehicle_feedback_note']='DGHUB 载具仅观察，反馈不可用'
                    transport.send({'op':'status','fields':status})
                    (user_dir('dghub')/'status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf-8')
                    last_status=time.monotonic()
    finally:
        with transport.lock:transport.enabled=False;transport.ready=False
        if engine:engine.close()
        transport.close()
