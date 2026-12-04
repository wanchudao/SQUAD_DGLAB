"""Frame-scoped driver HUD state. No capture, transport, or device operations."""
from copy import deepcopy
import math
from .vehicle_config import COMPONENTS, validate_vehicle


def _time(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)

class VehicleState:
    def __init__(self,cfg):
        self.cfg=validate_vehicle(cfg); self.session_id=0
        self.reset('initial')

    def reset(self,reason='reset',source=None,generation=None):
        self.session_id+=1; self.reason=reason; self.source=source; self.generation=generation
        self.watermark=None; self.last_valid=None; self.parts={k:self._empty() for k in COMPONENTS}
        self.window=None; self.transient=None
        self.changes=[]

    @staticmethod
    def _empty():
        return dict(samples=[],baseline=None,drop=None,rise=None,raw={},low=False,below_since=None,
                    above_since=None,last_worsen=None,ratio=None,eligible=False,initial_low=False)

    def _choice(self,event,k,strength,duration,waveform,origin):
        return dict(event=event,component=k,profile=dict(strength=strength,duration=duration,waveform=waveform),origin=origin,session_id=self.session_id)

    def _queue(self,candidate,now):
        if not self.cfg['feedback_enabled']: return
        if self.window is None:
            self.window=dict(end=now+.4, choices=[])
        self.window['choices'].append(candidate)

    def _remove(self, k, events=None):
        def matches(c): return c['component']==k and (events is None or c['event'] in events)
        if self.window:
            self.window['choices']=[c for c in self.window['choices'] if not matches(c)]
            if events is None or 'vehicle_damage' in events:
                self.window.get('damage',{}).pop(k,None)
        if self.transient and matches(self.transient['choice']): self.transient=None

    def _queue_damage(self,k,base,value,now):
        if not self.cfg['feedback_enabled']: return
        if self.window is None: self.window=dict(end=now+.4,choices=[])
        accum=self.window.setdefault('damage',{})
        anchor=accum.setdefault(k,base)
        delta=max(0,anchor-value); cfg=self.cfg['components'][k]
        strength=round(cfg['damage_max_strength']*min(delta*100/cfg['damage_full_scale_pp'],1))
        self.window['choices']=[c for c in self.window['choices'] if not (c['component']==k and c['event']=='vehicle_damage')]
        self.window['choices'].append(self._choice('vehicle_damage',k,strength,cfg['damage_duration'],cfg['damage_waveform'],'timed'))

    def _emit(self, candidate, start):
        if not self.cfg['feedback_enabled']: return
        old=self.transient
        if old and start < old['end']:
            previous=old['choice']
            oldrank=(-previous['profile']['strength'], COMPONENTS.index(previous['component']))
            newrank=(-candidate['profile']['strength'], COMPONENTS.index(candidate['component']))
            if oldrank <= newrank: return
        self.transient=dict(choice=candidate,end=start+candidate['profile']['duration'])

    def _flush(self,now):
        if self.window is not None and now+1e-9 >= self.window['end']:
            end=self.window['end']; choices=self.window['choices']; self.window=None
            if choices:
                # Strict priority for equal strengths, then stable component order.
                choices.sort(key=lambda x:(-x['profile']['strength'], COMPONENTS.index(x['component'])))
                self._emit(choices[0],end)
        if self.transient and now >= self.transient['end']: self.transient=None

    def suppress_transients(self):
        self.window=None; self.transient=None

    def observe(self,result,frame_timestamp,source,generation):
        if not _time(frame_timestamp) or not isinstance(source,str) or not source or not isinstance(generation,int) or isinstance(generation,bool) or generation<0:
            return self.snapshot()
        if self.generation is not None and (generation<self.generation or (generation==self.generation and source!=self.source)):
            return self.snapshot()
        if self.generation is None or generation>self.generation:
            self.reset('source_generation',source,generation)
        if self.watermark is not None and frame_timestamp<=self.watermark: return self.snapshot()
        if self.last_valid is not None and frame_timestamp-self.last_valid>1:
            self.reset('frame_gap',source,generation)
        # Flush before processing: a boundary observation starts the next window.
        self._flush(frame_timestamp)
        self.watermark=frame_timestamp
        self.changes=[]
        if not isinstance(result,dict) or result.get('hud_valid') is not True:
            self.reset('hud_invalid',source,generation); self.watermark=frame_timestamp
            return self.snapshot()
        self.last_valid=frame_timestamp; parts=result.get('components')
        parts=parts if isinstance(parts,dict) else {}
        for k in COMPONENTS:
            cfg=self.cfg['components'][k]; ob=parts.get(k); p=self.parts[k]
            ratio=ob.get('ratio') if isinstance(ob,dict) else None
            raw=deepcopy(ob) if isinstance(ob,dict) else {}
            valid=(cfg['enabled'] and isinstance(ob,dict) and ob.get('present') is True and ob.get('readable') is True
                   and _time(ratio) and 0<=ratio<=1)
            if not valid:
                self.parts[k]=self._empty(); self.parts[k]['raw']=raw
                self.parts[k]['ratio']=ratio if _time(ratio) and 0<=ratio<=1 else None
                self._remove(k)
                continue
            eligible=ob.get('feedback_eligible') is True
            if not eligible:
                # A visual percentage that is not approved for feedback cannot build a feedback baseline.
                self.parts[k]=self._empty(); p=self.parts[k]; p['ratio']=ratio; p['raw']=raw
                self._remove(k)
                continue
            p['ratio']=ratio; p['eligible']=True; p['raw']=raw
            if cfg['low_enabled'] and ratio<=cfg['low_threshold_pct']/100:
                self._remove(k,{'vehicle_damage'})
            if cfg['low_enabled'] and p['baseline'] is None:
                if ratio<=cfg['low_threshold_pct']/100:
                    if p['below_since'] is None: p['below_since']=frame_timestamp
                else: p['below_since']=None
            if p['baseline'] is None:
                p['samples'].append((frame_timestamp,ratio))
                # Build baseline only from mutually consistent, new readings.
                p['samples']=p['samples'][-20:]
                if max(v for _,v in p['samples'])-min(v for _,v in p['samples'])>.02:
                    p['samples']=[(frame_timestamp,ratio)]
                if len(p['samples'])>=3 and frame_timestamp-p['samples'][0][0]>=.4-1e-9:
                    p['baseline']=sum(v for _,v in p['samples'])/len(p['samples']); p['samples']=[]
                    p['initial_low']=bool(cfg['low_enabled'] and ratio<=cfg['low_threshold_pct']/100)
            else:
                base=p['baseline']
                if ratio>base+1e-9:
                    prev=p['rise']; p['drop']=None
                    if prev is not None and abs(prev-ratio)<=.02+1e-9:
                        p['baseline']=(prev+ratio)/2; p['rise']=None
                    else: p['rise']=ratio
                elif base-ratio>1e-9:
                    p['rise']=None
                    prev=p['drop']
                    if prev is not None and abs(prev-ratio)<=.02+1e-9:
                        value=(prev+ratio)/2; delta=max(0,base-value)
                        if delta>=.03-1e-9:
                            self.changes.append(dict(component=k,from_ratio=base,to_ratio=value,delta_pp=round(delta*100,4),was_low=p['low']))
                            p['baseline']=value; p['drop']=None
                            if p['low'] and cfg['low_enabled']:
                                if p['last_worsen'] is None or frame_timestamp-p['last_worsen']>=1-1e-9:
                                    self._queue(self._choice('vehicle_low_worsen',k,cfg['worsen_strength'],cfg['worsen_duration'],cfg['worsen_waveform'],'timed'),frame_timestamp)
                                    p['last_worsen']=frame_timestamp
                            elif cfg['damage_enabled'] and (not cfg['low_enabled'] or ratio>cfg['low_threshold_pct']/100):
                                self._queue_damage(k,base,value,frame_timestamp)
                        else: p['drop']=ratio
                    else: p['drop']=ratio
                else: p['drop']=None; p['rise']=None
            if cfg['low_enabled'] and p['baseline'] is not None:
                threshold=cfg['low_threshold_pct']/100
                if not p['low']:
                    if ratio<=threshold:
                        if p['below_since'] is None: p['below_since']=frame_timestamp
                        elif frame_timestamp-p['below_since']>=1-1e-9:
                            p['low']=True; p['below_since']=None
                            if not p['initial_low']:
                                self._emit(self._choice('vehicle_low_entry',k,cfg['entry_strength'],cfg['entry_duration'],cfg['entry_waveform'],'timed'),frame_timestamp)
                            p['initial_low']=False
                    else: p['below_since']=None; p['initial_low']=False
                else:
                    if ratio>=threshold+.05-1e-9:
                        if p['above_since'] is None:p['above_since']=frame_timestamp
                        elif frame_timestamp-p['above_since']>=1-1e-9:
                            p['low']=False; p['above_since']=None; p['last_worsen']=None
                            self._remove(k,{'vehicle_low_worsen','vehicle_low_entry'})
                    else:p['above_since']=None
            elif not cfg['low_enabled']:
                p['low']=False; p['below_since']=None; p['above_since']=None
        return self.snapshot()

    def snapshot(self,now=None):
        return dict(source=self.source,generation=self.generation,session_id=self.session_id,reason=self.reason,changes=deepcopy(self.changes),
                    baseline_ready=any(p['eligible'] and p['baseline'] is not None for p in self.parts.values()),
                    timestamp=self.last_valid,stale=(not _time(now) or self.last_valid is None or not 0<=now-self.last_valid<=1) if now is not None else False,
                    components={k:{**{'present':False,'readable':False}, **p['raw'], 'ratio':p['ratio'], 'eligible':p['eligible'], 'baseline':p['baseline'], 'baseline_ready':p['baseline'] is not None, 'low':p['low']} for k,p in self.parts.items()})

    def select(self,now):
        if not _time(now) or self.last_valid is None or not 0<=now-self.last_valid<=1:
            self.suppress_transients(); return None
        self._flush(now)
        if not self.cfg['feedback_enabled']: return None
        choices=[]
        if self.transient: choices.append(self.transient['choice'])
        for k,p in self.parts.items():
            c=self.cfg['components'][k]
            if p['low'] and p['eligible'] and c['enabled'] and c['low_enabled']:
                choices.append(self._choice('vehicle_low',k,c['low_strength'],.2,c['low_waveform'],'continuous'))
        if not choices:return None
        choices.sort(key=lambda c:(-c['profile']['strength'],0 if c['origin']=='timed' else 1,COMPONENTS.index(c['component'])))
        if choices[0]['origin']=='continuous' and self.transient:
            self.transient=None
        return deepcopy(choices[0])
