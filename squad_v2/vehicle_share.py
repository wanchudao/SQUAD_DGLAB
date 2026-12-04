"""Independent opt-in driver observation transport. No feedback commands cross this channel."""
from __future__ import annotations
import asyncio
import copy
import hmac
import json
import logging
import math
import secrets
import threading
import time

from websockets.asyncio.server import serve
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

PROTOCOL_VERSION = 2
_PROTOCOL_MISMATCH = 4406
_PAIR_CODE_REJECTED = 4401
_PEER_BUSY = 4409
_HANDSHAKE_ERRORS = {
    1008: 'handshake_rejected',
    _PROTOCOL_MISMATCH: 'protocol_mismatch',
    _PAIR_CODE_REJECTED: 'pair_code_rejected',
    _PEER_BUSY: 'peer_busy',
}


class _HandshakeError(ValueError):
    pass

_NAMES = ('hull', 'ammo', 'turret', 'engine', 'mobility')

def _clean(result):
    if not isinstance(result, dict) or result.get('hud_valid') is not True:
        return None
    parts = result.get('components')
    if not isinstance(parts, dict) or set(parts) != set(_NAMES): return None
    out = {}
    for name in _NAMES:
        part = parts[name]
        if not isinstance(part, dict): return None
        if any(type(part.get(k)) is not bool for k in ('present','readable','feedback_eligible')): return None
        p, r, f = (part[k] for k in ('present','readable','feedback_eligible'))
        ratio = part.get('ratio')
        if r:
            if not p or isinstance(ratio, bool) or not isinstance(ratio, (int,float)) or not math.isfinite(ratio) or not 0 <= ratio <= 1: return None
        elif ratio is not None or f: return None
        if f and not (p and r): return None
        out[name] = {'present':p, 'readable':r, 'feedback_eligible':f, 'ratio':ratio,
                     'kind':part.get('kind') if isinstance(part.get('kind'), str) else None,
                     'reason':part.get('reason') if isinstance(part.get('reason'), str) else ''}
    return {'hud_valid':True, 'components':out}

