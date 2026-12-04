"""Known-issue software repair: variable-width control keycap AND optical surround.

No OCR, key-label template, T03 pixels, model inference, or temporal state.
"""
import json
from pathlib import Path
import cv2
import numpy as np
from .detector import FixedOpticsGuard as TemplateGuard

GEOMETRY_DEFAULTS = dict(enabled=True, control_roi=[532,32,632,76],
    dark_threshold=75, bright_threshold=150, min_key_width=5, max_key_width=30,
    min_key_height=6,max_key_height=13,min_dark_fill=.55,min_border_bright=.75,
    min_glyph_pixels=2,min_adjacent_text_pixels=5,text_contrast=25,
    peripheral_dark_threshold=25,min_corner_dark_fraction=.88,min_dark_corners=3,
    min_center_visible_fraction=.45,center_visible_threshold=35)


class FixedOpticsGuard(TemplateGuard):
    def __init__(self,asset_dir,config=None):
        if isinstance(config,(str,Path)):
            config=json.loads(Path(config).read_text(encoding='utf-8-sig'))
        super().__init__(asset_dir,config)
        self.geometry=dict(GEOMETRY_DEFAULTS,**(config or {}).get('geometry',{}))
        c=self.geometry
        if set(c)-set(GEOMETRY_DEFAULTS):raise ValueError('Unknown geometry configuration')
        if len(c['control_roi'])!=4:raise ValueError('Invalid control ROI')
        x1,y1,x2,y2=c['control_roi']
        if not(1<=x1<x2<639 and 1<=y1<y2<359):raise ValueError('Invalid control ROI')
        for key in ('min_dark_fill','min_border_bright','min_corner_dark_fraction','min_center_visible_fraction'):
            if not 0<=c[key]<=1:raise ValueError('Invalid fraction: '+key)
        for key in ('dark_threshold','bright_threshold','text_contrast','peripheral_dark_threshold','center_visible_threshold'):
            if not 0<=c[key]<=255:raise ValueError('Invalid pixel threshold: '+key)
        if not(3<=c['min_key_width']<=c['max_key_width']<x2-x1 and 3<=c['min_key_height']<=c['max_key_height']<y2-y1):raise ValueError('Invalid key dimensions')
        if not 1<=c['min_dark_corners']<=4:raise ValueError('Invalid corner count')

    def predict_geometry(self,bgr):
        if not isinstance(bgr,np.ndarray) or bgr.shape!=(360,640,3) or bgr.dtype!=np.uint8:
            return dict(matched=False,template_id=None,score=None,reason='invalid_input',diagnostics={})
        c=self.geometry
        if not c['enabled']:
            return dict(matched=False,template_id=None,score=None,reason='geometry_disabled',diagnostics={})
        gray=cv2.cvtColor(bgr,cv2.COLOR_BGR2GRAY)
        x1,y1,x2,y2=map(int,c['control_roi']);roi=gray[y1:y2,x1:x2]
        # Resizing can erase a one-pixel top border. A dark-component search then
        # merges the button into the black optical surround. Find the bright
        # U-shaped outline instead; require both vertical sides AND its bottom.
        contours,_=cv2.findContours((roi>=c['bright_threshold']).astype(np.uint8),cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
        candidates=[]
        seen=set()
        for contour in contours:
            rx,ry,w,h=cv2.boundingRect(contour)
            x=x1+int(rx);y=y1+int(ry);w=int(w);h=int(h)
            if not(c['min_key_width']<=w<=c['max_key_width'] and c['min_key_height']<=h<=c['max_key_height']):continue
            if not .5<=w/h<=4.5:continue
            if (x,y,w,h) in seen:continue
            seen.add((x,y,w,h))
            crop=gray[y:y+h,x:x+w];inner=crop[1:-1,1:-1]
            dark=float(np.mean(inner<c['dark_threshold']))
            sides=[float(np.mean(side>=c['bright_threshold'])) for side in (crop[:,0],crop[:,-1],crop[-1,:])]
            border=min(sides)
            glyph=int(np.sum(inner>=c['bright_threshold']))
            tx1=x+w+2;tx2=min(638,tx1+48);ty1=max(0,y-1);ty2=min(360,y+h+1)
            text_crop=gray[ty1:ty2,tx1:tx2].astype(np.float32)
            text_local=text_crop-cv2.GaussianBlur(text_crop,(0,0),1)
            text=int(np.sum(text_local>=c['text_contrast']))
            passed=(dark>=c['min_dark_fill'] and border>=c['min_border_bright'] and
                    glyph>=c['min_glyph_pixels'] and text>=c['min_adjacent_text_pixels'])
            candidates.append(dict(box_xyxy=[x,y,x+w,y+h],dark_fill=dark,border_bright=border,border_sides=sides,
                                   glyph_pixels=glyph,adjacent_text_pixels=text,passed=bool(passed)))
        patches=[[10,20,100,75],[540,20,630,75],[10,280,100,330],[540,280,630,330]]
        corner=[float(np.mean(gray[b:d,a:e]<c['peripheral_dark_threshold'])) for a,b,e,d in patches]
        dark_corners=sum(v>=c['min_corner_dark_fraction'] for v in corner)
        center=float(np.mean(gray[100:260,220:420]>=c['center_visible_threshold']))
        optical=dark_corners>=c['min_dark_corners'] and center>=c['min_center_visible_fraction']
        keycap=any(v['passed'] for v in candidates);matched=bool(keycap and optical)
        return dict(matched=matched,template_id='control_hud_geometry' if matched else None,
                    score=None,reason='control_keycap_and_optical_surround' if matched else
                    'keycap_or_optical_evidence_missing',diagnostics=dict(keycap_present=keycap,
                    optical_surround=bool(optical),keycap_candidates=candidates,corner_dark_fraction=corner,
                    dark_corner_count=dark_corners,center_visible_fraction=center))

    def predict(self,bgr):
        old=super().predict(bgr);geometry=self.predict_geometry(bgr)
        result=dict(old);result['template_matched']=old['matched'];result['geometry']=geometry
        if geometry['matched']:
            result.update(matched=True,template_id=old['template_id'] or 'control_hud_geometry',
                          reason='template_or_control_keycap_and_optical_surround')
            if not old['matched']:result['score']=None
        return result

