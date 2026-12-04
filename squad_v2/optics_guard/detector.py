"""Fixed-position, masked pattern guard. No model, temporal state or score editing."""
from pathlib import Path
import json
import cv2
import numpy as np

DEFAULTS = dict(correlation_threshold=0.92, edge_threshold=0.75,
                block_threshold=0.80, search_radius=2, min_mask_pixels=128,
                min_template_std=12.0, min_edge_pixels=24)


def default_config():
    return dict(DEFAULTS)


def load_bank(asset_dir, config=None):
    return FixedOpticsGuard(asset_dir, config)


def _read_image(path, flags):
    # imdecode supports Windows Unicode asset paths.
    try:
        return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), flags)
    except (OSError, ValueError):
        return None


def _ncc(a, b, mask):
    x = a[mask].astype(np.float32); y = b[mask].astype(np.float32)
    if len(x) < 16:
        return -1.0
    x -= x.mean(); y -= y.mean()
    denominator = float(np.linalg.norm(x) * np.linalg.norm(y))
    return float(np.dot(x, y) / denominator) if denominator > 1e-6 else -1.0


def _best_match(gray, template, mask, roi, radius):
    x1,y1,x2,y2=roi
    sx=max(0,x1-radius);sy=max(0,y1-radius)
    ex=min(640,x2+radius);ey=min(360,y2+radius)
    search=gray[sy:ey,sx:ex].astype(np.float32)
    m=mask.astype(np.float32);n=float(m.sum())
    centered=(template.astype(np.float32)-float(template[mask].mean()))*m
    energy=float(np.sum(centered*centered))
    sums=cv2.matchTemplate(search,m,cv2.TM_CCORR)
    sums2=cv2.matchTemplate(search*search,m,cv2.TM_CCORR)
    numerator=cv2.matchTemplate(search,centered,cv2.TM_CCORR)
    variance=np.maximum(sums2-sums*sums/n,0)
    denominator=np.sqrt(energy*variance)
    scores=np.full_like(denominator,-1.0)
    np.divide(numerator,denominator,out=scores,where=denominator>1e-6)
    by,bx=np.unravel_index(int(scores.argmax()),scores.shape)
    dx=sx+int(bx)-x1;dy=sy+int(by)-y1
    crop=gray[y1+dy:y2+dy,x1+dx:x2+dx]
    # Report the exact original expression at the chosen peak, preserving score semantics.
    return _ncc(template,crop,mask),dx,dy,crop


class FixedOpticsGuard:
    def __init__(self, asset_dir, config=None):
        self.asset_dir = Path(asset_dir)
        if isinstance(config, (str, Path)):
            config = json.loads(Path(config).read_text(encoding='utf-8-sig'))
        self.config = dict(DEFAULTS, **(config or {}))
        if not 0 <= int(self.config['search_radius']) <= 4:
            raise ValueError('search_radius must be 0..4')
        for key in ('correlation_threshold', 'edge_threshold', 'block_threshold'):
            if not 0 <= float(self.config[key]) <= 1:
                raise ValueError('Invalid threshold: ' + key)
        for name, overrides in self.config.get('per_template',{}).items():
            if set(overrides)-{'correlation_threshold','edge_threshold','block_threshold'}:
                raise ValueError('Unknown per-template field: '+name)
            if any(not 0<=float(v)<=1 for v in overrides.values()):
                raise ValueError('Invalid per-template threshold: '+name)
        manifest = json.loads((self.asset_dir / 'templates.json').read_text(encoding='utf-8-sig'))
        records = manifest if isinstance(manifest, list) else manifest['records']
        self.templates = []; self.rejected_assets = []
        for row in records:
            try:
                if not row.get('guard_eligible', True):
                    raise ValueError('asset marked ineligible')
                roi = list(map(int, row['roi_xyxy'])); x1,y1,x2,y2 = roi
                if not (0 <= x1 < x2 <= 640 and 0 <= y1 < y2 <= 360):
                    raise ValueError('invalid ROI')
                template = _read_image(self.asset_dir / row['template_path'], cv2.IMREAD_GRAYSCALE)
                mask = _read_image(self.asset_dir / row['mask_path'], cv2.IMREAD_GRAYSCALE)
                if template is None or mask is None:
                    raise ValueError('unreadable template/mask')
                if template.shape == (360,640): template = template[y1:y2,x1:x2]
                if mask.shape == (360,640): mask = mask[y1:y2,x1:x2]
                if template.shape != (y2-y1,x2-x1) or mask.shape != template.shape:
                    raise ValueError('template/mask dimensions differ from ROI')
                mask = mask > 127
                if mask.sum() < self.config['min_mask_pixels']:
                    raise ValueError('insufficient mask support')
                if float(template[mask].std()) < self.config['min_template_std']:
                    raise ValueError('template lacks contrast')
                edges = (cv2.Canny(template,50,150) > 0) & mask
                if edges.sum() < self.config['min_edge_pixels']:
                    raise ValueError('insufficient edge support')
                h,w = template.shape; blocks=[]
                for ya,yb in ((0,h//2),(h//2,h)):
                    for xa,xb in ((0,w//2),(w//2,w)):
                        bm=np.zeros_like(mask); bm[ya:yb,xa:xb]=mask[ya:yb,xa:xb]
                        if bm.sum()>=32 and template[bm].std()>=self.config['min_template_std']:
                            blocks.append(bm)
                if len(blocks)<2: raise ValueError('fewer than two spatial contrast supports')
                self.templates.append(dict(row=row, roi=roi, image=template, mask=mask,
                                           edges=edges, blocks=blocks))
            except (KeyError, ValueError) as error:
                self.rejected_assets.append(dict(template_id=row.get('id'),reason=str(error)))

    def predict(self, bgr):
        if not isinstance(bgr,np.ndarray) or bgr.shape != (360,640,3) or bgr.dtype != np.uint8:
            return dict(matched=False,template_id=None,score=None,reason='invalid_input_640x360_uint8_required',diagnostics=[])
        gray=cv2.cvtColor(bgr,cv2.COLOR_BGR2GRAY)
        radius=int(self.config['search_radius']); diagnostics=[]
        for t in self.templates:
            thresholds=dict(self.config,**self.config.get('per_template',{}).get(t['row']['id'],{}))
            corr,dx,dy,crop=_best_match(gray,t['image'],t['mask'],t['roi'],radius)
            observed=cv2.dilate(cv2.Canny(crop,50,150),np.ones((3,3),np.uint8))>0
            edge=float(observed[t['edges']].mean())
            blocks=[_ncc(t['image'],crop,m) for m in t['blocks']]
            supported=sum(s>=thresholds['block_threshold'] for s in blocks)
            passed=(corr>=thresholds['correlation_threshold'] and edge>=thresholds['edge_threshold'] and supported>=2)
            diagnostics.append(dict(template_id=t['row']['id'],score=corr,edge_support=edge,
                                    block_scores=blocks,supported_blocks=supported,offset=[dx,dy],matched=bool(passed)))
        hits=[d for d in diagnostics if d['matched']]
        best=max(hits or diagnostics,key=lambda d:d['score'],default=None)
        return dict(matched=bool(hits),template_id=best['template_id'] if hits else None,
                    score=best['score'] if best else None,
                    reason='fixed_seat_pattern_confirmed' if hits else 'no_confirmed_fixed_seat_pattern',
                    diagnostics=diagnostics,rejected_assets=self.rejected_assets)
