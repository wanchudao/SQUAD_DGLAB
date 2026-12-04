"""Validated UI-only preferences, kept apart from feedback configuration."""
from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
import tempfile
import threading


DEFAULTS = {
    "motion": "full", "preview": True, "mini": False, "logsVisible": False,
    "showThunderPrefix": True,
    "miniCorner": "top-right", "miniMonitor": 0, "miniOpacity": .9,
    "miniStyle": "full",
    "mainWidth": 1200, "mainHeight": 820, "logWidth": 900, "logHeight": 540,
}
_BOOL_KEYS = {"preview", "mini", "logsVisible", "showThunderPrefix"}
_CHOICES = {
    "motion": {"full", "reduced", "off"},
    "miniCorner": {"top-right", "top-left", "bottom-right", "bottom-left"},
    "miniStyle": {"full", "compact"},
}
_NUMBERS = {
    "miniMonitor": (0, 63, True), "miniOpacity": (.4, 1., False),
    "mainWidth": (640, 16384, True), "mainHeight": (480, 16384, True),
    "logWidth": (480, 16384, True), "logHeight": (320, 16384, True),
    "mainX": (-131072, 131072, True), "mainY": (-131072, 131072, True),
    "logX": (-131072, 131072, True), "logY": (-131072, 131072, True),
}
ALLOWED_KEYS = frozenset(_BOOL_KEYS | _CHOICES.keys() | _NUMBERS.keys())


def validate_preference(key: str, value):
    """Return a canonical value or reject a runtime/unknown setting."""
    if not isinstance(key, str) or key not in ALLOWED_KEYS:
        raise ValueError("不支持的界面偏好")
    if key in _BOOL_KEYS:
        if type(value) is not bool:
            raise ValueError(f"{key}必须为开关")
        return value
    if key in _CHOICES:
        if not isinstance(value, str) or value not in _CHOICES[key]:
            raise ValueError(f"{key}选项无效")
        return value
    low, high, integer = _NUMBERS[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key}必须为有效数字")
    if not low <= value <= high or not math.isfinite(value) or (integer and int(value) != value):
        raise ValueError(f"{key}超出界面允许范围")
    return int(value) if integer else float(value)


class UiPreferences:
    def __init__(self, path=None):
        if path is None:
            from .config import user_dir
            path = user_dir() / "ui_settings.json"
        self.path = Path(path)
        self._lock = threading.RLock()
        self._values = copy.deepcopy(DEFAULTS)
        self.load_error = ""
        self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError("界面偏好文件必须为对象")
        except FileNotFoundError:
            return
        except (OSError, ValueError, UnicodeError) as exc:
            # Do not rewrite a damaged source merely by starting the application.
            self.load_error = str(exc)
            return
        for key, value in data.items():
            try:
                self._values[key] = validate_preference(key, value)
            except ValueError:
                continue

    def snapshot(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._values)

    def update(self, key, value) -> dict:
        canonical = validate_preference(key, value)
        with self._lock:
            if self._values.get(key) == canonical:
                return self.snapshot()
            values = dict(self._values)
            values[key] = canonical
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp", dir=self.path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                    json.dump(values, stream, ensure_ascii=False, indent=2, allow_nan=False)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(name, self.path)
            finally:
                try:
                    os.unlink(name)
                except FileNotFoundError:
                    pass
            self._values = values
            return self.snapshot()