class SharedVehicleService:
    def __init__(self, cfg):
        self.cfg = copy.deepcopy(cfg)
        self.role = cfg.get('vehicle_role', 'local')
        self.share = cfg.get('vehicle_share', {})
        self._lock = threading.RLock()
        self._thread = self._loop = self._server = self._socket = None
        self._running = self._connected = False
        self._pair = secrets.token_urlsafe(24)
        self._session = secrets.token_urlsafe(24)
        self._token = None
        self._generation = 0
        self._seq = 0
        self._source = None
        self._source_generation = -1
        self._frame_timestamp = -1.0
        self._received_timestamp = None
        self._remote_generation = None
        self._last_seq = -1
        self._connection_epoch = 0
        self._peer_connected_at = None
        self._latest = self._pending = None
        self._invalid_pending = False
        self.on_remote_invalidation = None
        self._error = ''

    def start(self):
        with self._lock:
            if self._running or not self.share.get('enabled') or self.role not in ('driver','gunner'): return
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError('共享线程仍在退出，请稍后重试')
            self._running = True
            self._error = ''
            self._thread = threading.Thread(target=self._run, name='vehicle-share', daemon=True)
            self._thread.start()

    def _run(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        with self._lock: self._loop = loop
        try: loop.run_until_complete(self._main())
        except Exception as exc:
            with self._lock: self._error = type(exc).__name__
        finally:
            with self._lock:
                self._pending = None; self._connected = False; self._running = False; self._loop = None
            loop.close()

    async def _main(self):
        if self.role == 'driver':
            async with serve(self._handler, '0.0.0.0', int(self.share['port']), max_size=16384, max_queue=1, close_timeout=.5, ping_interval=10) as server:
                self._server = server
                while self._running: await asyncio.sleep(.05)
        else:
            while self._running:
                try: await self._client()
                except Exception as exc:
                    with self._lock:
                        self._error = str(exc) if isinstance(exc, _HandshakeError) else type(exc).__name__
                finally:
                    self._mark_remote_disconnected()
                    with self._lock:
                        self._socket = None
                if self._running: await asyncio.sleep(.5)

    async def _handler(self, ws):
        with self._lock:
            if self._socket is not None: busy = True
            else: self._socket = ws; busy = False
        if busy:
            await ws.close(code=_PEER_BUSY)
            return
        try:
            hello = json.loads(await asyncio.wait_for(ws.recv(), 3))
            with self._lock: code = self._pair; session = self._session
            if not isinstance(hello, dict) or hello.get('type') != 'hello':
                await ws.close(code=1008)
                return
            version, pair_code = hello.get('protocol_version'), hello.get('pair_code')
            if type(version) is not int or version != PROTOCOL_VERSION:
                await self._reject_handshake(ws, _PROTOCOL_MISMATCH)
                return
            if not isinstance(pair_code, str) or not hmac.compare_digest(pair_code.encode(), code.encode()):
                await self._reject_handshake(ws, _PAIR_CODE_REJECTED)
                return
            token = secrets.token_urlsafe(32)
            connected_at = time.monotonic()
            with self._lock:
                self._connected = True
                self._token = token
                self._peer_connected_at = connected_at
                self._error = ''
            await ws.send(json.dumps({'type':'welcome','protocol_version':PROTOCOL_VERSION,'token':token,'session':session}))
            async for raw in ws:
                req = json.loads(raw)
                if not isinstance(req,dict) or req.get('type') != 'snapshot' or type(req.get('protocol_version')) is not int or req['protocol_version'] != PROTOCOL_VERSION or not isinstance(req.get('token'),str) or not hmac.compare_digest(req['token'],token): break
                with self._lock:
                    latest = copy.deepcopy(self._latest); seq = self._seq; generation = self._generation
                    current_session = self._session
                if current_session != session: break
                age = time.monotonic() - latest['timestamp'] if latest else None
                valid = latest is not None and latest['timestamp'] >= connected_at and 0 <= age <= 1
                msg = {'type':'snapshot','protocol_version':PROTOCOL_VERSION,'session':session,'seq':seq,'generation':generation,'valid':valid}
                if valid: msg.update(result=latest['result'], source=latest['source'], source_age=age)
                await ws.send(json.dumps(msg, allow_nan=False))
        except Exception: pass
        finally:
            with self._lock:
                if self._socket is ws:
                    self._socket = self._token = self._peer_connected_at = None
                    self._connected = False

    async def _reject_handshake(self, ws, code):
        with self._lock:
            self._error = _HANDSHAKE_ERRORS[code]
        await ws.close(code=code)

    async def _client(self):
        address = self.share.get('peer_address','').strip()
        if not address: await asyncio.sleep(.5); return
        if '://' not in address: address = 'ws://' + address
        from urllib.parse import urlsplit
        u = urlsplit(address)
        if u.scheme != 'ws' or not u.hostname or u.username or u.password or u.path not in ('','/') or u.query or u.fragment: raise ValueError('Invalid peer address')
        host = '[' + u.hostname + ']' if ':' in u.hostname else u.hostname
        uri = 'ws://' + host + ':' + str(u.port or int(self.share['port']))
        async with connect(uri, max_size=16384, max_queue=1, close_timeout=.5, open_timeout=3, ping_interval=10) as ws:
            with self._lock: self._socket = ws
            try:
                await ws.send(json.dumps({'type':'hello','protocol_version':PROTOCOL_VERSION,'pair_code':self.share.get('pair_code','')}))
                welcome = json.loads(await asyncio.wait_for(ws.recv(), 3))
            except ConnectionClosed as exc:
                rejection = _HANDSHAKE_ERRORS.get(exc.rcvd.code) if exc.rcvd else None
                if rejection:
                    raise _HandshakeError(rejection) from exc
                raise
            if not isinstance(welcome, dict) or welcome.get('type') != 'welcome':
                raise ValueError('Invalid welcome')
            version = welcome.get('protocol_version')
            if type(version) is not int or version != PROTOCOL_VERSION:
                raise _HandshakeError('protocol_mismatch')
            if not isinstance(welcome.get('token'), str) or not isinstance(welcome.get('session'), str):
                raise ValueError('Invalid welcome')
            token, session = welcome['token'], welcome['session']
            with self._lock:
                self._connected = True; self._last_seq = -1; self._pending = None; self._error = ''
                self._invalid_pending = False
                self._received_timestamp = None
                self._connection_epoch += 1
                connection_epoch = self._connection_epoch
            try:
                await self._receive_snapshots(ws, token, session, connection_epoch)
            except Exception:
                # Clear a timed-out or otherwise failed observation before waiting for
                # the connection context to finish the WebSocket close handshake.
                self._mark_remote_disconnected()
                raise

    async def _receive_snapshots(self, ws, token, session, connection_epoch):
        while self._running:
            started = time.monotonic()
            await ws.send(json.dumps({'type':'snapshot','protocol_version':PROTOCOL_VERSION,'token':token}))
            msg = json.loads(await asyncio.wait_for(ws.recv(),1))
            received = time.monotonic()
            if not isinstance(msg,dict) or msg.get('type') != 'snapshot' or type(msg.get('protocol_version')) is not int or msg['protocol_version'] != PROTOCOL_VERSION or msg.get('session') != session: raise ValueError('Invalid snapshot')
            seq, generation = msg.get('seq'), msg.get('generation')
            if type(seq) is not int or seq < 0 or type(generation) is not int or generation < 0 or type(msg.get('valid')) is not bool: raise ValueError('Invalid snapshot')
            invalidated = False
            with self._lock:
                if not msg['valid'] and seq >= self._last_seq:
                    invalidated = self._discard_received_snapshot()
                    self._last_seq = max(self._last_seq, seq)
                elif msg['valid'] and seq > self._last_seq:
                    self._last_seq = seq
                    age = msg.get('source_age'); source = msg.get('source'); result = _clean(msg.get('result'))
                    if isinstance(age,bool) or not isinstance(age,(int,float)) or not math.isfinite(age) or age < 0 or not isinstance(source,str) or result is None or age + received - started > 1:
                        invalidated = self._discard_received_snapshot()
                    else:
                        if generation != self._remote_generation:
                            invalidated = self._discard_received_snapshot()
                        self._remote_generation = generation
                        self._received_timestamp = started-age
                        self._pending = {'result':result,'source':source,'generation':generation,
                                         'session_id':session,'connection_epoch':connection_epoch,
                                         'timestamp':started-age,'valid_until':started+1-age}
            if invalidated:
                self._notify_remote_invalidation()
            await asyncio.sleep(max(0,.2-(time.monotonic()-started)))

    def _mark_remote_disconnected(self):
        with self._lock:
            disconnected = self._connected
            self._connected = False
            self._pending = self._received_timestamp = None
        if disconnected:
            self._notify_remote_invalidation()

    def _discard_received_snapshot(self):
        # Keep the invalidation ahead of any new snapshot until the engine sees it.
        invalidated = self._received_timestamp is not None
        if invalidated:
            self._invalid_pending = True
        self._received_timestamp = self._pending = None
        return invalidated

    def _notify_remote_invalidation(self):
        callback = self.on_remote_invalidation
        if callback is not None:
            try:
                callback()
            except Exception:
                logging.exception('Remote vehicle invalidation callback failed')

    def publish(self, result, frame_timestamp, source, generation):
        clean = _clean(result)
        now = time.monotonic()
        if (isinstance(frame_timestamp,bool) or not isinstance(frame_timestamp,(int,float))
                or not math.isfinite(frame_timestamp) or not 0 <= now-frame_timestamp <= 1
                or not isinstance(source,str) or type(generation) is not int or generation < 0):
            return
        reset = False
        with self._lock:
            if generation < self._source_generation: return
            if generation == self._source_generation and source and self._source is not None and source != self._source:
                return
            if frame_timestamp <= self._frame_timestamp: return
            if source and self._source is not None and generation > self._source_generation:
                self._generation += 1; self._latest = None; reset = True
            if clean is None and self._latest is not None:
                # Even if the HUD returns between requests, the receiver must rebaseline.
                self._generation += 1
            if source:
                self._source = source; self._source_generation = generation
            self._frame_timestamp = frame_timestamp
            self._seq += 1
            self._latest = {'result':clean,'timestamp':frame_timestamp,'source':source} if clean else None
        if reset: self._close_peer()

    def _close_peer(self):
        with self._lock: loop, ws = self._loop, self._socket
        if loop and ws:
            try: asyncio.run_coroutine_threadsafe(ws.close(code=1000),loop)
            except RuntimeError: pass

    def reset_vehicle(self):
        with self._lock:
            self._generation += 1; self._seq += 1; self._latest = self._pending = None
            self._source = None; self._source_generation = -1; self._frame_timestamp = -1.0; self._received_timestamp = None
            self._pair = secrets.token_urlsafe(24); self._session = secrets.token_urlsafe(24)
        self._close_peer()

    def poll(self, now):
        with self._lock:
            if self._connected and self._invalid_pending:
                self._invalid_pending = False
                return {'valid': False}
            obs, self._pending = self._pending, None
            return copy.deepcopy(obs) if obs and now <= obs['valid_until'] and self._connected else None

    def status(self):
        with self._lock:
            timestamp = self._received_timestamp
            if self.role == 'driver' and self._latest and self._peer_connected_at is not None:
                latest_timestamp = self._latest['timestamp']
                if latest_timestamp >= self._peer_connected_at:
                    timestamp = latest_timestamp
            age = max(0., time.monotonic()-timestamp) if timestamp is not None and self._connected else None
            return {'running':self._running,'connected':self._connected,'role':self.role,'error':self._error,
                    'data_age':age,'invalidating':self._invalid_pending,'connection_epoch':self._connection_epoch,
                    'seq':self._seq if self.role == 'driver' else self._last_seq,
                    'generation':self._generation if self.role == 'driver' else self._remote_generation,
                    'vehicle_session':self._generation if self.role == 'driver' else self._remote_generation}

    def pairing_info(self):
        with self._lock: return {'pair_code':self._pair, 'port':self.share.get('port',8766)} if self.role == 'driver' else None

    def stop(self):
        with self._lock:
            self._running = False; self._pending = self._latest = None
            thread = self._thread
        self._close_peer()
        if thread and thread is not threading.current_thread(): thread.join(timeout=4)

    def close(self): self.stop()
