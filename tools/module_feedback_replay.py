"""Synthetic module-feedback replay. No capture, models, sockets, APP or devices.

The explicit ratios below exercise the real VehicleState and Engine lifecycle.
They are not measured game frames and cannot establish dynamic ring accuracy.
Only infrastructure (threads, transport, sharing inbox, clock) is replaced.
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

EXPERIMENT = Path(__file__).resolve().parents[1]
SOURCE = EXPERIMENT if (EXPERIMENT / 'squad_v2').is_dir() else EXPERIMENT / 'source'
sys.path.insert(0, str(SOURCE))

from squad_v2.config import DEFAULTS
from squad_v2.engine import Engine
from squad_v2.vehicle_config import COMPONENTS
from squad_v2.vehicle_share import PROTOCOL_VERSION, SharedVehicleService

MODULES = ('ammo', 'turret', 'engine', 'mobility')


def observation(values=None, overrides=None, hud_valid=True):
    """All fields are explicit; missing components are absent with null ratio."""
    parts = {k: dict(present=False, readable=False, feedback_eligible=False,
                     ratio=None, kind='synthetic', reason='synthetic absent')
             for k in COMPONENTS}
    for k, value in (values or {}).items():
        parts[k] = dict(present=True, readable=True, feedback_eligible=True,
                        ratio=value, kind='synthetic', reason='explicit synthetic ratio')
    for k, fields in (overrides or {}).items():
        parts[k].update(fields)
    return dict(hud_valid=hud_valid, components=parts)


def feedback_config(receiver=False):
    cfg = copy.deepcopy(DEFAULTS)
    cfg.update(operation_mode='vehicle', preview=False, frame_interval=.1,
               vehicle_role='gunner' if receiver else 'local',
               gunner_receive_only=receiver, vehicle_local_enabled=not receiver)
    cfg['vehicle_share']['enabled'] = receiver
    cfg['vehicle']['feedback_enabled'] = True
    return cfg


class NoThread:
    def __init__(self, *args, **kwargs): self.alive = False
    def start(self): self.alive = True
    def is_alive(self): return self.alive
    def join(self, *args): self.alive = False


class MemoryAPP:
    supports_continuous = True
    paired = True
    ready = True
    epoch = 0
    error = ''
    def __init__(self):
        self.calls = []
        self.active = None
    def stop(self):
        self.calls.append(('stop',))
        if self.active:
            self.continuous_cancel(*self.active)
        return True
    def continuous_begin(self, task, generation, profile, channel):
        self.active = task, generation
        self.calls.append(('begin', task, generation, copy.deepcopy(profile), channel))
        return True
    def continuous_cancel(self, task, generation):
        if self.active == (task, generation):
            self.active = None
        self.calls.append(('cancel', task, generation)); return True
    def continuous_update(self, task, generation, strength):
        self.calls.append(('update', task, generation, strength))
        return self.active == (task, generation)
    def continuous_renew(self, task, generation):
        self.calls.append(('renew', task, generation)); return True
    def submit(self, *args): raise AssertionError('leased feedback expected')


class MemoryInbox:
    def __init__(self, cfg):
        self.connected = True; self.running = False; self.pending = None; self.resets = 0
    def start(self): self.running = True
    def stop(self): self.running = False; self.pending = None
    close = stop
    def status(self): return dict(connected=self.connected, running=self.running)
    def poll(self, now):
        packet, self.pending = self.pending, None
        return packet
    def pairing_info(self): return None
    def reset_vehicle(self): self.pending = None; self.resets += 1


class EngineReplay:
    """Real Engine methods with controlled time and no worker or I/O startup."""
    def __init__(self, cfg=None, receiver=False):
        self.cfg = copy.deepcopy(cfg or feedback_config(receiver))
        self.receiver = receiver; self.clock = 100.; self.frame = None
        self.app = MemoryAPP(); self.engine = None

    def __enter__(self):
        self.patches = [patch('squad_v2.engine.threading.Thread', NoThread),
                        patch('squad_v2.engine.SharedVehicleService', MemoryInbox),
                        patch('squad_v2.engine.time.monotonic', lambda: self.clock),
                        patch('squad_v2.engine.event_log', lambda *args, **kwargs: None)]
        for item in self.patches: item.start()
        self.engine = Engine(self.cfg, self.app)
        if self.receiver: self.engine.start_share()
        else:
            self.engine.capture = SimpleNamespace(source='synthetic-local', read=lambda: (self.frame, ''),
                                                   valid_target=lambda: ('', False), close=lambda: None)
        self.engine.start()
        self.engine.state.update(running=True, source='synthetic-local', model_ready=True)
        return self

    def __exit__(self, *args):
        try:
            if self.engine: self.engine.close()
        finally:
            for item in reversed(self.patches): item.stop()

    def feed(self, stamp, values=None, overrides=None, hud_valid=True, **packet_changes):
        self.clock = stamp
        result = observation(values, overrides, hud_valid)
        if self.receiver:
            packet = dict(timestamp=stamp, valid_until=stamp+1, source='synthetic-driver',
                          generation=0, session_id='synthetic-session-a', connection_epoch=1,
                          seq=round(stamp*10000), result=result)
            packet.update(packet_changes)
            self.engine.share.pending = packet
            self.engine._poll_remote_vehicle(stamp, self.engine.generation)
        else:
            self.frame = SimpleNamespace(timestamp=stamp, source='synthetic-local',
                                         generation=self.engine.generation)
            self.engine.state['source'] = self.frame.source
            self.engine.feedback_policy.observe_b(set(), 0, stamp, self.frame.source, self.engine.generation)
            self.engine.feedback_engine.observe_b(set(), stamp, stamp)
            self.engine._publish_vehicle(result, self.frame)
        self.engine._sync_feedback(stamp)
        return self.view()

    def sync(self, stamp, renew=False):
        self.clock = stamp
        self.engine._sync_feedback(stamp, renew=renew)
        return self.view()

    def baseline(self, component, ratio=.9, start=100.):
        for offset in (0., .2, .4): self.feed(start+offset, {component: ratio})

    def begins(self): return [call for call in self.app.calls if call[0] == 'begin']

    def view(self):
        state = self.engine.state
        active = state['feedback'].get('active', False)
        return dict(timestamp=self.clock, event=state['feedback'].get('event') if active else None,
                    strength=state['feedback'].get('strength') if active else None,
                    waveform=state['feedback'].get('waveform') if active else None,
                    component=state['vehicle'].get('feedback_component') if active else None,
                    components={key: {name: part.get(name) for name in
                               ('ratio', 'baseline', 'baseline_ready', 'low', 'eligible')}
                               for key, part in state['vehicle']['components'].items()},
                    begin_count=len(self.begins()),
                    cancel_count=sum(call[0] == 'cancel' for call in self.app.calls))


class MemorySocket:
    """In-memory WebSocket interface for the real driver's protocol handler."""
    def __init__(self, service, version=PROTOCOL_VERSION):
        self.service = service; self.version = version; self.sent = []; self.closed = None
    async def recv(self):
        return json.dumps(dict(type='hello', protocol_version=self.version,
                               pair_code=self.service.pairing_info()['pair_code']))
    async def send(self, payload): self.sent.append(json.loads(payload))
    async def close(self, code=1000): self.closed = code
    def __aiter__(self): return self.requests()
    async def requests(self):
        welcome = self.sent[0]
        yield json.dumps(dict(type='snapshot', protocol_version=PROTOCOL_VERSION,
                              token=welcome['token']))


