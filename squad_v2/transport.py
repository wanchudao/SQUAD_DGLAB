"""Owned private relay client. A success means relay submission, not device execution."""
from __future__ import annotations
import json
import copy
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import secrets
import socket
import subprocess
import threading
import time
import uuid
import websocket
from .config import resources,user_dir
from .logging_utils import event_log,EVENT_LABELS

def lan_addresses():
    found=[]
    try:
        # The route probe sends no payload and does not require an internet connection.
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
            s.connect(('192.0.2.1',9)); found.append(s.getsockname()[0])
    except OSError: pass
    try: found.extend(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError: pass
    return list(dict.fromkeys(ip for ip in found if not ip.startswith(('127.','169.254.'))))

class Standalone:
    supports_continuous=True
    supports_continuous_update=True
    supports_native_feedback=True
    def __init__(self,cfg):
        self.cfg=cfg; self.lock=threading.RLock(); self.pending={}; self.ws=None; self.proc=None
        self.paired=False; self.ready=False; self.client_id=''; self.caps=None; self.error=''; self.closed=False
        self._close_complete=False
        self.epoch=0
        self._device_epoch=None
        self._emergency_inhibited=False
        self.session_id=uuid.uuid4().hex;self.control_epoch=0;self.last_effective={}
        self._shared_vehicle_task = None
        self._shared_vehicle_pending = set()
        # Presentation-only evidence. Never schedules, retries, or changes output.
        self.last_effective_meta={};self.current_request=None
        from .waveforms import catalog
        catalog()  # Reject invalid bundled waveforms before any connection is made.

    @property
    def calibrated(self):
        """The currently paired APP reported valid device strength limits."""
        with self.lock:
            return self.ready and self.caps is not None

    def _clear_connection_evidence(self):
        self.epoch+=1
        self._shared_vehicle_task = None
        self.last_effective.clear()
        self.last_effective_meta.clear()
        self.current_request=None

    def _output_scope(self):
        with self.lock:
            if self.ready and not self._emergency_inhibited:
                return self.epoch,self.control_epoch,self._device_epoch

    def arm_output(self):
        with self.lock:
            if not self.calibrated:
                return False
            self._emergency_inhibited=False
            return True

    def _send_control(self,message,request_id):
        self.ws.send(json.dumps(dict(message,request_id=request_id,session_id=self.session_id,
                                     control_epoch=self.control_epoch,device_epoch=self._device_epoch)))

    def emergency_stop(self):
        """Inhibit new output and send a clear without waiting for a relay ACK."""
        with self.lock:
            self._emergency_inhibited=True
            self._shared_vehicle_task = None
            self.control_epoch+=1
            self.current_request=None
            self.last_effective.clear()
            self.last_effective_meta.clear()
            for event,result in self.pending.values():
                result.update(success=False,error='反馈已紧急停止')
                event.set()
            if not self.ws:
                return False
            try:
                self._send_control({'type':'stop'},uuid.uuid4().hex)
            except Exception:
                return False
            return True

    def cancel_shared_vehicle(self, guard=None):
        """Cancel a receiver's vehicle task, including a begin still waiting for ACK."""
        with self.lock:
            if guard is not None and not guard():
                return
            task, self._shared_vehicle_task = self._shared_vehicle_task, None
            if task is None:
                return
            task_id, generation, _ = task
            self.control_epoch += 1
            if self.current_request and self.current_request.get('task_id') == task_id:
                self.current_request = None
            for request_id in self._shared_vehicle_pending:
                event, _ = self.pending[request_id]
                event.set()  # Its output scope has just been invalidated.
            if not self.ws:
                return
            try:
                self._send_control(dict(type='continuous_cancel', task_id=task_id, generation=generation),
                                   uuid.uuid4().hex)
            except Exception:
                logging.warning('Shared vehicle cancellation send failed; relay lease will expire')

    def start(self):
        secret=secrets.token_hex(32); root=resources()
        node=root/'runtime/node/node.exe'
        if not node.is_file(): raise RuntimeError('软件包缺少Node运行库，请重新解压完整目录')
        env=os.environ.copy();env.update(SQUAD_RELAY_SECRET=secret,SQUAD_RELAY_PORT=str(self.cfg['relay_port']))
        from .logging_utils import RedactingFormatter
        self.log=RotatingFileHandler(user_dir()/'relay.log',maxBytes=5*1024*1024,backupCount=4,encoding='utf-8')
        self.log.setFormatter(RedactingFormatter('%(asctime)s %(levelname)s %(message)s'))
        self.relay_logger=logging.getLogger('squad.relay.'+self.session_id);self.relay_logger.propagate=False;self.relay_logger.setLevel(logging.INFO);self.relay_logger.addHandler(self.log)
        self.proc=subprocess.Popen([str(node),str(root/'runtime/relay/relay.js')],env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',errors='replace',creationflags=0x08000000)
        def connected(ws):
            self.ws=ws;event_log('连接','私有中继已连接，等待手机配对')
        def message(ws,raw):
            try:
                m=json.loads(raw)
                with self.lock:
                    if m.get('type')=='bind' and m.get('message')=='targetId': self.client_id=m['clientId']
                    elif m.get('type')=='status':
                        previous=(self.paired,self.ready)
                        previous_epoch=self._device_epoch
                        device_epoch=m.get('device_epoch')
                        self._device_epoch=device_epoch if type(device_epoch) is int and device_epoch>=0 else None
                        self.paired=m.get('paired') is True
                        caps=m.get('caps')
                        valid_caps=(isinstance(caps,dict) and set(caps)=={'A','B'}
                                    and all(type(value) is int and 0<=value<=200 for value in caps.values()))
                        self.ready=self.paired and m.get('ready') is True and valid_caps and self._device_epoch is not None
                        self.caps=caps if self.ready else None
                        if previous[1] and (not self.ready or previous_epoch!=self._device_epoch):
                            self._clear_connection_evidence()
                        if previous!=(self.paired,self.ready):
                            event_log('连接','手机已就绪' if self.ready else '手机已配对，等待APP回传强度上限' if self.paired else '手机已断开',
                                      A通道上限=(self.caps or {}).get('A'),B通道上限=(self.caps or {}).get('B'))
                    elif m.get('type')=='ack':
                        item=self.pending.get(m.get('request_id'))
                        if item: item[1].update(m);item[0].set()
                    elif m.get('type')=='applied':
                        if self.ready and m.get('device_epoch')==self._device_epoch and m.get('control_epoch')==self.control_epoch:
                            cleared = m.get('cleared') is True and m['target_strength'] == 0
                            self.last_effective[m['channel']]=m['target_strength']
                            self.last_effective_meta[m['channel']]=dict(
                                value=m['target_strength'], requested=m['requested_strength'],
                                timestamp=time.monotonic(), epoch=self.epoch, control_epoch=self.control_epoch,
                                cleared=cleared)
                            event_log('强度','限幅后的强度已向APP提交（非设备执行确认）',
                                      level=logging.DEBUG if cleared or m.get('updated') else logging.INFO,
                                      通道=m['channel'],请求强度=m['requested_strength'],发送目标强度=m['target_strength'])
                    elif m.get('type')=='break':
                        self.paired=False;self.ready=False;self.caps=None;self._device_epoch=None
                        self._clear_connection_evidence()
                        event_log('连接','手机配对连接已断开，需要重新开始',level=logging.WARNING)
            except Exception: logging.exception('Malformed private relay message')
        def disconnected(ws,*_):
            with self.lock:
                self.ready=False;self.paired=False;self.ws=None;self.caps=None;self._device_epoch=None
                self._clear_connection_evidence()
                for event,result in self.pending.values(): result.update(success=False,error='连接断开');event.set()
            event_log('连接','私有中继连接已关闭',level=logging.INFO if self.closed else logging.WARNING)
        def failed(ws,error):
            self.error=str(error);event_log('连接','私有中继连接异常',level=logging.WARNING,原因=self.error)
        self.app=websocket.WebSocketApp(f"ws://127.0.0.1:{self.cfg['relay_port']}/control?token={secret}",on_open=connected,on_message=message,on_close=disconnected,on_error=failed)
        # Wait for the owned process to listen. Never connect to an unrelated port owner.
        line=[]; done=threading.Event()
        def readline(): line.append(self.proc.stdout.readline());done.set()
        t=threading.Thread(target=readline,daemon=True);t.start()
        self.drain_threads=[]
        def drain(stream,level):
            try:
                for line in stream:
                    self.relay_logger.log(level,line.rstrip()[:8192])
            except (OSError,ValueError):pass
        # stderr must always be drained, including while startup is still waiting.
        stderr_thread=threading.Thread(target=drain,args=(self.proc.stderr,logging.WARNING),daemon=True);stderr_thread.start();self.drain_threads.append(stderr_thread)
        if not done.wait(8) or not line or not line[0] or not json.loads(line[0]).get('ready'):
            self.close();raise RuntimeError('中继启动失败，端口可能被占用；请查看relay.log')
        stdout_thread=threading.Thread(target=drain,args=(self.proc.stdout,logging.INFO),daemon=True);stdout_thread.start();self.drain_threads.append(stdout_thread)
        self.thread=threading.Thread(target=lambda:self.app.run_forever(http_no_proxy=['127.0.0.1','localhost']),daemon=True);self.thread.start()
        until=time.monotonic()+5
        while not self.client_id and time.monotonic()<until: time.sleep(.03)
        if not self.client_id: self.close();raise RuntimeError('本机中继握手失败')
        event_log('连接','私有中继已启动',端口=self.cfg['relay_port'])
    def request(self,message,*,output_scope=None,timeout=1.5,shared_vehicle=None):
        request_id=uuid.uuid4().hex; event=threading.Event(); result={}
        with self.lock:
            if not self.ws or (output_scope is not None and self._output_scope()!=output_scope): return False
            if shared_vehicle is not None:
                if self._shared_vehicle_task is not shared_vehicle or not shared_vehicle[2]():
                    return False
                self._shared_vehicle_pending.add(request_id)
            self.pending[request_id]=(event,result)
            try: self._send_control(message,request_id)
            except Exception:
                self.pending.pop(request_id,None)
                self._shared_vehicle_pending.discard(request_id)
                return False
        event.wait(timeout)
        with self.lock:
            self.pending.pop(request_id,None)
            self._shared_vehicle_pending.discard(request_id)
            ok=result.get('success') is True and (output_scope is None or self._output_scope()==output_scope)
            if not ok:self.error=result.get('error') or ('手机连接或输出状态已改变' if event.is_set() else '中继确认超时')
        return ok
    def continuous_begin(self,task_id,generation,profile,channel):
        guard = profile.get('_shared_vehicle_guard')
        shared_vehicle = None
        with self.lock:
            scope=self._output_scope()
            if scope is None:return False
            if guard is not None:
                if not guard():return False
                shared_vehicle = (task_id, generation, guard)
                self._shared_vehicle_task = shared_vehicle
        from .waveforms import pulse_for
        event=profile.get('_event','death')
        ok=self.request(dict(type='continuous_begin',task_id=task_id,generation=generation,lease_ms=600,
                             channel=channel,strength=profile['strength'],pulse=pulse_for(event,profile),
                             envelope=profile.get('_immediate', event=='suppression')),output_scope=scope,shared_vehicle=shared_vehicle)
        with self.lock:
            ok=ok and self._output_scope()==scope
            if ok:
                self.current_request=dict(event=event,strength=profile['strength'],waveform=profile.get('waveform',event),channel=channel,task_id=task_id,generation=generation,epoch=self.epoch,timestamp=time.monotonic(),expires=time.monotonic()+.6)
        event_log('持续反馈','持续任务已获中继接受' if ok else '持续任务提交失败',level=logging.INFO if ok else logging.WARNING,事件=EVENT_LABELS.get(event,event),请求强度=profile['strength'],通道=channel,原因=None if ok else self.error)
        return ok
    def continuous_renew(self,task_id,generation,*,shared=False):
        with self.lock:
            scope=self._output_scope()
            shared_vehicle = self._shared_vehicle_task
            if shared_vehicle is not None and shared_vehicle[:2] != (task_id, generation):
                shared_vehicle = None
            if shared and shared_vehicle is None:return False
        ok=scope is not None and self.request(dict(type='continuous_renew',task_id=task_id,generation=generation,
                                                   lease_ms=600),output_scope=scope,shared_vehicle=shared_vehicle)
        with self.lock:
            if (self._output_scope()==scope and self.current_request
                    and self.current_request.get('task_id')==task_id and self.current_request.get('generation')==generation):
                if ok:self.current_request['expires']=time.monotonic()+.6
                else:self.current_request=None
        return ok
    def continuous_update(self,task_id,generation,strength,*,shared=False):
        """Change the strength and renew the lease without resetting the waveform."""
        with self.lock:
            scope=self._output_scope()
            shared_vehicle = self._shared_vehicle_task
            if shared_vehicle is not None and shared_vehicle[:2] != (task_id, generation):
                shared_vehicle = None
            if shared and shared_vehicle is None:return False
        if scope is None or type(strength) is not int or not 0<=strength<=200:return False
        ok=self.request(dict(type='continuous_update',task_id=task_id,generation=generation,lease_ms=600,
                             strength=strength),output_scope=scope,timeout=.25,shared_vehicle=shared_vehicle)
        with self.lock:
            ok=ok and self._output_scope()==scope
            if (self._output_scope()==scope and self.current_request
                    and self.current_request.get('task_id')==task_id and self.current_request.get('generation')==generation):
                if ok:self.current_request.update(strength=strength,expires=time.monotonic()+.6)
                else:self.current_request=None
        return ok

    def continuous_cancel(self,task_id,generation):
        with self.lock:
            if self._shared_vehicle_task is not None and self._shared_vehicle_task[:2] == (task_id, generation):
                self._shared_vehicle_task = None
            self.control_epoch+=1
            if self.current_request and self.current_request.get('task_id')==task_id:self.current_request=None
        ok=self.request(dict(type='continuous_cancel',task_id=task_id,generation=generation))
        event_log('持续反馈','持续任务取消请求已获中继确认' if ok else '持续任务取消未获确认，将由租约到期结束',level=logging.INFO if ok else logging.WARNING)
        return ok
    def submit(self,event,profile,channel):
        scope=self._output_scope()
        if scope is None:
            event_log('反馈','手机未就绪，反馈未提交',level=logging.WARNING,事件=EVENT_LABELS.get(event,event));return False
        from .waveforms import pulse_for,catalog
        ok=self.request(dict(type='action',channel=channel,strength=profile['strength'],
                             duration=profile['duration'],pulse=pulse_for(event,profile)),output_scope=scope)
        with self.lock:
            ok=ok and self._output_scope()==scope
            if ok:
                self.current_request=dict(event=event,strength=profile['strength'],waveform=profile.get('waveform',event),channel=channel,epoch=self.epoch,timestamp=time.monotonic(),expires=time.monotonic()+profile['duration']+.15)
        event_log('反馈',EVENT_LABELS.get(event,event)+('反馈已提交（中继确认）' if ok else '反馈提交失败'),
                  level=logging.INFO if ok else logging.WARNING,通道=channel,请求强度=profile['strength'],持续秒数=profile['duration'],
                  波形=catalog()[profile.get('waveform',event)]['name'],原因=None if ok else self.error)
        return ok
    def stop(self):
        with self.lock:
            self.current_request=None
            self._shared_vehicle_task = None
        if not self.ws:return False
        with self.lock:self.control_epoch+=1
        ok=self.request({'type':'stop'})
        event_log('停止','清空波形并归零的请求已获中继确认' if ok else '停止反馈未获中继确认',
                  level=logging.INFO if ok else logging.WARNING,原因=None if ok else self.error)
        return ok
    def qr_url(self,ip):
        if not ip or not self.client_id:return ''
        return f"https://www.dungeon-lab.com/app-download.php#DGLAB-SOCKET#ws://{ip}:{self.cfg['relay_port']}/{self.client_id}"
    def ui_status(self):
        """Read-only receipt evidence; APP submission is not device execution."""
        with self.lock:
            return copy.deepcopy(dict(ready=self.ready,paired=self.paired,calibrated=self.calibrated,error=self.error,caps=self.caps,
                epoch=self.epoch,applied=self.last_effective_meta,request=self.current_request,request_evidence=True))
    def close(self):
        # closed marks the close request (also used by websocket callbacks).
        # It must not make a failed partial cleanup look complete on retry.
        if self._close_complete:return
        self.closed=True
        self.stop()
        if hasattr(self,'app'): self.app.close()
        if self.proc:
            if self.proc.stdin:
                try:self.proc.stdin.close()
                except OSError:pass
            try:self.proc.wait(3)
            except subprocess.TimeoutExpired:self.proc.terminate();self.proc.wait(3)
            for thread in getattr(self,'drain_threads',[]):thread.join(2)
            if any(thread.is_alive() for thread in getattr(self,'drain_threads',[])):
                raise RuntimeError('私有中继日志线程仍在退出，请重试关闭')
            if self.proc.stdout:self.proc.stdout.close()
            if self.proc.stderr:self.proc.stderr.close()
        if hasattr(self,'thread'):self.thread.join(2)
        if hasattr(self,'thread') and self.thread.is_alive():
            raise RuntimeError('私有中继连接线程仍在退出，请重试关闭')
        if hasattr(self,'log'):self.relay_logger.removeHandler(self.log);self.log.close()
        self._close_complete=True
