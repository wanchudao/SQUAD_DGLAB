"""Adapt the frozen E5 inference result to the application's observer contract."""

import json
import time

import numpy as np

from .frozen_observer import FrozenObserver


class EnhancedObserver:
    def __init__(self, config_path, adapter_index, threshold):
        from .win32 import adapters

        choices = [adapter for adapter in adapters() if not adapter['software']]
        if adapter_index < 0:
            chosen = max((adapter for adapter in choices if adapter['vram'] > 0),
                         key=lambda adapter: adapter['vram'], default=None)
        else:
            chosen = next((adapter for adapter in choices if adapter['index'] == adapter_index), None)
        if chosen is None:
            raise RuntimeError('雷霆模型所选显卡不可用，请检查驱动或手动选择显卡')
        self.device = chosen['name']

        config = json.loads(config_path.read_bytes())
        runtime = dict(config['runtime'], adapter_index=chosen['index'])
        if runtime['threshold'] != threshold:
            raise ValueError('增强模型阈值与冻结值不一致')
        if runtime['backend'] != 'directml' or runtime['strict_placement'] is not True:
            raise ValueError('增强模型需要完整的 DirectML GPU 推理')
        self.observer = FrozenObserver(config_path.parent / config['model'], **runtime)
        self.observer.predict(np.zeros((360, 640, 3), dtype=np.uint8))

    def run(self, frame):
        started = time.perf_counter()
        prediction = self.observer.predict(frame)
        state = 'present' if prediction['alarm'] else 'absent'
        return dict(state=state, raw_state=state, score=prediction['score'],
                    excluded_fixed_seat=False, reason='score_threshold',
                    latency_ms=(time.perf_counter() - started) * 1000,
                    device=self.device, model_ready=True)
