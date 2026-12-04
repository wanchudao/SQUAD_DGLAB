"""Monotonic event state. A failed submission never consumes cooldown or death latch."""
from __future__ import annotations
COOLDOWN = {"bleeding":1., "incap":5., "death":5.}

class Rules:
    def __init__(self): self.reset()
    def reset(self):
        self.last_sent={}; self.incap_active=False; self.last_incap=None
        self.black_since=None; self.recovery_since=None; self.death_sent=False
        self.last_black_frame=None
    def observe(self, classes, black_fraction, now, *, frame_timestamp=None, max_frame_gap=1.):
        stamp = now if frame_timestamp is None else frame_timestamp
        if "incap" in classes:
            if not self.incap_active:
                self.incap_active=True; self.death_sent=False; self.black_since=None
            self.last_incap=now; self.recovery_since=None
        eligible=self.incap_active and self.last_incap is not None and now-self.last_incap <= 250
        if eligible and "incap" not in classes and black_fraction >= .9:
            # Use capture times, independent of time spent waiting for B inference.
            if self.black_since is None or not 0 < stamp-self.last_black_frame <= max_frame_gap:
                self.black_since=stamp
            self.last_black_frame=stamp
        else:
            self.black_since=self.last_black_frame=None
        if self.incap_active and "incap" not in classes and black_fraction < .5:
            if self.recovery_since is None: self.recovery_since=now
            if now-self.recovery_since >= 1.5:
                self.incap_active=False; self.last_incap=None; self.death_sent=False; self.black_since=None
        else: self.recovery_since=None
        if self.black_since is not None and stamp-self.black_since >= 1 and not self.death_sent:
            event="death"
        elif "incap" in classes: event="incap"
        elif "bleeding" in classes: event="bleeding"
        else: return None
        return event if now-self.last_sent.get(event,float("-inf")) >= COOLDOWN[event] else None
    def committed(self,event,now):
        self.last_sent[event]=now
        if event=="death": self.death_sent=True
    def interrupt(self, *, keep_black=False):
        # Missing samples cannot count toward a continuous black/recovery interval.
        # Confirmed incap evidence retains its original, non-extended 250s expiry.
        if not keep_black:self.black_since=self.last_black_frame=None
        self.recovery_since=None
