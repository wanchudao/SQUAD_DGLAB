"""Frame-level evidence that game overlays make event absence unobservable."""
from __future__ import annotations

import ctypes
from functools import lru_cache
import math

import cv2
import numpy as np

from .overlay_key_guard import KEY_NAME_TO_VK


def suppression_observation(result, threshold, occluded=False):
    """Use the frozen score cutoff; S00's UI uncertainty can be a valid negative."""
    if not isinstance(result, dict) or result.get('model_ready', True) is not True:
        return 'invalid'
    if result.get('state') not in ('present', 'absent', 'uncertain'):
        return 'invalid'
    score = result.get('score')
    if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1:
        return 'invalid'
    if result.get('excluded_fixed_seat') is True:
        return 'occluded'
    if score >= threshold and occluded in (False, None, 'tactical_map'):
        # The side map leaves the left half of the game visible. Preserve an
        # above-threshold frozen result from that remaining picture.
        return 'positive'
    return 'occluded' if occluded else 'negative'


def tactical_map_visible(pixels):
    """Recognize the side map's paired ticket and clock glyphs in its header."""
    if not isinstance(pixels, np.ndarray) or pixels.dtype != np.uint8 or pixels.ndim != 3:
        return False
    height, width, channels = pixels.shape
    if channels != 3 or width < 640 or height < 360 or abs(width / height - 16 / 9) > .005:
        return False

    # Crop before normalizing so the observation never resizes a full 4K frame.
    x0, x1 = round(1400 * width / 1920), round(1800 * width / 1920)
    y0, y1 = round(115 * height / 1080), round(165 * height / 1080)
    band = pixels[y0:y1, x0:x1]
    if band.shape[:2] != (50, 400):
        band = cv2.resize(band, (400, 50), interpolation=cv2.INTER_LINEAR)
    minimum = band.min(axis=2)
    white_cutoff = 185 if width < 1920 else 200  # Smaller input softens thin strokes after resizing.
    white = ((minimum >= white_cutoff) & (band.max(axis=2) - minimum <= 34)).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(white)

    candidates = [(label, int(x), int(y), int(w), int(h), int(area))
                  for label, (x, y, w, h, area) in enumerate(stats[1:], 1)
                  if 22 <= w <= 32 and 22 <= h <= 34 and 140 <= area <= 385]
    for label, x, y, w, h, area in candidates:
        if x < 195 or not 7 <= y <= 20 or area > 300:
            continue
        glyph = labels[y:y + h, x:x + w] == label
        center_x, center_y = w // 2, h // 2
        ring = (glyph[1:8, center_x - 3:center_x + 3].sum() >= 12
                and glyph[-5:, center_x - 4:center_x + 4].sum() >= 10
                and glyph[center_y:center_y + 5, :5].sum() >= 6
                and glyph[center_y:center_y + 5, -5:].sum() >= 6
                and glyph[center_y + 1:center_y + 8, center_x - 7:center_x + 2].sum() <= 12)
        if not ring:
            continue
        for ticket_label, tx, ty, tw, th, ticket_area in candidates:
            # The timer and other intervening header labels can change widths.
            if not 122 <= x - tx <= 220 or abs(y - ty) > 5 or ticket_area < 180:
                continue
            ticket_y, ticket_x = np.nonzero(labels[ty:ty + th, tx:tx + tw] == ticket_label)
            if np.corrcoef(ticket_x, ticket_y)[0, 1] <= -.33:
                return True
    return False


@lru_cache(maxsize=1)
def _key_query():
    query = ctypes.WinDLL('user32').GetAsyncKeyState
    query.argtypes = [ctypes.c_int]
    query.restype = ctypes.c_short
    return query


def _held_overlay(capture):
    target = getattr(capture, 'target', None)
    if not isinstance(target, dict) or not target.get('hwnd'):
        return None
    try:
        from . import win32

        if win32.foreground() != target['hwnd']:
            return None
        key = _key_query()
        if key(27) & 0x8000:
            return 'menu_key_held'
        if key(KEY_NAME_TO_VK['Tab']) & 0x8000:
            return 'tab_held'
        guard = getattr(capture, 'cfg', {}).get('overlay_key_guard', {})
        if any(key(KEY_NAME_TO_VK[name]) & 0x8000 for name in guard.get('keys', ())):
            return 'overlay_key_held'
    except (AttributeError, KeyError, OSError):
        return None
    return None


class HudObservation:
    """Read explicit capture metadata and conservative local overlay evidence."""

    def __init__(self, *, held_overlay=_held_overlay):
        self._held_overlay = held_overlay
        self.reset()

    def reset(self):
        self._frame = None
        self._reason = None

    def observe(self, frame, capture):
        if frame is self._frame:
            return self._reason
        overlay = getattr(frame, 'hud_overlay', None)
        if isinstance(overlay, str) and overlay:
            reason = overlay
        elif getattr(frame, 'hud_occluded', False) is True:
            reason = 'capture_overlay'
        else:
            reason = self._held_overlay(capture)
            if reason is None and tactical_map_visible(frame.pixels):
                reason = 'tactical_map'
        self._frame, self._reason = frame, reason
        return reason
