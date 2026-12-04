"""Locate the 1080p driver HUD, then read geometry from native pixels."""
from pathlib import Path
import hashlib, json, time
import cv2
import numpy as np
from .config import resources

_NAMES=('hull','ammo','turret','engine','mobility')
def _unknown(reason):
    return {'present':False,'readable':False,'ratio':None,'feedback_eligible':False,'kind':None,'reason':reason}

class VehicleReader:
    def __init__(self, model_dir=None, adapter_index=-1, locator=None):
        self.model_dir=Path(model_dir) if model_dir is not None else resources()/'model'/'vehicle'
        self.cal=json.loads((self.model_dir/'calibration.json').read_text(encoding='utf-8'))
        if self.cal.get('resolution') != [1920,1080]:raise ValueError('unsupported vehicle calibration')
        from .vehicle_locator import VehicleLocator
        self.locator=locator if locator is not None else VehicleLocator(self.model_dir/'driver_hud.onnx',adapter_index)
        self.device=getattr(self.locator,'device','injected offline locator')
        self.clear()
        h=hashlib.sha256()
        for p in sorted(self.model_dir.glob('*')):
            if p.is_file(): h.update(p.name.encode());h.update(p.read_bytes())
        self.calibration_sha256=h.hexdigest()
        self.images={p.stem:cv2.imdecode(np.fromfile(str(p),dtype=np.uint8),cv2.IMREAD_COLOR) for p in self.model_dir.glob('*.png')}
        self.edges={k:cv2.Canny(v,60,160) for k,v in self.images.items()}
        self.templates={kind:[v for k,v in self.edges.items() if k.startswith(kind+'_')] for kind in ('ammo','turret','engine','track','wheel','speed_arc')}
        radians=np.deg2rad(np.arange(360))[:,None]; radii=np.arange(19,23)[None,:]
        self.ring_x=np.rint(24+np.cos(radians)*radii).astype(np.intp)
        self.ring_y=np.rint(24+np.sin(radians)*radii).astype(np.intp)
    @staticmethod
    def _score(a,b):
        return float(cv2.matchTemplate(a,b,cv2.TM_CCOEFF_NORMED)[0,0])
    @staticmethod
    def _ring_candidate(frame, x, y=933):
        # Experimental edge midpoint, measured from bottom clockwise in image
        # coordinates. A recognized icon is required before entering here.
        # This is diagnostic only until independent endpoint validation passes.
        patch=frame[y-26:y+25, x-26:x+26]
        value=cv2.cvtColor(patch,cv2.COLOR_BGR2HSV)[:,:,2]
        angles=np.arange(0,360,.5); theta=np.deg2rad(angles+90)
        radii=np.array([20.8,21.2,21.6,22.,22.4],np.float32)
        xx=(25.5097+np.cos(theta[:,None])*radii).astype(np.float32)
        yy=(25.0304+np.sin(theta[:,None])*radii).astype(np.float32)
        signal=np.max(cv2.remap(value,xx,yy,cv2.INTER_LINEAR),axis=1).astype(float)
        weights=np.exp(-.5*(np.arange(-6,7)/1.8)**2);weights/=weights.sum()
        smoothed=sum(w*np.roll(signal,int(i)) for i,w in zip(range(-6,7),weights))
        lo=float(np.percentile(smoothed,15));hi=float(np.percentile(smoothed,90))
        if hi<100 or hi-lo<45:return None
        threshold=(hi+lo)/2; active=smoothed>=threshold;starts=np.flatnonzero(active[8:100])
        if not len(starts) or starts[0]>24:return None
        i=8+int(starts[0])
        while i<len(active) and active[i]:i+=1
        if i>=len(active) or i==0:return None
        # Reject gaps and later bright islands; their source could be scenery.
        if np.any(active[min(i+9,len(active)):]):return None
        a,b=smoothed[i-1],smoothed[i]
        frac=(a-threshold)/(a-b) if a!=b else 0
        return round(float((i-1+np.clip(frac,0,1))*.5),2)
    def _icons(self,frame,name,x,kindnames):
        x+=self._dx;y=933+self._dy; patch=frame[y-11:y+12,x-12:x+13]; edges=cv2.Canny(patch,60,160)
        scores={}
        for kind in kindnames:
            scores[kind]=max((self._score(edges,v) for v in self.templates[kind]),default=0)
        kind=max(scores,key=scores.get); score=scores[kind]
        box=[x-23,y-23,x+24,y+24]
        if score < self.cal['icon_template_min_correlation']:
            return {**_unknown('slot not recognized; absence, zero, or occlusion cannot be distinguished'),'bbox':box,'match_score':round(score,3)}
        from .vehicle_ring import read_ring
        qualification=self.cal.get('ring_feedback_qualification',{})
        qualified=(qualification.get('resolution')==[1920,1080]
                   and name in qualification.get('components',[])
                   and qualification.get('geometry_version')=='native-fixed-ring-v1')
        measured=read_ring(frame,x,y,qualified=qualified,
                           center_offset_x=.5 if name in ('engine','mobility') else -.5)
        if not qualified:measured['reason']+='; observation only, ring calibration not enabled'
        return {**measured,'present':True,'kind':kind if name=='mobility' else name,
                'bbox':box,'match_score':round(score,3)}
    def clear(self):
        """Forget any cached localization when source or dimensions change."""
        self._last_cnn=None;self._last_box=None;self._last_box_time=None
        self._last_anchor_check=None;self._anchor_state=None;self._dx=0;self._dy=0
        locator=getattr(self,'locator',None)
        if locator is not None: locator.clear()
    def _match_native_anchor(self,frame,name,guessx,guessy):
        if name in ('engine','mobility'):
            x,y=self.cal['fixed_slots'][name];x1,y1,x2,y2=x-12,y-11,x+13,y+12
            templates=self.templates['engine'] if name=='engine' else self.templates['track']+self.templates['wheel']
        else:
            x1,y1,x2,y2=self.cal['anchor_regions'][name]
            templates=self.templates['speed_arc'] if name=='speed_arc' else [self.edges['marker']]
        pad=18;ax=x1+guessx-pad;ay=y1+guessy-pad;ex=x2+guessx+pad;ey=y2+guessy+pad
        if ax<0 or ay<0 or ex>frame.shape[1] or ey>frame.shape[0]:return -1.,None
        edges=cv2.Canny(frame[ay:ey,ax:ex],60,160);best=(-1.,None)
        for template in templates:
            _,score,_,point=cv2.minMaxLoc(cv2.matchTemplate(edges,template,cv2.TM_CCOEFF_NORMED))
            if score>best[0]:best=score,point
        if best[1] is None:return best[0],None
        return best[0],(ax+best[1][0]-x1,ay+best[1][1]-y1)
    def run(self,bgr):
        start=time.perf_counter(); out={'hud_valid':False,'reason':'invalid image','latency_ms':0.,'calibration_sha256':self.calibration_sha256,'components':{n:_unknown('HUD unavailable') for n in _NAMES}}
        try:
            if not isinstance(bgr,np.ndarray) or bgr.shape!=(1080,1920,3) or bgr.dtype!=np.uint8:
                self.clear();return out
            now=time.monotonic()
            if self._last_cnn is not None and now<self._last_cnn:self.clear()
            # A failed lookup is not a valid cached location. Retry on the next
            # new frame so entering a vehicle cannot wait for the stable-HUD
            # 0.5-second refresh period.
            if self._last_box is None or self._last_cnn is None or now-self._last_cnn>=.5:
                self._last_cnn=now
                self._last_box=self.locator.locate(bgr)
                self._last_box_time=now if self._last_box else None
                self._anchor_state=None
            if not self._last_box or self._last_box_time is None or now-self._last_box_time>1.:
                self._anchor_state=None
                out['reason']='driver HUD detector unavailable or stale';return out
            bx=self._last_box['bbox']
            if len(bx)!=4 or not np.isfinite(bx).all() or bx[0]>=bx[2] or bx[1]>=bx[3]:
                self.clear();out['reason']='invalid detector geometry';return out
            # Coarse CNN placement may be reused, but current-frame anchor
            # evidence must never be reused after a seat/view change. The caller
            # already schedules new frames at 0.2 s; a second time-based cache
            # can skip a new frame because of jitter or float rounding.
            guessx=round((bx[0]+bx[2])/2-960);guessy=round(bx[1]-790)
            shifts={};scores={};self._last_anchor_check=now
            self._anchor_state=None
            for name in ('speed_arc','marker'):
                scores[name],shifts[name]=self._match_native_anchor(bgr,name,guessx,guessy)
            used=('speed_arc','marker');tolerance=3
            primary=all(shifts[n] is not None and scores[n]>=self.cal['anchors_min_edge_correlation'][n] for n in used)
            if primary:
                primary=max(abs(shifts['speed_arc'][i]-shifts['marker'][i]) for i in (0,1))<=tolerance
            if not primary:
                # A speed scale can change appearance under video compression.
                # Keep its failed score, and require three independent native
                # anchors with a stricter shared one-pixel translation instead.
                for name in ('engine','mobility'):
                    scores[name],shifts[name]=self._match_native_anchor(bgr,name,guessx,guessy)
                used=('marker','engine','mobility');tolerance=1
                if not all(shifts[n] is not None and scores[n]>=.70 for n in used):
                    self._last_cnn=None
                    out['anchor_scores']={n:round(v,5) for n,v in scores.items()}
                    out['reason']='driver HUD local anchor unreadable';return out
            if any(max(shifts[n][i] for n in used)-min(shifts[n][i] for n in used)>tolerance for i in (0,1)):
                self._last_cnn=None
                out['anchor_scores']={n:round(v,5) for n,v in scores.items()}
                out['reason']='driver HUD anchors disagree';return out
            self._dx=round(sum(shifts[n][0] for n in used)/len(used));self._dy=round(sum(shifts[n][1] for n in used)/len(used))
            # Every sampled pixel must remain inside the supported native frame.
            if not (0<=650+self._dx and 1270+self._dx<=1920 and 0<=790+self._dy and 995+self._dy<=1080):
                self._last_cnn=None
                out['reason']='refined driver HUD outside frame';return out
            self._anchor_state={'scores':{n:round(v,5) for n,v in scores.items()},'used':used,
                                'offsets':{n:list(shifts[n]) if shifts[n] is not None else None for n in shifts}}
            scores=dict(self._anchor_state['scores'])
            out['anchor_scores']=scores;out['detector_bbox']=bx;out['refined_offset']=[self._dx,self._dy]
            out['anchors_used']=list(self._anchor_state['used']);out['anchor_offsets']=self._anchor_state['offsets']
            out['localization_age_ms']=round((now-self._last_box_time)*1000,3)
            engine=self._icons(bgr,'engine',1188,['engine'])
            mobility=self._icons(bgr,'mobility',1241,['track','wheel'])
            out['anchor_scores']['engine_slot']=engine.get('match_score',0)
            out['anchor_scores']['mobility_slot']=mobility.get('match_score',0)
            out['hud_valid']=True;out['reason']='CNN and original-frame anchors verified: '+'+'.join(self._anchor_state['used'])
            comp=out['components'];comp['ammo']=self._icons(bgr,'ammo',678,['ammo']);comp['turret']=self._icons(bgr,'turret',731,['turret']);comp['engine']=engine;comp['mobility']=mobility
            # fixed slot, robust median across inner three rows; horizontal fill from left.
            hsv=cv2.cvtColor(bgr[975+self._dy:980+self._dy,861+self._dx:1060+self._dx],cv2.COLOR_BGR2HSV);v=hsv[:,:,2];s=hsv[:,:,1]
            active=((v>=155)&(s<90))|((v>=125)&(s>=100));line=np.sum(active,axis=0)>=3
            # fill may be dark or obscured; never turn a missing/irregular bar into zero.
            prefix=0
            for bit in line:
                if not bit:break
                prefix+=1
            readable=prefix>=3 and not line[min(prefix+3,len(line)):].any()
            comp['hull']={'present':True,'readable':bool(readable),'ratio':round(prefix/199,4) if readable else None,'feedback_eligible':bool(readable),'kind':'bar','reason':'visible fill fraction at refined native HUD location; not game HP' if readable else 'bar fill is unclear','bbox':[861+self._dx,974+self._dy,1060+self._dx,982+self._dy],'endpoint_x':861+self._dx+prefix if readable else None}
            return out
        except (cv2.error,ValueError,IndexError,TypeError) as exc:
            out['hud_valid']=False;out['reason']='HUD read error: '+type(exc).__name__;out['components']={n:_unknown('HUD read error') for n in _NAMES};return out
        finally:
            out['latency_ms']=round((time.perf_counter()-start)*1000,3)
