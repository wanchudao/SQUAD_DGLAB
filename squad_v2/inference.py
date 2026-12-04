"""B FP32 inference, without torch/Ultralytics. Letterbox matches the frozen video runner."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import threading
import time
import cv2
import numpy as np

NAMES=("bleeding","incap")

def prepare(frame):
    h,w=frame.shape[:2]
    if min(h,w)<1: raise ValueError("空画面")
    r=min(1280/h,1280/w); nw,nh=round(w*r),round(h*r)
    dw,dh=(1280-nw)/2,(1280-nh)/2
    resized=cv2.resize(frame,(nw,nh),interpolation=cv2.INTER_LINEAR) if (nw,nh)!=(w,h) else frame
    padded=cv2.copyMakeBorder(resized,round(dh-.1),round(dh+.1),round(dw-.1),round(dw+.1),cv2.BORDER_CONSTANT,value=(114,114,114))
    tensor=np.ascontiguousarray(padded[:,:,::-1].transpose(2,0,1)[None],dtype=np.float32)/255.
    return tensor,(r,dw,dh,w,h)

def decode(raw, transform, threshold=.85):
    a=np.asarray(raw)
    if a.shape != (1,6,33600) or not np.isfinite(a).all(): raise ValueError(f"B输出无效：{a.shape}")
    p=a[0].T; classes=np.argmax(p[:,4:],axis=1); scores=np.max(p[:,4:],axis=1)
    ids=np.flatnonzero(scores>=threshold)
    # Same best-class, class-aware NMS as the B baseline; no extra objectness channel.
    ids=ids[np.argsort(-scores[ids],kind="stable")][:30000]
    boxes=p[:,:4].copy(); boxes[:,:2]-=p[:,2:4]/2; boxes[:,2:]=boxes[:,:2]+p[:,2:4]
    keep=[]
    while len(ids) and len(keep)<20:
        i=ids[0]; keep.append(i); rest=ids[1:]
        lo=np.maximum(boxes[i,:2],boxes[rest,:2]); hi=np.minimum(boxes[i,2:],boxes[rest,2:])
        inter=np.prod(np.maximum(hi-lo,0),axis=1)
        area=np.prod(np.maximum(boxes[rest,2:]-boxes[rest,:2],0),axis=1)
        iou=inter/(np.prod(np.maximum(boxes[i,2:]-boxes[i,:2],0))+area-inter+1e-7)
        ids=rest[(classes[rest]!=classes[i]) | (iou<=.7)]
    r,dx,dy,w,h=transform; result=[]
    for i in keep:
        b=(boxes[i]-np.array([round(dx-.1),round(dy-.1),round(dx-.1),round(dy-.1)]))/r
        b[[0,2]]=np.clip(b[[0,2]],0,w); b[[1,3]]=np.clip(b[[1,3]],0,h)
        result.append({"xyxy":b.tolist(),"score":float(scores[i]),"class_id":int(classes[i]),"name":NAMES[classes[i]]})
    return result

class Detector:
    def __init__(self,model:Path,backend="directml",adapter_index=-1,profile=False):
        if backend != 'directml':raise ValueError('仅支持显卡DirectML，纯CPU模式已移除')
        import onnxruntime as ort
        metadata=json.loads(model.with_suffix(".json").read_text(encoding="utf-8"))
        digest=hashlib.sha256(model.read_bytes()).hexdigest()
        if digest != metadata["onnx_sha256"]: raise ValueError("模型校验失败，请重新解压完整软件包")
        opts=ort.SessionOptions(); opts.enable_mem_pattern=False; opts.execution_mode=ort.ExecutionMode.ORT_SEQUENTIAL
        opts.intra_op_num_threads=2; opts.inter_op_num_threads=1
        if profile:
            from .config import user_dir
            opts.enable_profiling=True;opts.profile_file_prefix=str(user_dir('checks')/'ort_profile')
        if backend=="directml":
            if "DmlExecutionProvider" not in ort.get_available_providers(): raise RuntimeError("DirectML不可用，请检查显卡驱动或重新选择显卡")
            from .win32 import adapters
            choices=adapters()
            if adapter_index<0:
                hardware=[a for a in choices if not a["software"] and a["vram"]>0]
                if not hardware: raise RuntimeError("未发现可用独立显卡，请检查驱动或手动选择显卡")
                adapter_index=max(hardware,key=lambda a:a["vram"])["index"]
            chosen=next((a for a in choices if a["index"]==adapter_index and not a["software"]),None)
            if chosen is None: raise RuntimeError("指定显卡无效")
            providers=[("DmlExecutionProvider",{"device_id":adapter_index}),"CPUExecutionProvider"]
            self.device=chosen["name"]
        self.session=ort.InferenceSession(str(model),sess_options=opts,providers=providers)
        self.session.disable_fallback()
        if backend=="directml" and self.session.get_providers()[0]!="DmlExecutionProvider": raise RuntimeError("DirectML初始化失败，已拒绝静默CPU降级")
        self.lock=threading.Lock()
        self.name=self.session.get_inputs()[0].name
        if self.session.get_inputs()[0].shape != [1,3,1280,1280]: raise ValueError("B模型输入尺寸错误")
        self.run(np.zeros((1080,1920,3),dtype=np.uint8))
        self.profile_counts={}
        if profile:
            from collections import Counter
            trace=Path(self.session.end_profiling())
            events=json.loads(trace.read_text(encoding='utf-8'))
            self.profile_counts=dict(Counter(e.get('args',{}).get('provider') for e in events if e.get('args',{}).get('provider')))
            if backend=='directml' and not self.profile_counts.get('DmlExecutionProvider'):
                raise RuntimeError('未确认模型算子在DirectML上执行')
    def run(self,frame,threshold=.85):
        started=time.perf_counter(); tensor,transform=prepare(frame)
        with self.lock: raw=self.session.run(None,{self.name:tensor})[0]
        return decode(raw,transform,threshold),(time.perf_counter()-started)*1000
