"""Export the frozen round-three checkpoint, without training or source changes."""
import sys, json, hashlib, shutil, os
from pathlib import Path
BASE=Path(__file__).resolve().parents[1]
ROOT=Path(r'E:\SQUAD_MODEL\suppression_20261022\observer_integration_20261029_v1')
FIXED=ROOT.parent/'fixed_optics_guard_20261028_v1'
CKPT=ROOT.parent/'round3_exploration_20261025_live_v1/runs/candidate_01/epoch_012.pt'
EXPECTED='8c994758c0350512335c8033916033f69d616731bfc399dc55fbca422b6b5bd8'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def main():
    sys.path.insert(0,r'E:\SQUAD_MODEL\.venv\Lib\site-packages')
    sys.path.insert(0,str(BASE/'.build/export_deps'))
    import torch,onnx
    from torchvision.models import mobilenet_v3_small
    assert sha(CKPT)==EXPECTED
    frozen=json.loads((FIXED/'reports/freeze_fixed_optics_v5_20261029.json').read_text(encoding='utf-8-sig'))
    for path,digest in frozen['files'].items():assert sha(path)==digest,path
    out=BASE/'model/suppression';out.mkdir(parents=True,exist_ok=True)
    target=out/'observer_fp32.onnx'
    if target.exists():raise FileExistsError(target)
    torch.set_num_threads(2)
    model=mobilenet_v3_small(weights=None);model.classifier[-1]=torch.nn.Linear(model.classifier[-1].in_features,1)
    ckpt=torch.load(CKPT,map_location='cpu',weights_only=True);model.load_state_dict(ckpt['model'],strict=True);model.eval()
    torch.onnx.export(model,torch.zeros(1,3,360,640),str(target),opset_version=17,input_names=['images'],output_names=['logit'],dynamo=False)
    graph=onnx.load(str(target));onnx.checker.check_model(graph)
    assert [d.dim_value for d in graph.graph.input[0].type.tensor_type.shape.dim]==[1,3,360,640]
    # Internal hard-sigmoid activations belong to MobileNet; the exported head is a raw logit.
    shutil.copytree(FIXED/'assets_v4_combined',out/'assets',dirs_exist_ok=False)
    shutil.copy2(FIXED/'config_v5_initial.json',out/'guard_config.json')
    hashes={str(p.relative_to(out)).replace('\\','/'):sha(p) for p in out.rglob('*') if p.is_file()}
    code={str(p.relative_to(BASE)).replace('\\','/'):sha(p) for p in (BASE/'squad_v2/optics_guard').glob('*.py')}
    metadata=dict(version=1,checkpoint=str(CKPT),checkpoint_sha256=EXPECTED,onnx_sha256=sha(target),input_shape=[1,3,360,640],output='single_raw_logit',opset=17,precision='FP32',sigmoid='exactly_once_in_adapter',preprocess='full_BGR_resize_640x360_LINEAR_RGB_float32_div255_ImageNet',guard_freeze_sha256=sha(FIXED/'reports/freeze_fixed_optics_v5_20261029.json'),guard_source_hashes=frozen['files'],files=hashes,code_files=code,guard_import_change='from detector import -> from .detector import',template_loading_order='templates.json records order')
    (out/'observer_fp32.json').write_text(json.dumps(metadata,indent=2),encoding='utf-8')
    exports=ROOT/'exports';exports.mkdir(exist_ok=True);shutil.copy2(target,exports/target.name);shutil.copy2(out/'observer_fp32.json',exports/'observer_fp32.json');shutil.copytree(out/'assets',exports/'assets');shutil.copy2(out/'guard_config.json',exports/'guard_config.json')
    print(json.dumps(dict(pid=os.getpid(),onnx_sha256=sha(target),output=str(target)),indent=2),flush=True)
if __name__=='__main__':main()

