"""Read-only model regression. Writes only the explicitly supplied new report directory."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def write(p,d):
    t=p.with_suffix('.tmp');t.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8');t.replace(p)

def cases(root):
    data=root/'datasets/ui1814_B_label_fix_20261019';manifest=read(data/'manifest.json')
    val=[Path(p) for p in (data/'val_effective89.txt').read_text(encoding='utf-8').splitlines() if p]
    lookup={Path(r['image_relative']).name:r for r in manifest}
    negatives=[r for r in manifest if r.get('negative')]
    assert len(val)==89 and len(negatives)==702
    items={p.name:dict(lookup[p.name],path=str(p),heldout=True) for p in val}
    for row in negatives:
        p=data/row['image_relative'];items.setdefault(p.name,dict(row,path=str(p),heldout=row['split']=='val'))
    return list(items.values())

def main():
    p=argparse.ArgumentParser();p.add_argument('--training-root',required=True);p.add_argument('--out',required=True);p.add_argument('--reference',action='store_true');p.add_argument('--video',action='store_true');a=p.parse_args()
    root=Path(a.training_root);out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    if a.reference:
        sys.path.append(str(root.parent/'.venv/Lib/site-packages'))
    import cv2,numpy as np
    from squad_v2.inference import prepare,decode,Detector
    cv2.setNumThreads(1)
    data=root/'datasets/ui1814_B_label_fix_20261019';manifest_before=sha(data/'manifest.json')
    items=cases(root);status=dict(pid=os.getpid(),phase='reference' if a.reference else 'onnx',checked=0,total=len(items),state='running')
    write(out/'status.json',status)
    if a.reference:
        import torch
        from ultralytics.nn.tasks import DetectionModel
        torch.set_num_threads(2);torch.set_num_interop_threads(1)
        m=DetectionModel(str(root/'configs/yolov8s_2classes.yaml'),nc=2,ch=3,verbose=False)
        with np.load(root/'reports/B_label_fix_20261019/candidate_float32.npz',allow_pickle=False) as ar:state={k:torch.from_numpy(ar[k].copy()) for k in ar.files}
        m.load_state_dict(state,strict=True);m=m.float().eval().fuse(verbose=False).cuda();m.model[-1].export=True;m.model[-1].format='onnx'
        def run(frame):
            tensor,transform=prepare(frame)
            with torch.inference_mode():raw=m(torch.from_numpy(tensor).cuda()).cpu().numpy()
            return decode(raw,transform,.05),0
        name='reference.jsonl';baseline={}
    else:
        detector=Detector(Path(__file__).resolve().parents[1]/'model/B_v2_fp32.onnx')
        run=lambda f:detector.run(f,.05)
        baseline={v['name']:v for v in map(json.loads,(out/'reference.jsonl').read_text(encoding='utf-8').splitlines())}
        name='onnx.jsonl'
    if (out/name).exists():raise FileExistsError(name)
    results=[];timings=[];differences=[];held=Counter();neg=Counter();numeric=[]
    with (out/name).open('x',encoding='utf-8') as log:
        for i,row in enumerate(items,1):
            path=Path(row['path']);assert sha(path)==row['image_sha256']
            frame=cv2.imdecode(np.fromfile(path,dtype=np.uint8),cv2.IMREAD_COLOR);assert frame is not None
            predictions,ms=run(frame);timings.append(ms)
            item=dict(name=path.name,split=row['split'],negative=row.get('negative',False),heldout=row['heldout'],predictions=predictions)
            log.write(json.dumps(item,ensure_ascii=False)+'\n');results.append(item)
            accepted=[b for b in predictions if b['score']>=.85]
            label=data/row['label_relative'];assert sha(label)==row['label_sha256']
            truth=[list(map(float,line.split())) for line in label.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
            if row.get('negative'):
                assert not truth
                neg[row['split']+'_images']+=1;neg[row['split']+'_false_positive_images']+=bool(accepted)
            if row['heldout']:
                held['images']+=1
                for cl in (0,1):
                    expected=[b for b in truth if int(b[0])==cl];actual=[b for b in accepted if b['class_id']==cl]
                    # Greedy same-class IoU match; presence alone is not sufficient for boxes.
                    available=list(actual);matched=0
                    for t in expected:
                        _,x,y,w,h=t;gt=np.array([x-w/2,y-h/2,x+w/2,y+h/2])*np.array([frame.shape[1],frame.shape[0]]*2)
                        best=None;best_iou=0
                        for j,b in enumerate(available):
                            bb=np.array(b['xyxy']);inter=np.prod(np.maximum(np.minimum(bb[2:],gt[2:])-np.maximum(bb[:2],gt[:2]),0));iou=inter/(np.prod(bb[2:]-bb[:2])+np.prod(gt[2:]-gt[:2])-inter+1e-7)
                            if iou>best_iou:best=j;best_iou=iou
                        if best is not None and best_iou>=.5:matched+=1;available.pop(best)
                    held[f'{cl}_tp']+=matched;held[f'{cl}_fn']+=len(expected)-matched;held[f'{cl}_fp']+=len(actual)-matched
            if not a.reference:
                before=[b for b in baseline[path.name]['predictions'] if b['score']>=.85]
                if [b['class_id'] for b in before]!=[b['class_id'] for b in accepted]:differences.append({'name':path.name,'kind':'threshold','before':before,'after':accepted})
                for b,c in zip(before,accepted):numeric.append({'score_difference':abs(b['score']-c['score']),'max_box_difference_px':float(np.max(np.abs(np.array(b['xyxy'])-np.array(c['xyxy']))))})
            if i%25==0 or i==len(items):status['checked']=i;write(out/'status.json',status)
            assert sha(path)==row['image_sha256'] and sha(label)==row['label_sha256']
    assert sha(data/'manifest.json')==manifest_before
    if a.reference:
        write(out/'reference_summary.json',dict(images=len(results),heldout=dict(held),negatives=dict(neg),manifest_sha256=manifest_before))
        status.update(state='reference_complete');write(out/'status.json',status);return
    summary=dict(images=len(results),heldout89=dict(held),negatives702=dict(neg),threshold_differences=differences,numeric_max={k:max((n[k] for n in numeric),default=0) for k in ('score_difference','max_box_difference_px')},latency_ms=dict(p50=float(np.median(timings)),p95=float(np.percentile(timings,95))),device=detector.device,manifest_sha256=manifest_before)
    write(out/'dataset_summary.json',summary)
    if a.video:
        video=root/'reports/B_video_20261019_1358';predictions=[json.loads(s) for s in (video/'predictions.jsonl').read_text(encoding='utf-8').splitlines()]
        labels=read(video/'visual_review/overview_labels.json')+read(video/'visual_review/brief_transition_labels.json');by_frame={r['frame_index']:r for r in labels}
        video_input=read(video/'input.json');source=Path(video_input['source'])
        assert sha(source)==video_input['source_sha256']
        cap=cv2.VideoCapture(str(source));index=0;changes=[];review=Counter();times=[]
        status.update(phase='video',checked=0,total=len(predictions));write(out/'status.json',status)
        with (out/'video_onnx.jsonl').open('x',encoding='utf-8') as log:
            while True:
                ok,frame=cap.read()
                if not ok:break
                det,ms=run(frame);times.append(ms);accepted=[b for b in det if b['score']>=.85];before=[b for b in predictions[index]['predictions'] if b['score']>=.85]
                item=dict(frame_index=index,predictions=det);log.write(json.dumps(item)+'\n')
                if sorted(b['class_id'] for b in accepted)!=sorted(b['class_id'] for b in before):changes.append(dict(frame_index=index,before=before,after=accepted))
                if index in by_frame:
                    for cl,key in ((0,'visible_bleeding'),(1,'visible_incap')):
                        expected=by_frame[index][key]
                        if expected is None:review[key+'_unclear']+=1;continue
                        actual=any(b['class_id']==cl for b in accepted)
                        review[key+('_tp' if expected and actual else '_fn' if expected else '_fp' if actual else '_tn')]+=1
                index+=1
                if index%100==0:status['checked']=index;write(out/'status.json',status)
        cap.release();assert index==len(predictions)==10144
        assert sha(source)==video_input['source_sha256']
        video_result=dict(frames=index,threshold_changes=changes,reviewed74=dict(review),latency_ms={'p50':float(np.median(times)),'p95':float(np.percentile(times,95))})
        write(out/'video_summary.json',video_result)
    status.update(state='complete',checked=status['total']);write(out/'status.json',status)
    print(json.dumps(summary),flush=True)

if __name__=='__main__':main()
