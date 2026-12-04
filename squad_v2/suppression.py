"""Frozen suppression observer. Independent DirectML session; never drives output."""
from __future__ import annotations
import hashlib,json,math,threading,time
from pathlib import Path
import cv2
import numpy as np

from .suppression_models import SUPPRESSION_CAPTURE_SHAPES


def prepare(frame):
    if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8
            or frame.shape not in (*SUPPRESSION_CAPTURE_SHAPES, (360, 640, 3))):
        raise ValueError('observer requires uint8 BGR 1920x1080, 2560x1440 or diagnostic 640x360')
    small=cv2.resize(frame,(640,360),interpolation=cv2.INTER_LINEAR)
    x=small[:,:,::-1].astype(np.float32)/255.
    x=(x-np.array([.485,.456,.406],np.float32))/np.array([.229,.224,.225],np.float32)
    return np.ascontiguousarray(x.transpose(2,0,1)[None]),small

def raw_state(score):return 'present' if score>=.85 else 'absent' if score<.05 else 'uncertain'

class SuppressionObserver:
    def __init__(self,model_dir:Path,adapter_index=-1,profile=False):
        import onnxruntime as ort
        self.model_dir=Path(model_dir);self.profile_counts={};self.model_ready=False
        meta=json.loads((self.model_dir/'observer_fp32.json').read_text(encoding='utf-8-sig'))
        def check(path,digest):
            if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:raise ValueError('Observer integrity check failed: '+str(path))
        for name,digest in meta['files'].items():check(self.model_dir/name,digest)
        base=Path(__file__).resolve().parents[1]
        for name,digest in meta['code_files'].items():check(base/name,digest)
        if 'DmlExecutionProvider' not in ort.get_available_providers():raise RuntimeError('Observer DirectML unavailable')
        from .win32 import adapters
        choices=adapters()
        if adapter_index<0:
            hardware=[a for a in choices if not a['software'] and a['vram']>0]
            if not hardware:raise RuntimeError('Observer GPU unavailable')
            adapter_index=max(hardware,key=lambda a:a['vram'])['index']
        chosen=next((a for a in choices if a['index']==adapter_index and not a['software']),None)
        if chosen is None:raise RuntimeError('Invalid observer GPU')
        self.device=chosen['name'];opts=ort.SessionOptions();opts.enable_mem_pattern=False
        opts.execution_mode=ort.ExecutionMode.ORT_SEQUENTIAL;opts.intra_op_num_threads=2;opts.inter_op_num_threads=1
        if profile:
            from .config import user_dir
            opts.enable_profiling=True;opts.profile_file_prefix=str(user_dir('checks')/'observer_ort_profile')
        self.session=ort.InferenceSession(str(self.model_dir/'observer_fp32.onnx'),sess_options=opts,providers=[('DmlExecutionProvider',{'device_id':adapter_index}),'CPUExecutionProvider'])
        self.session.disable_fallback()
        if self.session.get_providers()[0]!='DmlExecutionProvider':raise RuntimeError('Observer refused CPU fallback')
        inp=self.session.get_inputs()[0];self.name=inp.name
        if inp.shape!=[1,3,360,640] or inp.type!='tensor(float)':raise ValueError('Invalid observer model input')
        self.lock=threading.Lock();self.model_ready=True
        warmup=self.run(np.zeros((360,640,3),dtype=np.uint8))
        if warmup['state']=='error':raise RuntimeError(warmup['reason'])
        if profile:
            from collections import Counter
            trace=Path(self.session.end_profiling());events=json.loads(trace.read_text(encoding='utf-8'))
            self.profile_counts=dict(Counter(e.get('args',{}).get('provider') for e in events if e.get('args',{}).get('provider')))
            if not self.profile_counts.get('DmlExecutionProvider'):raise RuntimeError('Observer DirectML execution unconfirmed')
    def run(self,frameBGR):
        started=time.perf_counter();score=None;raw=None;excluded=False;state='error';reason=''
        try:
            tensor,small=prepare(frameBGR)
            with self.lock:output=self.session.run(None,{self.name:tensor})[0]
            if np.asarray(output).shape!=(1,1) or not np.isfinite(output).all():raise ValueError('Invalid observer logit')
            logit=float(output[0,0]);score=1/(1+math.exp(-logit)) if logit>=0 else math.exp(logit)/(1+math.exp(logit))
            raw=raw_state(score);state=raw;reason='score_threshold'
        except Exception as error:
            state='error';raw=None;excluded=False;reason='observer_error: '+str(error)
        return dict(state=state,raw_state=raw,score=score,excluded_fixed_seat=excluded,reason=reason,latency_ms=(time.perf_counter()-started)*1000,device=self.device,model_ready=self.model_ready and state!='error')