def wire_snapshot(result, stamp=100., generation=0, source='synthetic-driver'):
    """Real publish + clean + protocol handler, without opening a socket."""
    cfg = feedback_config(); cfg.update(vehicle_role='driver')
    cfg['vehicle_share']['enabled'] = True
    service = SharedVehicleService(cfg)
    with patch('squad_v2.vehicle_share.time.monotonic', lambda: stamp):
        service.publish(result, stamp, source, generation)
        ws = MemorySocket(service)
        asyncio.run(service._handler(ws))
    return ws.sent[-1], service


class MemoryClientConnection:
    """Socket replacement only; the real receiver parses/validates each message."""
    def __init__(self, service, messages):
        self.service = service; self.messages = copy.deepcopy(messages); self.sent = []
        self.welcomed = False
    async def __aenter__(self): return self
    async def __aexit__(self, *args): return False
    async def send(self, payload): self.sent.append(json.loads(payload))
    async def recv(self):
        if not self.welcomed:
            self.welcomed = True
            return json.dumps(dict(type='welcome', protocol_version=PROTOCOL_VERSION,
                                   token='synthetic-token', session=self.messages[0]['session']))
        message = self.messages.pop(0)
        if not self.messages: self.service._running = False
        return json.dumps(message, allow_nan=False)


