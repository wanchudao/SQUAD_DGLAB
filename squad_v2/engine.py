"""One persistent inference worker, generation-checked frames and serialized output."""
from __future__ import annotations
import copy
from contextlib import contextmanager
import logging
import math
import threading
import time
import uuid
import cv2
import numpy as np
from .config import local_personal_recognition,resources,validate
from .rules import Rules,COOLDOWN
from .logging_utils import event_log,EVENT_LABELS
from .feedback_policy import FeedbackPolicy
from .feedback_engine import FeedbackEngine, SUPPRESSION_SAMPLE_SECONDS
from .hud_observation import HudObservation, suppression_observation
from .suppression_models import (
    MODEL_THRESHOLDS, SUPPRESSION_CAPTURE_SHAPES, open_observer, suppression_allowed, suppression_output_enabled,
)
from .vehicle_state import VehicleState
from .vehicle_share import SharedVehicleService

class Engine:
    def __init__(self,cfg,transport):
        self.lock=threading.RLock();self.cfg=validate(cfg);self.transport=transport
        self._configuration_lock=threading.Lock()
        self._model_load_lock=threading.Lock()
        self._stop_requested = threading.Event()
        self._arming_lock = threading.Lock()
        self._pending_stops = 0
        self._queued_stop = False
        self.generation=0;self.desired=False;self.quit=threading.Event();self.wake=threading.Event()
        self.rules=Rules();self.detector=None;self.capture=None;self.preview=None;self._last_detection_key=None
        self._capture_geometry = None
        self.challenge_latched=False;self._challenge_task=None;self._challenge_profile=None
        self._challenge_from_black_screen=False
        if suppression_output_enabled(self.cfg) and not getattr(transport,'supports_continuous',False):
            raise ValueError('当前宿主不支持随状态停止的压制反馈，可保留雷霆观察')
        if self.cfg['vehicle']['feedback_enabled'] and not getattr(transport,'supports_continuous',False):
            raise ValueError('当前DGHUB仅支持载具观察')
        self.feedback_policy=FeedbackPolicy(self.cfg['frame_interval'],self.cfg['suppression_blend'],
                                            suppression_threshold=MODEL_THRESHOLDS[self.cfg['suppression_model']])
        self.feedback_engine=FeedbackEngine(self.cfg)
        self.hud_observation=HudObservation()
        self._reset_feedback()
        self._feedback_task=None;self._feedback_signature=None;self._feedback_renewed=0.
        self.suppression_observer=None;self._suppression_observer_key=None
        self.vehicle_reader=None;self.vehicle_tracker=VehicleState(self.cfg['vehicle'])
        self.output_armed=False
        self._armed_transport_epoch=None
        self._share_stop_requested=threading.Event()
        self.share=self._make_share(self.cfg);self.share_running=False;self._remote_session=None;self._remote_valid_until=None
        self._remote_scope=None;self._remote_watermark=None;self._remote_seq=None
        self.state={'status':'初始化中','model_ready':False,'capture_ready':False,'source':'','size':None,'device':'','latency_ms':None,'last_event':'','error':'','running':False}
        self.state['observations']={'classes':[],'scores':{},'timestamp':None,'generation':0,'source':''}
        self.state['suppression']=self._empty_suppression('等待开始')
        self.state['vehicle']=self._empty_vehicle('等待开始')
        self.state['feedback']={'enabled':suppression_output_enabled(self.cfg),'event':None,'active':False,'reason':'等待开始'}
        self._status_cache=copy.deepcopy(dict(self.state,desired_running=False,generation=0,connected=False,paired=False,transport_error=''))
        self.thread=threading.Thread(target=self._run,name='SQUAD-inference',daemon=True);self.thread.start()
        self.lease_thread=threading.Thread(target=self._lease_loop,name='SQUAD-challenge-lease',daemon=True);self.lease_thread.start()
    def _set_state(self,**fields):
        before=(self.state['status'],self.state['error'])
        self.state.update(fields)
        if before!=(self.state['status'],self.state['error']):
            event_log('状态',self.state['status'],level=logging.WARNING if self.state['error'] else logging.INFO,
                      原因=self.state['error'] or None,
                      来源=self.state['source'] or None,
                      尺寸=self.state['size'] if self.state['running'] else None,
                      显卡=self.state['device'] if self.state['running'] else None)
    def _record_detections(self,detections,threshold,*,dark_fraction=None,occlusion=None):
        key=tuple(sorted({d['name'] for d in detections}))
        if key==self._last_detection_key:return
        self._last_detection_key=key
        scores='、'.join(EVENT_LABELS.get(name,name)+' '+f"{max(d['score'] for d in detections if d['name']==name):.3f}" for name in key)
        event_log('识别','识别到'+ '、'.join(EVENT_LABELS.get(name,name) for name in key) if key else '未检测到流血或倒地提示',
                  置信度=scores or None,门槛=threshold,
                  暗像素比例=round(dark_fraction,3) if dark_fraction is not None else None,遮挡=occlusion)
    def status(self):
        # GUI polling must never wait for a transport timeout held under the output lock.
        if not self.lock.acquire(blocking=False):return self._aged_status(self._status_cache)
        try:
            self._status_cache=copy.deepcopy(dict(self.state,desired_running=self.desired,generation=self.generation,connected=self.transport.ready,paired=getattr(self.transport,'paired',self.transport.ready),transport_error=getattr(self.transport,'error',''),death_mode=self.cfg['death_mode'],challenge_latched=self.challenge_latched,vehicle_role=self.cfg.get('vehicle_role','local'),vehicle_share=self.share.status(),feedback_armed=self.output_armed))
            active = self.state['feedback'] if self.state['feedback']['active'] else None
            if self._challenge_profile:
                active = dict(self._challenge_profile, event='death')
            self._status_cache['feedback_engine'] = dict(
                self.feedback_engine.status(time.monotonic()),
                armed=self.output_armed, running=self.state['running'], model=self.cfg['suppression_model'],
                device_calibrated=self._device_ready(), output_supported=self._native_feedback(),
                output={key: active[key] for key in ('event', 'strength', 'waveform')} if active else None,
            )
            return self._aged_status(self._status_cache)
        finally:self.lock.release()
    def pairing_info(self):
        return self.share.pairing_info()
    def _make_share(self,cfg):
        share=SharedVehicleService(cfg)
        share.on_remote_invalidation=lambda: self._cancel_shared_vehicle_output(lambda: self.share is share)
        return share
    @staticmethod
    def _suppression_key(cfg):
        if suppression_allowed(cfg) and cfg['suppression_enabled']:
            return cfg['backend'],cfg['adapter_index'],cfg['suppression_model']
    def _empty_suppression(self,reason,state=None):
        key=self._suppression_key(self.cfg)
        enabled=key is not None
        ready=(enabled and self.suppression_observer is not None and self._suppression_observer_key==key)
        return dict(enabled=enabled,model=self.cfg['suppression_model'],
                    state=state or ('invalid' if enabled else 'disabled'),raw_state=None,
                    score=None,excluded_fixed_seat=False,reason=reason,frame_age_ms=None,latency_ms=None,
                    model_ready=ready,device=getattr(self.suppression_observer,'device','') if ready else '',
                    source='',generation=self.generation,timestamp=None)
    def _vehicle_mode(self):
        return self.cfg.get('operation_mode')=='vehicle'
    def _receiver_only(self):
        return self._vehicle_mode() and self.cfg.get('vehicle_role')=='gunner' and self.cfg.get('gunner_receive_only',False)
    def _native_feedback(self):
        return getattr(self.transport, 'supports_native_feedback',
                       getattr(self.transport, 'supports_continuous', False))

    def _device_ready(self):
        return bool(self.transport.ready and getattr(self.transport, 'calibrated', self.transport.ready))

    def _uses_policy(self):
        return self._native_feedback()

    def _reset_feedback(self):
        self.feedback_engine.reset()
        self.hud_observation.reset()
        self._death_seen = self._death_handled = self._input_safe = False
        self._death_frame_floor = None

    def _clear_output(self):
        # One session-wide stop invalidates both continuous task types and any
        # queued request. Do not send per-task cancels first: they can block on
        # acknowledgements and add stop latency (especially outside _stopping
        # during a vehicle switch). Forgetting the local ids is enough because
        # the relay stop is the authoritative cancellation boundary.
        self._challenge_task = self._challenge_profile = None
        self._feedback_task = self._feedback_signature = None
        if 'feedback' in self.state:
            self.state['feedback'].update(active=False, event=None, strength=None, waveform=None)
        if 'vehicle' in self.state:
            self.state['vehicle'].update(
                feedback_active=False, feedback_event=None, feedback_component=None,
                feedback_reason='当前无载具输出' if self.cfg['vehicle']['feedback_enabled'] else '载具反馈关闭')
        self.transport.stop()

    def _interrupt_local_evidence(self, reason):
        if self.feedback_engine.input_state != reason:
            self.feedback_engine.interrupt(time.monotonic(), reason)
        self._interrupt_death_observation()
        self.feedback_policy.interrupt()

    def _unsafe_input(self, reason):
        self._interrupt_local_evidence(reason)
        if self._input_safe or self._feedback_task is not None or self._challenge_task is not None:
            self._clear_output()
        self._input_safe = False
        self.state['feedback'].update(active=False, event=None, reason=reason, strength=None, waveform=None)

    def _interrupt_death_observation(self):
        self._death_frame_floor = time.monotonic()
        self.rules.interrupt()

    def _empty_vehicle(self,reason):
        value=self.vehicle_tracker.snapshot()
        value.update(enabled=self._vehicle_mode(),hud_valid=False,reason=reason,timestamp=None,
                     frame_age_ms=None,latency_ms=None,baseline_ready=False,feedback_enabled=self.cfg['vehicle']['feedback_enabled'],
                     feedback_active=False,feedback_reason=reason,feedback_event=None,feedback_component=None)
        return value
    def _invalidate_vehicle(self,reason):
        if self.vehicle_reader is not None:
            getattr(self.vehicle_reader,'clear',lambda:None)()
        if self.cfg.get('vehicle_role')=='driver' and self.share_running:
            self.share.publish({},time.monotonic(),'',self.generation)
        self.vehicle_tracker.reset(reason)
        self.state['vehicle']=self._empty_vehicle(reason)
        self.feedback_policy.vehicle=None
    def _publish_vehicle(self,result,frame):
        before=self.state.get('vehicle',{})
        value=self.vehicle_tracker.observe(result,frame.timestamp,frame.source,frame.generation)
        value.update(enabled=True,hud_valid=result.get('hud_valid',False),reason=result.get('reason',''),
                     timestamp=frame.timestamp,frame_age_ms=max(0,(time.monotonic()-frame.timestamp)*1000),
                     latency_ms=result.get('latency_ms'),calibration_sha256=result.get('calibration_sha256'),
                     feedback_enabled=self.cfg['vehicle']['feedback_enabled'],
                     feedback_active=before.get('feedback_active',False),feedback_event=before.get('feedback_event'),
                     feedback_component=before.get('feedback_component'),
                     feedback_reason=before.get('feedback_reason','等待有效反馈') if self.cfg['vehicle']['feedback_enabled'] else '载具反馈关闭')
        self.state['vehicle']=value
        now = time.monotonic()
        if self.cfg.get('vehicle_role')=='gunner' and (self._vehicle_incap_blocked(now) or any(e in self.feedback_policy.timed and now<self.feedback_policy.timed[e]['end'] for e in ('incap','death'))):
            self.vehicle_tracker.suppress_transients()
        for change in value.get('changes',[]):
            event_log('载具读数','已确认可见净下降（非游戏内部伤害量）',组件=change['component'],下降比例点=change['delta_pp'],载具会话=value['session_id'])
        if before.get('session_id')==value['session_id'] and value['hud_valid']:
            for key,part in value.get('components',{}).items():
                old=before.get('components',{}).get(key,{})
                if part.get('readable') and part.get('eligible') and old.get('low',False)!=part.get('low',False):
                    event_log('载具状态','进入低档' if part.get('low') else '已稳定恢复至低档退出阈值',组件=key,载具会话=value['session_id'])
        if (before.get('hud_valid'),before.get('reason'))!=(value['hud_valid'],value['reason']):
            event_log('载具观察',value['reason'] or '载具HUD有效',可见HUD=value['hud_valid'])
        if not value['hud_valid']:
            self._cancel_vehicle_feedback()
    def new_vehicle(self):
        with self.lock:
            # Changing generation also invalidates any in-flight reader result.
            self.generation+=1
            self._cancel_feedback();self._cancel_challenge();self.transport.stop()
            self.share.reset_vehicle();self._remote_session=None
            self.feedback_policy.reset();self.rules.interrupt();self._reset_feedback()
            self._invalidate_vehicle('已重新确认载具，等待新基线')
            self.preview=None
            event_log('载具会话','手动新载具：旧基线和待发事件已清除',挑战保留=self.challenge_latched)
        self.wake.set()
    def _aged_status(self,value):
        result=copy.deepcopy(value);s=result.get('suppression',{})
        if self._stop_requested.is_set():
            result['feedback_armed'] = False
            result['feedback'].update(active=False, event=None, strength=None, waveform=None)
            if 'feedback_engine' in result:
                result['feedback_engine'].update(armed=False, output=None)
        # Read-only UI evidence: historical detections are never current badges.
        observed=result.get('observations',{})
        stamp=observed.get('timestamp')
        if (not result.get('running') or stamp is None or not 0<=time.monotonic()-stamp<=1
            or observed.get('generation')!=result.get('generation') or self._receiver_only()):
            observed.update(classes=[],scores={})
        if s.get('timestamp') is not None:
            s['frame_age_ms']=max(0.,(time.monotonic()-s['timestamp'])*1000)
            if s['frame_age_ms']>1000:
                s.update(state='invalid',score=None,raw_state=None,excluded_fixed_seat=False,reason='画面已过期或连接不可用')
        v=result.get('vehicle',{})
        if v.get('timestamp') is not None:
            v['frame_age_ms']=max(0.,(time.monotonic()-v['timestamp'])*1000)
            if v['frame_age_ms']>1000:
                v.update(hud_valid=False,baseline_ready=False,feedback_active=False,reason='载具画面已过期')
                for p in v.get('components',{}).values():p.update(ratio=None,readable=False,eligible=False,feedback_eligible=False)
        if self._vehicle_mode() and self.cfg.get('vehicle_role')=='gunner' and not self._shared_feedback_allowed():
            v.update(hud_valid=False,baseline_ready=False,feedback_active=False,feedback_event=None,feedback_component=None)
            for p in v.get('components',{}).values():p.update(ratio=None,readable=False,eligible=False,feedback_eligible=False)
            if (result['feedback'].get('event') or '').startswith('vehicle_'):
                result['feedback'].update(active=False,event=None,strength=None,waveform=None)
                if 'feedback_engine' in result:result['feedback_engine']['output']=None
        return result
    def _invalidate_suppression(self,reason,state=None):
        before=self.state.get('suppression',{})
        current=self._empty_suppression(reason,state)
        if (state is None and before.get('state')=='error' and not current['model_ready']
            and before.get('generation')==current['generation'] and before.get('model')==current['model']):
            current.update(state='error',reason=before['reason'])
        self.state['suppression']=current
        self.feedback_policy.invalidate_suppression()
        self._stop_for_invalid_suppression()
        if (before.get('state'),before.get('reason'))!=(current['state'],current['reason']):
            event_log('压制观察',reason,状态=current['state'])
    def _publish_suppression(self, result, frame, occlusion=None):
        model = self.cfg['suppression_model']
        observation = suppression_observation(result, MODEL_THRESHOLDS[model], occluded=occlusion)
        if observation == 'invalid':
            self._invalidate_suppression('压制推理结果无效', 'invalid')
            return
        before = self.state['suppression']
        now = time.monotonic()
        current = dict(result, enabled=True, model=model, source=frame.source, generation=frame.generation,
                       timestamp=frame.timestamp, frame_age_ms=(now-frame.timestamp)*1000,
                       observation=observation)
        self.state['suppression'] = current
        self.feedback_engine.observe_suppression(observation, now, frame.timestamp, reason=occlusion)
        self._sync_feedback(now)
        if (before.get('state'), before.get('reason')) != (current['state'], current.get('reason')):
            event_log('压制观察', current.get('reason') or current['state'], 模型=model,
                      状态=current['state'], 模型分数=round(current['score'], 4))
    def configure(self,cfg):
        cfg=validate(cfg)
        with self._configuration_lock:
            self._configure_validated(cfg)
    def _configure_validated(self,cfg):
        key=self._suppression_key(cfg)
        replacement=None
        with self.lock:
            if self.challenge_latched and cfg['death_mode']!='challenge':raise ValueError('挑战已触发，只有彻底退出并重启软件才能更改死亡模式')
            if cfg['death_mode']=='challenge' and not getattr(self.transport,'supports_continuous',False):raise ValueError('当前DGHUB接口不支持可靠取消持续反馈，挑战模式暂不可用')
            if suppression_output_enabled(cfg) and not getattr(self.transport,'supports_continuous',False):raise ValueError('当前宿主不支持随状态停止的压制反馈，可保留雷霆观察')
            if cfg['vehicle']['feedback_enabled'] and not getattr(self.transport,'supports_continuous',False):raise ValueError('当前DGHUB仅支持载具观察')
            warmup=key is not None and key!=self._suppression_key(self.cfg)
            if warmup:
                self._pause('正在验证压制模型，请等待切换结果')
        # Warm up before publishing a new model ID or letting the caller save it.
        # The engine lock stays available for pause and status while DirectML loads.
        if warmup:
            try:
                with self._model_load_lock:
                    replacement=open_observer(cfg['suppression_model'],cfg['adapter_index'])
            except Exception as exc:
                logging.exception('Suppression model switch failed')
                with self.lock:
                    self._set_state(status='压制模型切换失败，原设置已保留',error=str(exc))
                raise RuntimeError('压制模型切换失败：'+str(exc)) from exc
        with self.lock:
            if self.quit.is_set():raise RuntimeError('程序正在退出，无法应用设置')
            if self.challenge_latched and cfg['death_mode']!='challenge':raise ValueError('挑战已触发，只有彻底退出并重启软件才能更改死亡模式')
            self._pause('来源或设置已更改，请点击开始')
            self.share.close();self.share=self._make_share(cfg);self.share_running=False;self.desired=False;self._remote_session=None;self._remote_valid_until=None
            self._remote_scope=None;self._remote_watermark=None;self._remote_seq=None
            self.cfg=cfg;self.generation+=1;self.preview=None;self.state['error']=''
            if replacement is not None or key!=self._suppression_observer_key:
                self.suppression_observer=replacement
                self._suppression_observer_key=key if replacement is not None else None
            self.feedback_policy=FeedbackPolicy(cfg['frame_interval'],cfg['suppression_blend'],
                                                suppression_threshold=MODEL_THRESHOLDS[cfg['suppression_model']])
            self.feedback_engine=FeedbackEngine(cfg)
            self._reset_feedback()
            self.vehicle_tracker=VehicleState(cfg['vehicle'])
            self._invalidate_vehicle('设置已更改，等待重新开始')
            self.vehicle_reader=None
            self.state['feedback']['enabled']=suppression_output_enabled(cfg)
            self._invalidate_suppression('设置已更改，等待重新开始')
            event_log('设置','设置已应用，等待重新开始',来源='纯接收（无本机画面）' if self._receiver_only() else '游戏窗口' if cfg['capture_mode']=='window' else '显示器',门槛=None if self._receiver_only() else cfg['confidence'],识别间隔秒=None if self._receiver_only() else cfg['frame_interval'])
        self.wake.set()
    def start(self):
        with self.lock:
            if self.quit.is_set() or not self.thread.is_alive():raise RuntimeError('识别线程已停止，请重新打开软件')
            if self._configuration_lock.locked():raise RuntimeError('正在应用设置，请稍后开始识别')
            observation = not self._native_feedback() or self._vehicle_mode() and (not self.cfg['vehicle']['feedback_enabled'] or self.cfg.get('vehicle_role')=='driver')
            if not self._device_ready() and not observation: raise RuntimeError('手机未就绪：请完成配对并等待APP回传强度信息；载具关闭反馈时可独立观察')
            if self.cfg['death_mode']=='challenge' and not getattr(self.transport,'supports_continuous',False):raise RuntimeError('当前宿主暂不支持挑战模式')
            with self._arming_lock:
                if self._pending_stops or self._queued_stop:
                    raise RuntimeError('正在停止反馈，请稍后重新开始')
                if self._native_feedback() and self._device_ready():
                    arm = getattr(self.transport, 'arm_output', None)
                    if arm is not None and not arm():
                        raise RuntimeError('APP校准信息已失效，请重新确认连接')
                self._stop_requested.clear()
            if not self.desired or not self.output_armed:
                self._reset_feedback()
            if self._receiver_only():
                # Observation never arms output. An explicit start drops all pre-arm
                # transient events and establishes a new local feedback baseline.
                self._cancel_feedback();self.feedback_policy.reset();self._invalidate_vehicle('纯接收开始，等待新基线')
                self.output_armed=bool(self._native_feedback() and self._device_ready() and self.cfg['vehicle']['feedback_enabled'])
                self._armed_transport_epoch=self.transport.epoch if self.output_armed else None
                self.desired=True;self._set_state(status='纯接收 · 无本机识别',model_ready=True,capture_ready=False,error='')
            else:
                if (not self.output_armed and self._vehicle_mode()
                        and self.cfg.get('vehicle_role')=='driver'):
                    # Driver observation can queue drop transients while the APP is off.
                    # Rebaseline local feedback without disturbing live shared readings.
                    self.vehicle_tracker.reset('载具反馈启动，等待新基线')
                    self.feedback_policy.vehicle=None
                    self.state['vehicle']=self._empty_vehicle('载具反馈启动，等待新基线')
                self.output_armed=bool(self._native_feedback() and self._device_ready())
                self._armed_transport_epoch=self.transport.epoch if self.output_armed else None
                self.desired=True;self._set_state(status='等待有效游戏窗口画面' if self.cfg['capture_mode']=='window' else '等待游戏前台')
            event_log('操作','已点击开始识别')
        self.wake.set()
    def _disarm_driver(self,text):
        # APP failure or stopping local feedback must not stop the sharing capture.
        self.rules.reset();self._last_detection_key=None
        self.output_armed=False;self._clear_output();self.desired=True
        self.feedback_policy.reset();self.vehicle_tracker.reset('local_feedback_disarmed');self._reset_feedback()
        self._set_state(status=text+' · 车况共享继续',error='')
    def _pause(self,text):
        self.desired=False;self.rules.reset();self._last_detection_key=None;self._set_state(status=text,running=False,capture_ready=False)
        if not local_personal_recognition(self.cfg):
            self.preview = None
        self.output_armed=False;self._clear_output()
        self.feedback_policy.reset();self._reset_feedback()
        self._invalidate_vehicle(text);self._invalidate_suppression(text)
        if self.challenge_latched:event_log('挑战','输出已暂停，挑战标记保留；重新开始后继续，只有退出重启可清除')
    def _handle_output_failure(self,text):
        if self._receiver_only():
            self.output_armed=False;self._clear_output()
            self.feedback_policy.reset();self._reset_feedback()
            self._invalidate_vehicle('本机APP反馈已解除，等待新基线')
            self._set_state(status=text+' · 纯接收观察继续',error='')
        elif self.share_running and self.cfg.get('vehicle_role')=='driver':
            self._disarm_driver(text)
        else:self._pause(text)
    def stop_local_feedback(self):
        with self._stopping(), self.lock:
            if self._receiver_only() and self.share_running:
                self._handle_output_failure('本机反馈已停止')
            elif self.share_running and self.cfg.get('vehicle_role')=='driver':
                self._disarm_driver('本机反馈已停止')
            else:self._pause('本机反馈已停止')
        self.wake.set()
    def _cancel_challenge(self):
        task=self._challenge_task;self._challenge_task=None;self._challenge_profile=None
        if task is not None:self.transport.continuous_cancel(task,self.generation)
    def _cancel_feedback(self, *, request_cancel=True):
        task=self._feedback_task;self._feedback_task=None;self._feedback_signature=None
        if task is not None and request_cancel:self.transport.continuous_cancel(task,self.generation)
        if hasattr(self,'state') and 'feedback' in self.state:self.state['feedback'].update(active=False,event=None,strength=None,waveform=None)
        if hasattr(self,'state') and 'vehicle' in self.state:self.state['vehicle'].update(feedback_active=False,feedback_event=None,feedback_component=None,feedback_reason='当前无载具输出' if self.cfg['vehicle']['feedback_enabled'] else '载具反馈关闭')
    def _cancel_vehicle_feedback(self, *, shared=False):
        # The relay can already hold a task while its begin ACK is still pending.
        scoped_cancel = shared and self._cancel_shared_vehicle_output()
        if self._feedback_signature and self._feedback_signature[0].startswith('vehicle_'):
            self._cancel_feedback(request_cancel=not scoped_cancel)

    def _cancel_shared_vehicle_output(self, guard=None):
        cancel=getattr(self.transport,'cancel_shared_vehicle',None)
        if cancel is None:return False
        if guard is None:cancel()
        else:cancel(guard)
        return True

    def _shared_vehicle_current(self, status):
        scope = self._remote_session
        return (not self._share_stop_requested.is_set() and self.share_running
                and status.get('connected') and not status.get('invalidating')
                and scope is not None and status.get('connection_epoch', scope[1]) == scope[1])

    def _shared_feedback_allowed(self):
        until=self._remote_valid_until
        return (until is not None and time.monotonic()<=until
                and self._shared_vehicle_current(self.share.status()))

    def _playing_shared_vehicle(self):
        return (self.cfg['vehicle_role'] == 'gunner' and self._feedback_task is not None
                and self._feedback_signature[0].startswith('vehicle_') and self._shared_feedback_allowed())

    def _feedback_input_unavailable(self):
        if self._receiver_only() and not self._shared_feedback_allowed():
            self._clear_remote_vehicle('共享车况暂不可用')
            self._input_safe = False
        else:
            self._unsafe_input('input_unavailable')

    def _invalidate_personal_observation(self, now):
        self.feedback_engine.invalidate_b(now)
        self.feedback_policy.b = self.feedback_policy.recovery_since = None
        for event in ('incap', 'bleeding'):
            self.feedback_policy.discard(event)
        self.rules.interrupt(keep_black=True)
        self.state['observations'] = dict(classes=[], scores={}, timestamp=None, generation=self.generation,
                                          source=self.state['source'])
        self._sync_feedback(now)

    def _confirmed_death_output(self, now):
        timed = self.feedback_policy.timed.get('death')
        return (self.challenge_latched and self._challenge_from_black_screen
                or timed is not None and timed.get('black_screen') and now < timed['end'])

    def _feedback_choice_for_input(self, now):
        if self._output_target_eligible(now):
            return True, self._select_feedback(now)
        # A new, valid local frame can reach the lease thread before the capture
        # worker consumes its geometry change. Only remote evidence survives it.
        if self._playing_shared_vehicle() and self._output_target_eligible(now, require_local_geometry=False):
            return True, self._select_vehicle(now, None, None)
        return False, None

    def _stop_for_invalid_suppression(self):
        self.feedback_engine.invalidate_suppression()
        if self._feedback_signature and self._feedback_signature[0] == 'suppression':
            self._cancel_feedback()
            # A relay cancellation may block until the capture or the next event expires.
            self._sync_feedback(time.monotonic())

    def _vehicle_incap_blocked(self, now):
        b = self.feedback_policy.b
        return bool(self.feedback_policy.incap_block and b
                    and 0 <= now - b['timestamp'] <= self.feedback_policy.b_freshness)

    def _select_vehicle(self, now, person, death):
        if not self.cfg['vehicle']['feedback_enabled'] or not (self._vehicle_mode() or self.cfg['vehicle_local_enabled']):
            return None
        if person and person.get('releasing'):
            person = None
        if self.cfg['vehicle_role'] == 'gunner':
            if not self._shared_vehicle_current(self.share.status()) or (
                self._remote_valid_until is None or now > self._remote_valid_until
            ):
                if self._remote_session is not None:
                    self._invalidate_vehicle('共享车况已过期或断开')
                    self._remote_session = None
                self._remote_valid_until = None
                return None
        if death or self._vehicle_incap_blocked(now) or (person and person['event'] == 'incap'):
            self.vehicle_tracker.suppress_transients()
            return None
        pending = self.vehicle_tracker.window
        bleeding_strength = None
        if person and person['event'] == 'bleeding':
            bleeding_strength = person.get('arbitration_strength', person['profile']['strength'])
        if pending and bleeding_strength is not None:
            pending_strength = max((c['profile']['strength'] for c in pending.get('choices', ())), default=-1)
            if 0 <= pending_strength < bleeding_strength:
                self.vehicle_tracker.suppress_transients()
        vehicle = self.vehicle_tracker.select(now)
        stamp = self.state['vehicle'].get('timestamp')
        if vehicle is None or stamp is None or not 0 <= now - stamp <= 1:
            return None
        if bleeding_strength is not None and bleeding_strength > vehicle['profile']['strength']:
            if vehicle['origin'] == 'timed':
                self.vehicle_tracker.suppress_transients()
            return None
        return dict(vehicle, profile=dict(vehicle['profile'], strength=self.feedback_engine.clamp(vehicle['profile']['strength'])))

    def _select_feedback(self, now):
        timed = self.feedback_policy.timed
        legacy_ready = self._legacy_personal_input_ready(now)
        for event, item in list(timed.items()):
            if now >= item['end'] or (not legacy_ready and not item.get('black_screen')):
                self.feedback_policy.discard(event)
        death = timed.get('death')
        hold_incap = self._feedback_task is not None and bool(self._feedback_signature and self._feedback_signature[0] == 'incap')
        person = self.feedback_engine.select(now, hold_incap=hold_incap)
        # Explicit legacy API triggers are timed and don't count as game observations.
        if legacy_ready and not self._receiver_only():
            for event in ('incap', 'bleeding'):
                if timed.get(event) and (person is None or person.get('releasing') or person['event'] == 'suppression' or
                                         event == 'incap' and person['event'] == 'bleeding'):
                    person = dict(event=event, profile=timed[event]['profile'], origin='timed')
                    break
        vehicle = self._select_vehicle(now, person, death)
        if death:
            profile = self.feedback_engine.resolve_profile('death', death['profile'])
            if profile and profile['strength']:
                return dict(event='death', profile=profile, origin='timed')
            if not legacy_ready:
                return None
        return vehicle if vehicle and vehicle['profile']['strength'] else person

    def _sync_feedback(self, now, renew=False):
        """Keep one leased waveform while its sampled envelope changes."""
        state = self.state['feedback']
        if (not self._uses_policy() or not self.output_armed or self.challenge_latched
                or self._stop_requested.is_set()):
            return True
        eligible, choice = self._feedback_choice_for_input(now)
        if not eligible:
            if self._input_safe:
                self._feedback_input_unavailable()
            elif self.rules.incap_active and not self._eligible_feedback(now, death=True):
                # Capture can fail after B expiry already turned output off.
                self._interrupt_death_observation()
            return True
        self._input_safe = True
        if choice is None:
            self._cancel_feedback()
            state['reason'] = '没有有效反馈'
            return True
        profile, event = choice['profile'], choice['event']
        signature = (event, profile['waveform'], self.cfg['channel'])
        renewal_due = renew
        remote_vehicle = self.cfg.get('vehicle_role')=='gunner' and event.startswith('vehicle_')
        scoped_transport = getattr(self.transport,'cancel_shared_vehicle',None) is not None
        if self._feedback_task is not None and signature == self._feedback_signature:
            options = {'shared': True} if remote_vehicle and scoped_transport else {}
            if state.get('strength') != profile['strength']:
                ok = self.transport.continuous_update(self._feedback_task, self.generation, profile['strength'], **options)
                renewal_due = ok
            else:
                ok = not renewal_due or self.transport.continuous_renew(self._feedback_task, self.generation, **options)
        else:
            replacing_task = self._feedback_task is not None
            self._cancel_feedback()
            if replacing_task:
                # Cancelling can wait for the relay. Recheck input and event freshness before a new output.
                now = time.monotonic()
                eligible, choice = self._feedback_choice_for_input(now)
                if not eligible:
                    self._feedback_input_unavailable()
                    return True
                if choice is None:
                    state['reason'] = '没有有效反馈'
                    return True
                profile, event = choice['profile'], choice['event']
                signature = (event, profile['waveform'], self.cfg['channel'])
                remote_vehicle = self.cfg.get('vehicle_role')=='gunner' and event.startswith('vehicle_')
            task = uuid.uuid4().hex
            immediate = event in ('suppression', 'death') or choice.get('asr', False)
            if event == 'incap' or (event == 'bleeding' and self.feedback_engine.b_occlusion == 'black_transition'):
                immediate = immediate or self.feedback_engine.signals[event].confirmed is True
            request_profile = dict(profile, _event=event, _immediate=immediate)
            if remote_vehicle and scoped_transport:
                request_profile['_shared_vehicle_guard'] = self._shared_feedback_allowed
            ok = self.transport.continuous_begin(task, self.generation, request_profile, self.cfg['channel'])
            if ok:
                self._feedback_task, self._feedback_signature = task, signature
                renewal_due = True
        if remote_vehicle and not self._shared_feedback_allowed():
            self._clear_remote_vehicle('共享车况失效或已停止')
            return True
        if not ok:
            error = '持续反馈未获中继确认：' + getattr(self.transport, 'error', '')
            self._handle_output_failure('持续反馈提交失败，请检查日志后重新开始')
            self._set_state(error=error)
            return False
        if renewal_due:
            self._feedback_renewed = now
        before = (state.get('event'), state.get('active'))
        state.update(active=True, event=event, reason='持续任务已获中继接受', strength=profile['strength'], waveform=profile['waveform'])
        vehicle = event.startswith('vehicle_')
        self.state['vehicle'].update(feedback_active=vehicle, feedback_event=event if vehicle else None,
                                     feedback_component=choice.get('component') if vehicle else None,
                                     feedback_reason='持续任务已获中继接受，非设备执行确认' if vehicle else '被人物反馈覆盖')
        if before != (event, True):
            event_log('反馈协调','当前反馈已更新',事件=EVENT_LABELS.get(event,event),请求强度=profile['strength'],波形=profile['waveform'])
        return True

    def _eligible_challenge(self):
        confirmed = self._death_seen or self._confirmed_death_output(time.monotonic())
        return not self._receiver_only() and self._eligible_feedback(time.monotonic(), death=confirmed)

    def _eligible_feedback(self, now, *, death=False):
        return self._output_target_eligible(now) and (death or self._legacy_personal_input_ready(now))

    def _legacy_personal_input_ready(self, now):
        if not local_personal_recognition(self.cfg):
            return True
        signal = self.feedback_engine.signals['incap']
        return signal.fresh(now, self.feedback_engine.b_freshness)

    def _same_capture_geometry(self, frame):
        epoch = getattr(frame, 'geometry_epoch', None)
        if epoch is None:
            return True
        capture = self.capture
        if capture is None:
            return False
        latest, error = capture.read()
        return (not error and latest is not None and latest.geometry_epoch == epoch
                and self._capture_geometry == (frame.generation, epoch))

    def _output_target_eligible(self, now, *, require_local_geometry=True):
        if (self._stop_requested.is_set() or not self.desired or not self.output_armed or not self.state['running']
                or not self._device_ready() or self.transport.epoch != self._armed_transport_epoch):
            return False
        if self._receiver_only():
            return bool(self._shared_vehicle_current(self.share.status()) and self._remote_valid_until is not None
                        and now <= self._remote_valid_until)
        capture = self.capture
        if capture is None:
            return False
        frame, error = capture.read()
        reason, _ = capture.valid_target()
        observed_at = time.monotonic()
        if (error or reason or frame is None or frame.generation != self.generation
                or frame.source != capture.source or (require_local_geometry and not self._same_capture_geometry(frame))
                or not 0 <= observed_at - frame.timestamp <= 1):
            return False
        return True

    def _lease_loop(self):
        while not self.quit.wait(.05):
            try:
                with self.lock:
                    if self.output_armed and (not self._device_ready() or self.transport.epoch != self._armed_transport_epoch):
                        self._handle_output_failure('APP连接已断开或重建，请重新点击开始')
                    now = time.monotonic()
                    if not self.challenge_latched:
                        if self.desired and not self._receiver_only():
                            self.feedback_engine.advance(now)
                        renew = now - self._feedback_renewed >= SUPPRESSION_SAMPLE_SECONDS
                        self._sync_feedback(now, renew=renew)
                        continue
                    if not self._eligible_challenge():
                        if self._input_safe or self._challenge_task is not None:
                            self._unsafe_input('input_unavailable')
                        continue
                    self._input_safe = True
                    self.feedback_engine.advance(now)
                    self._sync_death_challenge(now)
            except Exception:
                logging.exception('Feedback lease failed')
                with self.lock:
                    self._handle_output_failure('持续反馈异常，请重新点击开始')
                    self._set_state(error='请查看运行日志并重新点击开始')

    def _sync_death_challenge(self, now):
        base = self.cfg['events']['death']
        profile = self.feedback_engine.resolve_profile('death', base) if base['enabled'] else None
        if self._challenge_profile and profile and self._challenge_profile['waveform'] != profile['waveform']:
            self._cancel_challenge()
            if not self._eligible_challenge():
                self._unsafe_input('input_unavailable')
                return
            # Cancellation can outlast a temporary rule, a capture or a connection.
            now = time.monotonic()
            self.feedback_engine.advance(now)
            profile = self.feedback_engine.resolve_profile('death', base)
        if not profile or not profile['strength']:
            self._cancel_challenge()
            return
        task = self._challenge_task
        if task is None:
            task = uuid.uuid4().hex
            ok = self.transport.continuous_begin(task, self.generation, dict(profile, _event='death'), self.cfg['channel'])
            if ok:
                self._challenge_task = task
                self.state['last_event'] = 'death'
        elif self._challenge_profile['strength'] != profile['strength']:
            ok = self.transport.continuous_update(task, self.generation, profile['strength'])
        elif now - self._feedback_renewed >= SUPPRESSION_SAMPLE_SECONDS:
            ok = self.transport.continuous_renew(task, self.generation)
        else:
            return
        if ok:
            self._challenge_profile = profile
            self._feedback_renewed = now
        else:
            self._handle_output_failure('挑战反馈提交失败，请重新点击开始')

    def _submit_event(self, event, now):
        if not self._eligible_feedback(now, death=event=='death' and self._death_seen) or self.challenge_latched:
            return False
        base = self.cfg['events'][event]
        profile = self.feedback_engine.resolve_profile(event, base) if base['enabled'] else None
        if not profile or not profile['strength']:
            return False
        if event == 'death' and self.cfg['death_mode'] == 'challenge':
            self.challenge_latched = True
            self._challenge_from_black_screen = self._death_seen
            self._cancel_feedback()
            self.rules.committed(event, now)
            event_log('挑战','死亡已确认，本次运行的挑战已触发；只有彻底退出重启才能清除')
            return True
        if not self.feedback_policy.offer_timed(event, base if event == 'death' else profile, now):
            return False
        if event == 'death' and self._death_seen:
            self.feedback_policy.timed[event]['black_screen'] = True
        if not self._sync_feedback(now):
            self.feedback_policy.discard(event)
            return False
        if event == 'death' and (not self._feedback_signature or self._feedback_signature[0] != 'death'):
            self.feedback_policy.discard(event)
            return False
        self.rules.committed(event, time.monotonic())
        event_log('反馈协调','识别事件已交由统一反馈任务处理',事件=EVENT_LABELS.get(event,event))
        return True

    def start_share(self):
        with self.lock:
            if not self._vehicle_mode():raise ValueError('请先应用载具运行模式')
            if self.cfg.get('vehicle_role') not in ('driver','gunner'):
                raise ValueError('请先选择驾驶员或炮手角色')
            if not self.cfg.get('vehicle_share',{}).get('enabled'):
                raise ValueError('请先启用并保存共享设置')
            if not self.share_running:
                self.share.start();self.share_running=True
            if self.cfg.get('vehicle_role')=='driver' or self._receiver_only():self.desired=True
        self.wake.set()
    def stop_share(self):
        self._share_stop_requested.set()
        if self.cfg.get('vehicle_role')=='gunner':self._cancel_shared_vehicle_output()
        try:
            with self.lock:
                self.share_running=False
                self._clear_remote_vehicle('共享已停止')
                if self._receiver_only():
                    self.output_armed=False;self.desired=False;self.transport.stop()
                    self._set_state(status='纯接收共享已停止',running=False)
                if self.cfg.get('vehicle_role')=='driver' and not self.output_armed:self.desired=False
                self.share.stop()
        finally:
            self._share_stop_requested.clear()
        self.wake.set()
    def request_share_stop(self):
        """Gate only the receiver's vehicle lane while the UI command is queued."""
        self._share_stop_requested.set()
        if self.cfg.get('vehicle_role')!='gunner':return False
        try:
            threading.Thread(target=self._cancel_shared_vehicle_output,
                             args=(self._share_stop_requested.is_set,),
                             name='SQUAD-share-output-stop',daemon=True).start()
        except RuntimeError:
            logging.exception('Could not send early shared vehicle cancellation')
        return self._receiver_only()
    def request_output_stop(self):
        """Inhibit output while a desktop stop command is still queued."""
        with self._arming_lock:
            if self._queued_stop:
                return
            self._queued_stop = True
            self._stop_requested.set()
            self._pending_stops += 1

        def send():
            try:
                self._send_emergency_stop()
            except Exception:
                logging.exception('Early output stop failed')
            finally:
                with self._arming_lock:
                    self._pending_stops -= 1

        try:
            threading.Thread(target=send, name='SQUAD-output-stop', daemon=True).start()
        except RuntimeError:
            with self._arming_lock:
                self._pending_stops -= 1
            logging.exception('Could not start early output stop')

    def _send_emergency_stop(self):
        emergency_stop = getattr(self.transport, 'emergency_stop', None)
        if emergency_stop:
            emergency_stop()

    @contextmanager
    def _stopping(self):
        # Keep the gate shut while waiting for the engine lock and stop confirmation.
        with self._arming_lock:
            self._pending_stops += 1
            self._queued_stop = False
            self._stop_requested.set()
        try:
            self._send_emergency_stop()
            yield
        finally:
            with self._arming_lock:
                self._pending_stops -= 1

    def pause(self):
        with self._stopping(), self.lock:
            self._pause('已暂停')
        self.wake.set()

    def stop(self):
        with self._stopping(), self.lock:
            self._pause('已停止')
            self.generation += 1
            self.preview = None
        self.wake.set()

    def trigger(self,event):
        with self.lock:
            if self._receiver_only():return False
            # Compatibility HTTP callers are subject to the same freshness and foreground gate.
            if event not in COOLDOWN or not self.desired or not self.output_armed or not self.state['running'] or not self.capture:
                event_log('外部触发','当前状态不允许反馈，已拒绝请求',level=logging.WARNING);return False
            frame,error=self.capture.read(); reason,_=self.capture.valid_target();now=time.monotonic()
            if (error or reason or frame is None or now-frame.timestamp>1 or frame.generation!=self.generation
                    or not self._same_capture_geometry(frame)):
                event_log('外部触发','画面不可用，已拒绝请求',level=logging.WARNING,原因=reason or error or '画面缺失、过期或来源已变化');return False
            if now-self.rules.last_sent.get(event,float('-inf'))<COOLDOWN[event]:
                event_log('外部触发','事件仍在冷却，已拒绝请求',事件=EVENT_LABELS[event]);return False
            event_log('外部触发','已接受反馈请求',事件=EVENT_LABELS[event])
            if self.challenge_latched:return False
            return self._submit_event(event,now)
    def _clear_remote_vehicle(self, reason):
        self._remote_session = self._remote_valid_until = None
        self._invalidate_vehicle(reason)
        self._cancel_vehicle_feedback(shared=self.cfg.get('vehicle_role')=='gunner')

    def _poll_remote_vehicle(self,now,gen):
        """Consume receiver-clock evidence before any local capture/model work."""
        connected=self.share_running and self.share.status().get('connected')
        if not connected or self._remote_valid_until is None or now>self._remote_valid_until:
            if self._remote_session is not None:
                self._clear_remote_vehicle('共享车况已过期' if connected else '共享连接已断开')
                self.feedback_policy.reset()
            self._remote_valid_until=None
        if not connected:return
        packet=self.share.poll(now)
        if not isinstance(packet,dict):return
        if packet.get('valid') is False:
            self._clear_remote_vehicle('已连接，等待驾驶员有效 HUD')
            self.feedback_policy.reset()
            return
        stamp,until=packet.get('timestamp'),packet.get('valid_until')
        source,generation=packet.get('source'),packet.get('generation')
        session,epoch=packet.get('session_id'),packet.get('connection_epoch')
        seq=packet.get('seq')
        times=all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in (stamp,until))
        valid=(times and 0<=now-stamp<=1 and stamp<=until<=stamp+1.000001 and now<=until
               and isinstance(source,str) and bool(source) and type(generation) is int and generation>=0
               and isinstance(session,str) and bool(session) and type(epoch) is int and epoch>=0
               and isinstance(packet.get('result'),dict)
               and (seq is None or (type(seq) is int and seq>=0)))
        if not valid:
            self._cancel_feedback();self._invalidate_vehicle('共享数据无效或已过期')
            self.feedback_policy.reset();self._remote_session=None;self._remote_valid_until=None
            return
        scope=(session,epoch,source,generation)
        old=self._remote_scope
        if old is not None:
            # Epochs are local to this service. Within one connection the driver
            # cannot roll generation back or change source without a generation.
            if epoch<old[1] or (epoch==old[1] and session!=old[0]):return
            if epoch==old[1] and generation<old[3]:return
            if epoch==old[1] and generation==old[3] and source!=old[2]:
                self._cancel_feedback();self._invalidate_vehicle('共享来源变化但代次无效')
                self.feedback_policy.reset();self._remote_session=None;self._remote_valid_until=None
                return
            if scope==old and ((self._remote_watermark is not None and stamp<=self._remote_watermark)
                              or (seq is not None and self._remote_seq is not None and seq<=self._remote_seq)):return
        if scope!=old or self._remote_session is None:
            self._cancel_feedback();self.feedback_policy.reset()
            self._invalidate_vehicle('共享会话变化，等待新基线')
            self._remote_watermark=None;self._remote_seq=None
        self._remote_scope=scope;self._remote_session=scope
        self._remote_watermark=stamp;self._remote_seq=seq;self._remote_valid_until=until
        self.state['source']=source
        class RemoteFrame:pass
        remote=RemoteFrame();remote.timestamp=stamp;remote.source=source;remote.generation=gen
        self._publish_vehicle(packet.get('result'),remote)
    def _run(self):
        backend=None; failed_backend=None; cap_generation=-1; last_frame=None;next_run=0;was_active=False;epoch=self.transport.epoch
        observer_failed=None;last_suppression_frame=None;next_suppression=0
        last_vehicle_frame=None;next_vehicle=0;vehicle_failed_gen=None
        try:
            while not self.quit.is_set():
                with self.lock: cfg=copy.deepcopy(self.cfg);gen=self.generation;desired=self.desired
                role=cfg.get('vehicle_role','local'); vehicle_mode=cfg.get('operation_mode')=='vehicle'
                if vehicle_mode and role=='gunner' and cfg.get('gunner_receive_only',False):
                    with self.lock:
                        if gen!=self.generation:continue
                        if self.capture is not None:self.capture.close();self.capture=None
                        self.detector=None;detector=None;backend=None;self.suppression_observer=None;observer=None;self._suppression_observer_key=None
                        if self.vehicle_reader is not None:self.vehicle_reader.clear();self.vehicle_reader=None
                        self.preview=None
                        self.state['suppression']=self._empty_suppression('纯接收不运行本机压制识别','disabled')
                        self._set_state(model_ready=True,capture_ready=False,size=None,device='纯接收 · 无本机识别',latency_ms=None)
                        now=time.monotonic()
                        epoch=self.transport.epoch
                        if self.output_armed and (epoch!=self._armed_transport_epoch or not self.transport.ready):
                            self._handle_output_failure('APP连接已断开或重建，请重新点击开始')
                        if self.desired:
                            self._poll_remote_vehicle(now,gen)
                            self._set_state(running=True,status='纯接收 · 无本机识别'+(' · 反馈已手动启用' if self.output_armed else ' · 仅观察，反馈未启用'))
                            self._sync_feedback(now)
                        else:self.state['running']=False
                    self.wake.wait(.02);self.wake.clear();continue
                from .inference import Detector
                from .capture import Capture
                use_b=local_personal_recognition(cfg)
                use_hud=(vehicle_mode and role=='driver') or (role=='local' and cfg.get('vehicle_local_enabled',False))
                key=(cfg['backend'],cfg['adapter_index'])
                if not use_b:
                    if backend is not None:self.detector=None;backend=None
                    detector=None
                    with self.lock:self._set_state(model_ready=self.vehicle_reader is not None,device=getattr(self.vehicle_reader,'device','载具观察'),error='' if self.vehicle_reader is not None else self.state['error'])
                if use_b and backend!=key:
                    if failed_backend==(key,gen):
                        with self.lock:self._set_state(model_ready=False,running=False)
                        self.wake.wait(.2);self.wake.clear();continue
                    with self.lock:self._set_state(status='正在加载并预热B模型',model_ready=False,running=False)
                    self.detector=None;backend=None
                    try:
                        with self._model_load_lock:
                            detector=Detector(resources()/'model/B_v2_fp32.onnx',*key)
                    except Exception as e:
                        logging.exception('Model initialization failed')
                        failed_backend=(key,gen)
                        with self.lock:self._set_state(status='模型加载失败，请检查驱动或更换显卡',model_ready=False,error=str(e),running=False)
                        continue
                    with self.lock:
                        self.detector=detector;backend=key;failed_backend=None
                        self._set_state(model_ready=True,device=detector.device,status='模型就绪，等待开始',error='')
                        event_log('模型','B模型已加载并预热',设备=detector.device)
                # On startup or retry, load the configured model after B is ready.
                suppression_key=self._suppression_key(cfg)
                with self.lock:
                    if gen!=self.generation:continue
                    # Vehicle mode never exposes a stale infantry observer to the
                    # sampling branch, even if a prior configuration left one.
                    observer=self.suppression_observer if suppression_allowed(cfg) else None
                    load_observer=(suppression_key is not None and observer is None
                                   and observer_failed!=(suppression_key,gen))
                    if load_observer:self._invalidate_suppression('正在加载压制观察模型','loading')
                if load_observer:
                    try:
                        with self._model_load_lock:
                            observer=open_observer(cfg['suppression_model'],cfg['adapter_index'])
                    except Exception as exc:
                        logging.exception('Suppression observer load failed')
                        observer_failed=(suppression_key,gen)
                        with self.lock:
                            if gen==self.generation:self._invalidate_suppression('压制观察加载失败：'+str(exc),'error')
                    else:
                        with self.lock:
                            if gen!=self.generation:continue
                            self.suppression_observer=observer;self._suppression_observer_key=suppression_key;observer_failed=None
                            self._invalidate_suppression('压制模型已就绪，等待有效画面')
                if not use_hud and self.vehicle_reader is not None:
                    self.vehicle_reader.clear();self.vehicle_reader=None
                if use_hud and self.vehicle_reader is None and vehicle_failed_gen!=gen:
                    try:
                        from .vehicle_reader import VehicleReader
                        with self._model_load_lock:
                            reader=VehicleReader(adapter_index=cfg['adapter_index'])
                        with self.lock:
                            if gen==self.generation:self.vehicle_reader=reader
                        reader=None
                        if not use_b:
                            with self.lock:self._set_state(model_ready=True,device='载具观察',status='载具读取器就绪',error='')
                    except Exception as exc:
                        logging.exception('Vehicle reader initialization failed')
                        vehicle_failed_gen=gen
                        with self.lock:
                            self._invalidate_vehicle('载具读取器加载失败：'+str(exc))
                            if not use_b:self._set_state(model_ready=False,error='载具读取器加载失败：'+str(exc))
                if self.capture is not None and (gen!=cap_generation or not desired):
                    self.capture.close();self.capture=None;last_frame=None;last_suppression_frame=None;last_vehicle_frame=None;was_active=False
                    if not use_b:
                        with self.lock:
                            self.preview = None
                if self.transport.epoch!=epoch:
                    epoch=self.transport.epoch
                    with self.lock:
                        changed_while_armed = self.output_armed and self._armed_transport_epoch != epoch
                        local_observation = (self._native_feedback() and not self.output_armed
                                             and not (role=='driver' and self.share_running))
                        if gen == self.generation and self.desired and (changed_while_armed or local_observation):
                            self._handle_output_failure('连接已断开或重建，请重新点击开始')
                    continue
                can_observe = not self._native_feedback() or (
                    vehicle_mode and not self.output_armed and (
                        not cfg['vehicle']['feedback_enabled'] or role=='driver' and self.share_running
                    )
                )
                if not desired or (not self.transport.ready and not can_observe):
                    if was_active:
                        with self.lock:self.rules.reset();self.transport.stop();self.state['running']=False;self._invalidate_suppression('识别已暂停或连接不可用')
                    was_active=False;self.wake.wait(.1);self.wake.clear();continue
                if self.capture is None:
                    try:
                        capture=Capture(cfg,gen);capture.start();self.capture=capture;cap_generation=gen
                        with self.lock:
                            self.state.update(source=capture.source,error='')
                            event_log('采集','已建立画面采集',来源=capture.source)
                    except Exception as e:
                        with self.lock:self._set_state(status='等待采集目标',error=str(e),capture_ready=False,running=False)
                        self.wake.wait(1);self.wake.clear();continue
                reason,fatal=self.capture.valid_target();frame,error=self.capture.read(); now=time.monotonic()
                if fatal:
                    with self.lock:self._pause(reason)
                    continue
                if reason or error or frame is None or not 0<=now-frame.timestamp<=1:
                    was_active=False
                    with self.lock:
                        self._unsafe_input('capture_unavailable')
                        self.preview = None
                        self._set_state(status=reason or error or '等待有效画面',running=False,capture_ready=False)
                        self._invalidate_vehicle(reason or error or '等待有效画面')
                        if role=='driver' and self.share_running:self.share.publish({},now,'',gen)
                        if self.state['suppression']['state']!='error':self._invalidate_suppression(reason or error or '等待有效画面')
                    self.wake.wait(.05);self.wake.clear();continue
                frame_epoch = getattr(frame, 'geometry_epoch', None)
                if frame_epoch is not None and self._capture_geometry != (gen, frame_epoch):
                    with self.lock:
                        if gen != self.generation:
                            continue
                        if self._capture_geometry is not None and self._capture_geometry[0] == gen:
                            if self._playing_shared_vehicle():
                                self._interrupt_local_evidence('capture_unavailable')
                            else:
                                self._unsafe_input('capture_unavailable')
                            self._invalidate_suppression('游戏画面位置或尺寸发生变化')
                            if role != 'gunner':
                                self._invalidate_vehicle('游戏画面位置或尺寸发生变化')
                            self.preview = None
                            next_run = next_suppression = next_vehicle = 0
                        self._capture_geometry = (gen, frame_epoch)
                if vehicle_mode and role=='gunner' and self.share_running:
                    with self.lock:
                        if gen!=self.generation:continue
                        if not self.share.status().get('connected') and self._remote_session is not None:
                            self._clear_remote_vehicle('共享连接已断开')
                        packet=self.share.poll(now)
                        if packet is not None and packet.get('valid') is False:
                            self._clear_remote_vehicle('已连接，等待驾驶员有效 HUD')
                        elif packet is not None:
                            remote_key=(packet.get('session_id'),packet.get('connection_epoch'),packet['source'],packet['generation'])
                            if remote_key!=self._remote_session:
                                self._clear_remote_vehicle('共享会话变化，等待新基线');self._remote_session=remote_key
                            class RemoteFrame: pass
                            remote=RemoteFrame();remote.timestamp=packet['timestamp'];remote.source=self.state['source'];remote.generation=gen
                            if now<=packet['valid_until']:
                                self._remote_valid_until=packet['valid_until'];self._publish_vehicle(packet['result'],remote)
                b_due=use_b and now>=next_run and frame is not last_frame
                s_due=(suppression_allowed(cfg) and observer is not None
                       and now>=next_suppression and frame is not last_suppression_frame)
                v_due=use_hud and self.vehicle_reader is not None and now>=next_vehicle and frame is not last_vehicle_frame
                if not b_due and not s_due and not v_due:
                    if vehicle_mode and role=='gunner' and self._uses_policy():
                        with self.lock:self._sync_feedback(time.monotonic())
                    self.wake.wait(.01);self.wake.clear();continue
                if b_due:
                    last_frame=frame;next_run=now+cfg['frame_interval']
                    try:
                        detections,latency=self.detector.run(frame.pixels,cfg['confidence'])
                        occlusion = self.hud_observation.observe(frame, self.capture)
                    except Exception as exc:
                        logging.exception('B inference failed')
                        with self.lock:
                            if gen == self.generation and self.desired:
                                now = time.monotonic()
                                self._invalidate_personal_observation(now)
                                self._set_state(error=str(exc))
                                next_run = now + cfg['frame_interval']
                        continue
                    with self.lock:
                        # Timestamp observations in the same lock used by the lease clock.
                        now = time.monotonic()
                        reason,fatal=self.capture.valid_target()
                        if self.quit.is_set() or gen != self.generation or not self.desired:
                            continue
                        if reason:
                            self.state['running'] = False
                            self._unsafe_input('capture_unavailable')
                            self.preview = None
                            was_active = False
                            continue
                        if (frame.generation != gen or not 0 <= now-frame.timestamp <= 1
                                or not self._same_capture_geometry(frame)):
                            # This inference result expired; another branch may still have current capture.
                            next_run = now + cfg['frame_interval']
                            continue
                        status=('挑战已触发 · 持续任务已提交' if self._challenge_task else '挑战已触发 · 等待持续任务') if self.challenge_latched else '载具观察中 · 未启用设备输出' if not self.output_armed else '后台识别中' if cfg['capture_mode']=='window' and getattr(self.capture,'is_background',lambda:False)() else '运行中'
                        self._set_state(status=status,running=True,capture_ready=True,error='',size=[frame.pixels.shape[1],frame.pixels.shape[0]],latency_ms=round(latency,2))
                        self.state['observations']=dict(classes=sorted({d['name'] for d in detections}),
                            scores={name:max(d['score'] for d in detections if d['name']==name) for name in {d['name'] for d in detections}},
                            timestamp=frame.timestamp,generation=frame.generation,source=frame.source)
                        was_active=True
                        dark_fraction = float(np.mean(cv2.cvtColor(frame.pixels,cv2.COLOR_BGR2GRAY)<25))
                        black = dark_fraction
                        classes={d['name'] for d in detections}
                        # A visible driver HUD on a dark scene is neither a new
                        # death nor proof of revival; .5 satisfies neither rule.
                        vehicle=self.state.get('vehicle',{})
                        if use_hud and vehicle.get('hud_valid') and vehicle.get('timestamp') is not None and abs(frame.timestamp-vehicle['timestamp'])<=.4 and black>=.9:
                            black=.5
                        b_occlusion = occlusion or ('black_transition' if black >= .5 else None)
                        self._record_detections(detections, cfg['confidence'], dark_fraction=dark_fraction, occlusion=b_occlusion)
                        # The legacy death detector keeps the same inputs and timing rules.
                        previous_b = self.feedback_policy.b
                        if previous_b and frame.timestamp - previous_b['timestamp'] > self.feedback_engine.b_freshness:
                            self.rules.interrupt(keep_black=True)
                        self.feedback_policy.observe_b(classes, black, frame.timestamp, frame.source, gen)
                        # An in-flight inference may complete after a capture interruption.
                        event = None
                        if self._death_frame_floor is None or frame.timestamp > self._death_frame_floor:
                            event = self.rules.observe(classes, black, now, frame_timestamp=frame.timestamp,
                                                       max_frame_gap=self.feedback_engine.b_freshness)
                        if not self.rules.incap_active:
                            self._death_seen = self._death_handled = False
                        death_started = event == 'death' and not self._death_seen
                        if death_started:
                            self._death_seen = True
                            event_log('识别','死亡规则条件已满足',黑屏比例=round(black,3))
                        self.feedback_engine.observe_b(
                            classes, now, frame.timestamp,
                            occlusion=b_occlusion,
                            death=self._death_seen, death_started=death_started,
                        )
                        if event == 'death' and not self._death_handled and self._eligible_challenge():
                            self._death_handled = self._submit_event(event, now)
                            if self._death_handled:
                                self.state['last_event'] = event
                        if self._uses_policy() and not self._sync_feedback(now):
                            continue
                        if cfg['preview']:
                            # The preview is bounded and is never fed back into inference.
                            image=frame.pixels.copy()
                            for d in detections:
                                x,y,x2,y2=map(round,d['xyxy']);cv2.rectangle(image,(x,y),(x2,y2),(0,210,90),2)
                                cv2.putText(image,f"{d['name']} {d['score']:.3f}",(x,max(y-8,20)),cv2.FONT_HERSHEY_SIMPLEX,.65,(0,210,90),2)
                            scale=min(800/image.shape[1],450/image.shape[0],1.)
                            self.preview=cv2.resize(image,None,fx=scale,fy=scale)
                        else:self.preview=None
                if v_due:
                    capture=self.capture
                    frame,error=capture.read();reason,_=capture.valid_target();now=time.monotonic()
                    if frame is None or error or reason or frame.generation!=gen or not 0<=now-frame.timestamp<=1:
                        if not use_b:
                            with self.lock:
                                self.preview = None
                        continue
                    last_vehicle_frame=frame;next_vehicle=now+cfg['vehicle']['frame_interval']
                    try:result=self.vehicle_reader.run(frame.pixels)
                    except Exception as exc:
                        logging.exception('Vehicle reader failed; B remains active')
                        self.vehicle_reader=None;vehicle_failed_gen=gen
                        if not use_b:
                            with self.lock:self._set_state(model_ready=False,error='载具读取器运行失败')
                        result=dict(hud_valid=False,components={},reason='载具读取分支运行失败：'+type(exc).__name__)
                    with self.lock:
                        reason,_=capture.valid_target();latest,latest_error=capture.read();now=time.monotonic()
                        if self.quit.is_set() or gen!=self.generation or not self.desired or reason or latest_error or latest is None or capture is not self.capture or frame.generation!=gen or latest.generation!=gen or frame.source!=capture.source or latest.source!=frame.source or latest.pixels.shape!=frame.pixels.shape or not self._same_capture_geometry(frame) or not 0<=now-frame.timestamp<=1 or (self.output_armed and not self.transport.ready):
                            if not use_b:
                                self.preview = None
                            self._invalidate_vehicle('载具结果失效或来源已变化')
                            self._cancel_vehicle_feedback()
                            continue
                        self._set_state(running=True,capture_ready=True,size=[frame.pixels.shape[1],frame.pixels.shape[0]])
                        self._publish_vehicle(result,frame)
                        if role=='driver' and self.share_running:self.share.publish(result,frame.timestamp,frame.source,frame.generation)
                        if not use_b:
                            if self.cfg['preview'] and self.vehicle_reader is not None:
                                image = frame.pixels
                                scale = min(800 / image.shape[1], 450 / image.shape[0], 1.)
                                self.preview = cv2.resize(image, None, fx=scale, fy=scale)
                            else:
                                self.preview = None
                        was_active=True
                if v_due and self._uses_policy():
                    with self.lock:self._sync_feedback(time.monotonic())
                # B has already published its result; suppression never holds B output.
                if observer is not None and time.monotonic()>=next_suppression:
                    capture=self.capture
                    if capture is None:continue
                    newest,error=capture.read();reason,_=capture.valid_target();now=time.monotonic()
                    if newest is None or newest is last_suppression_frame:continue
                    if error or reason or newest.generation!=gen or not 0<=now-newest.timestamp<=1:
                        with self.lock:self._invalidate_suppression(reason or error or '压制画面无效')
                        continue
                    last_suppression_frame=newest;next_suppression=now+SUPPRESSION_SAMPLE_SECONDS
                    if newest.pixels.shape not in SUPPRESSION_CAPTURE_SHAPES:
                        with self.lock:
                            if gen == self.generation:
                                self._invalidate_suppression('压制观察需要1920×1080或2560×1440的完整游戏画面')
                        continue
                    try:
                        occlusion = self.hud_observation.observe(newest, capture)
                        result = observer.run(newest.pixels)
                    except Exception as exc:
                        logging.exception('Suppression observer failed; B remains active')
                        result=dict(state='error',model_ready=False,reason='压制观察运行失败：'+str(exc))
                    with self.lock:
                        if gen!=self.generation or observer is not self.suppression_observer:
                            continue
                        reason,_=capture.valid_target();now=time.monotonic()
                        if self.quit.is_set() or not self.desired or (self.output_armed and not self.transport.ready) or reason or capture is not self.capture or newest.generation!=gen or not self._same_capture_geometry(newest) or not 0<=now-newest.timestamp<=1:
                            self._invalidate_suppression('压制结果已过期或来源已变化')
                            continue
                        if not isinstance(result, dict):
                            self._invalidate_suppression('压制推理结果无效', 'invalid')
                            continue
                        if result.get('state')=='error' or not result.get('model_ready',True):
                            observer_failed=(suppression_key,gen)
                            self.suppression_observer=None;self._suppression_observer_key=None
                            self._invalidate_suppression(result.get('reason') or '压制观察运行失败','error')
                        else:
                            if not occlusion and self.feedback_engine.b_occlusion == 'black_transition':
                                occlusion = 'black_transition'
                            self._publish_suppression(result, newest, occlusion)
        except Exception as e:
            logging.exception('Inference worker stopped')
            with self.lock:
                self._set_state(status='识别已停止，请重启软件',error=str(e),running=False,model_ready=False)
                self.desired=False;self.output_armed=False;self._clear_output()
        finally:
            if self.capture:
                try:self.capture.close()
                except Exception:logging.exception('Capture cleanup failed')
                self.capture=None
            with self.lock:
                self.rules.reset();self.output_armed=False;self._clear_output();self.state['running']=False
                self.feedback_policy.reset();self._reset_feedback()
                self._invalidate_vehicle('识别线程已退出')
                self.suppression_observer=None;self._suppression_observer_key=None
                self._invalidate_suppression('识别线程已退出')
    def close(self):
        self.quit.set();self.wake.set()
        self.stop();self.share.close();self.share_running=False;self.thread.join(10)
        self.lease_thread.join(3)
        if self.thread.is_alive():
            with self.lock:self._set_state(status='退出尚未完成，已禁止重新启动',model_ready=False,running=False)
            raise RuntimeError('识别线程仍在退出，已禁止重新启动')
        with self.lock:
            self._set_state(status='已退出',model_ready=False,running=False);self.detector=None;self.suppression_observer=None
            self._invalidate_suppression('程序已退出')
