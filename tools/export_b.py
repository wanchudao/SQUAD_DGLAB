"""Development-only export. Run with the original torch runtime plus isolated onnx deps.
No checkpoint unpickling; the reviewed finite numeric state is loaded with allow_pickle=False.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import os

def main():
    p=argparse.ArgumentParser(); p.add_argument('--training-root',required=True); p.add_argument('--output',required=True); p.add_argument('--export-deps',required=True)
    a=p.parse_args(); root=Path(a.training_root); out=Path(a.output)
    sys.path.insert(0,str(Path(a.export_deps)))
    sys.path.append(str(root.parents[0]/'.venv/Lib/site-packages'))
    os.environ['YOLO_CONFIG_DIR']=str(out.parent/'export_settings')
    import numpy as np
    import torch
    import onnx
    from ultralytics.nn.tasks import DetectionModel
    torch.set_num_threads(2)
    profile=json.loads((root/'configs/B_current_inference.json').read_text(encoding='utf-8'))
    sha=lambda f:hashlib.sha256(Path(f).read_bytes()).hexdigest()
    assert sha(profile['model'])==profile['model_sha256']
    numeric=root/'reports/B_label_fix_20261019/candidate_float32.npz'
    assert sha(numeric)=='d4c5d25c23b5b88b3c12fbd4fb7d8adeb6987b2aa809ea5c16085b1bfaf8c83e'
    model=DetectionModel(str(root/'configs/yolov8s_2classes.yaml'),nc=2,ch=3,verbose=False)
    with np.load(numeric,allow_pickle=False) as archive:
        state={k:torch.from_numpy(archive[k].copy()) for k in archive.files}
    assert len(state)==355 and all(torch.isfinite(v).all().item() for v in state.values())
    model.load_state_dict(state,strict=True); model=model.float().eval().fuse(verbose=False)
    head=model.model[-1]; head.export=True; head.format='onnx'; head.dynamic=False
    dummy=torch.zeros(1,3,1280,1280)
    out.parent.mkdir(parents=True,exist_ok=True)
    if out.exists(): raise FileExistsError('Preserve existing ONNX model')
    with torch.inference_mode():
        torch.onnx.export(model,dummy,str(out),opset_version=17,input_names=['images'],output_names=['detections'],dynamic_axes=None,do_constant_folding=True)
    graph=onnx.load(str(out)); onnx.checker.check_model(graph)
    manifest=dict(schema_version=1,source_pt_sha256=profile['model_sha256'],numeric_sha256=sha(numeric),onnx_sha256=sha(out),classes=['bleeding','incap'],input=[1,3,1280,1280],output=[1,6,33600],opset=17,precision='FP32',confidence=.85,nms_iou=.7,max_det=20)
    out.with_suffix('.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print(json.dumps(manifest),flush=True)

if __name__=='__main__': main()
