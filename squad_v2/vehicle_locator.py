"""Single-class full-frame HUD detector; ambiguous or unsupported input fails closed."""
from pathlib import Path
from collections import Counter
import hashlib,json
import cv2
import numpy as np

INPUT_SHAPE = (1, 3, 640, 640)
OUTPUT_SHAPE = (1, 5, 8400)
CONFIDENCE = .70
NMS_IOU = .45

def prepare(bgr):
    """Letterbox a native frame without stretching its HUD geometry."""
    if not isinstance(bgr,np.ndarray) or bgr.dtype!=np.uint8 or bgr.ndim!=3 or bgr.shape[2]!=3:
        raise ValueError('invalid locator image')
    h,w=bgr.shape[:2]
    if not h or not w:raise ValueError('empty locator image')
    scale=min(640/w,640/h);nw,nh=round(w*scale),round(h*scale)
    left=(640-nw)//2;top=(640-nh)//2
    canvas=np.full((640,640,3),114,dtype=np.uint8)
    canvas[top:top+nh,left:left+nw]=cv2.resize(bgr,(nw,nh),interpolation=cv2.INTER_LINEAR)
    tensor=np.ascontiguousarray(canvas[:,:,::-1].transpose(2,0,1)[None],dtype=np.float32)/255.
    return tensor,(scale,left,top,w,h)

def decode(raw,transform):
    """One unambiguous post-NMS box is required; invalid output fails closed."""
    raw=np.asarray(raw)
    if raw.shape!=OUTPUT_SHAPE or raw.dtype!=np.float32 or not np.isfinite(raw).all():return None
    pred=raw[0].T
    cand=pred[pred[:,4]>=CONFIDENCE]
    if not len(cand) or np.any(cand[:,2:4]<=0):return None
    boxes=np.column_stack((cand[:,0]-cand[:,2]/2,cand[:,1]-cand[:,3]/2,
                           cand[:,0]+cand[:,2]/2,cand[:,1]+cand[:,3]/2))
    ids=np.argsort(-cand[:,4],kind='stable')
    keep=[]
    while len(ids):
        i=ids[0];keep.append(i)
        if len(keep)>1:return None
        rest=ids[1:]
        lo=np.maximum(boxes[i,:2],boxes[rest,:2]);hi=np.minimum(boxes[i,2:],boxes[rest,2:])
        intersection=np.prod(np.maximum(hi-lo,0),axis=1)
        areas=np.prod(boxes[rest,2:]-boxes[rest,:2],axis=1)
        iou=intersection/(np.prod(boxes[i,2:]-boxes[i,:2])+areas-intersection+1e-7)
        ids=rest[iou<=NMS_IOU]
    scale,left,top,w,h=transform;i=keep[0]
    xyxy=(boxes[i]-np.array([left,top,left,top],dtype=np.float32))/scale
    if xyxy[0]<0 or xyxy[1]<0 or xyxy[2]>w or xyxy[3]>h:return None
    return {'bbox':[float(v) for v in xyxy],'confidence':float(cand[i,4])}

class VehicleLocator:
    def __init__(self, model_path, adapter_index=-1, *, offline_cpu=False, profile=False):
        import onnxruntime as ort
        model_path=Path(model_path)
        meta=json.loads(model_path.with_suffix('.meta.json').read_text(encoding='utf-8'))
        digest=hashlib.sha256(model_path.read_bytes()).hexdigest()
        if (meta.get('sha256')!=digest or meta.get('class')!='driver_hud' or meta.get('opset')!=17
            or meta.get('dtype')!='float32' or meta.get('input_shape')!=list(INPUT_SHAPE)
            or meta.get('output_shape')!=list(OUTPUT_SHAPE)
            or meta.get('confidence_threshold')!=CONFIDENCE or meta.get('nms_iou_threshold')!=NMS_IOU):
            raise RuntimeError('vehicle model metadata/hash mismatch')
        opts=ort.SessionOptions();opts.intra_op_num_threads=2;opts.inter_op_num_threads=1
        opts.enable_mem_pattern=False;opts.execution_mode=ort.ExecutionMode.ORT_SEQUENTIAL
        if profile: opts.enable_profiling=True
        if offline_cpu:
            providers=['CPUExecutionProvider']; provider='CPUExecutionProvider';self.device='offline CPU'
        else:
            provider='DmlExecutionProvider'
            if provider not in ort.get_available_providers():raise RuntimeError('DirectML unavailable')
            from .win32 import adapters
            choices=adapters();hardware=[a for a in choices if not a['software']]
            if adapter_index<0:
                if not hardware:raise RuntimeError('no hardware DirectML adapter')
                adapter_index=max(hardware,key=lambda a:a['vram'])['index']
            selected=next((a for a in hardware if a['index']==adapter_index),None)
            if selected is None:raise RuntimeError('invalid DirectML adapter')
            providers=[(provider,{'device_id':adapter_index})];self.device=selected['name']
            # Prevent ORT's implicit CPU EP from executing unsupported graph nodes.
            opts.add_session_config_entry('session.disable_cpu_ep_fallback','1')
        self.adapter_index=adapter_index if not offline_cpu else None
        self.model_sha256=digest
        self.session=ort.InferenceSession(str(model_path),sess_options=opts,providers=providers)
        self.session.disable_fallback()
        if self.session.get_providers()[0]!=provider:raise RuntimeError('requested provider not active')
        ins=self.session.get_inputs();outs=self.session.get_outputs()
        if len(ins)!=1 or ins[0].shape!=[1,3,640,640] or ins[0].type!='tensor(float)' or len(outs)!=1 or outs[0].shape!=[1,5,8400] or outs[0].type!='tensor(float)':
            raise RuntimeError('unexpected vehicle model shape/type')
        self.input_name=ins[0].name
        warm=self.session.run(None,{self.input_name:np.zeros((1,3,640,640),np.float32)})[0]
        if warm.shape!=(1,5,8400) or not np.isfinite(warm).all():raise RuntimeError('invalid model warmup output')
        self.profile_counts={}
        if profile:
            trace=Path(self.session.end_profiling());events=json.loads(trace.read_text(encoding='utf-8'))
            self.profile_counts=dict(Counter(e.get('args',{}).get('provider') for e in events if e.get('args',{}).get('provider')))
            if not self.profile_counts.get(provider):raise RuntimeError('provider execution not observed')
            if not offline_cpu and self.profile_counts.get('CPUExecutionProvider'):
                raise RuntimeError('CPU graph execution observed for DirectML locator')
    def clear(self):
        pass
    def locate(self,bgr):
        try:x,transform=prepare(bgr)
        except ValueError:return None
        return decode(self.session.run(None,{self.input_name:x})[0],transform)