def wire_receive(messages, stamp=100.):
    """Real receiver _client and poll, using memory messages and no socket."""
    cfg = feedback_config(True); cfg['vehicle_share']['peer_address'] = 'synthetic-driver'
    service = SharedVehicleService(cfg); service._running = True
    connection = MemoryClientConnection(service, messages)
    async def no_wait(*args): pass
    with patch('squad_v2.vehicle_share.connect', lambda *args, **kwargs: connection), \
         patch('squad_v2.vehicle_share.time.monotonic', lambda: stamp), \
         patch('squad_v2.vehicle_share.asyncio.sleep', no_wait):
        asyncio.run(service._client())
        packet = service.poll(stamp)
    return packet, service


def run_replay():
    records = []
    for receiver in (False, True):
        for component in COMPONENTS:
            with EngineReplay(receiver=receiver) as replay:
                def record(phase):
                    records.append(dict(mode='receiver' if receiver else 'local',
                                        test_component=component, phase=phase, **replay.view()))
                replay.feed(100., {component: .9}); record('first_reading_no_history')
                replay.feed(100.2, {component: .9}); replay.feed(100.4, {component: .9})
                record('baseline_no_damage')
                replay.feed(100.6, {component: .8}); record('single_drop_unconfirmed')
                replay.feed(100.8, {component: .8}); record('confirmed_drop_pending')
                replay.feed(101.2, {component: .8}); record('confirmed_drop_feedback')
                replay.feed(101.8, {component: .8}); replay.feed(102.01, {component: .8})
                record('damage_expired')
                for offset in range(6): replay.feed(102.2+offset*.2, {component: .29})
                record('low_entry')
                replay.feed(103.61, {component: .29}); record('continuous_low')
                for stamp in (103.8, 104., 104.4): replay.feed(stamp, {component: .2})
                record('low_worsening')
                replay.feed(105., {component: .2}); replay.feed(105.21, {component: .2})
                for offset in range(6): replay.feed(105.4+offset*.2, {component: .4})
                record('repair_recovered')
                replay.feed(106.6, {component: .4}, {component: dict(readable=False,
                            feedback_eligible=False, ratio=None)})
                record('unreadable_invalidates')
            with EngineReplay(receiver=receiver) as replay:
                for offset in range(6): replay.feed(100.+offset*.2, {component: 0.})
                records.append(dict(mode='receiver' if receiver else 'local',
                                    test_component=component, phase='initial_zero_only_continuous_low',
                                    **replay.view()))
    protocol = []
    for component in COMPONENTS:
        for state, fields in (('zero', {}), ('unreadable_null', dict(readable=False,
                              feedback_eligible=False, ratio=None)),
                              ('absent_null', dict(present=False, readable=False,
                              feedback_eligible=False, ratio=None))):
            message, _ = wire_snapshot(observation({component: 0.}, {component: fields}))
            packet, _ = wire_receive([message])
            protocol.append(dict(component=component, state=state, valid=message['valid'],
                                 receiver_accepted=packet is not None,
                                 part=packet['result']['components'][component] if packet else None))
    return dict(evidence_kind='synthetic_explicit_values',
                boundary='Not real dynamic detection, game, APP, host, hardware, or network acceptance.',
                runtime_classes=['VehicleState', 'Engine', 'FeedbackPolicy', 'SharedVehicleService'],
                components=list(COMPONENTS), records=records, protocol_records=protocol)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path,
                        default=EXPERIMENT/'reports'/'module_feedback_replay.json')
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to(EXPERIMENT / 'reports') or not output.name.startswith('module_'):
        parser.error('output must be a module_* report inside this experiment/reports')
    output.parent.mkdir(parents=True, exist_ok=True)
    data = run_replay()
    output.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')
    print(json.dumps(dict(report=str(output), records=len(data['records']),
                          protocol_records=len(data['protocol_records'])), ensure_ascii=False))


if __name__ == '__main__': main()
