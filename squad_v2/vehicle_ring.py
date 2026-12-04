"""Fixed native-pixel ring geometry, without state or temporal filtering.

The caller must recognize the slot icon in the supported 1920x1080 HUD first.
The two left slots have centre (x-.5, y-1); the right slots (x+.5, y-1).
Pass center_offset_x=.5 for engine/mobility, including after HUD translation.
Geometry is never refitted from a damaged/partial ring. An endpoint is the
brightness midpoint on the annulus, clockwise from bottom: bottom=0, left=90,
top=180, right=270, bottom=360. Visible arc fraction is not game HP.
"""
from functools import lru_cache
import math

import cv2
import numpy as np

ANGLE_STEP_DEGREES = .5
NATIVE_RADIUS_PX = 21.54
CENTER_OFFSET_Y = -1.
_RADII = (20.8, 21.2, 21.6, 22., 22.4)
_ANGLES = np.arange(0., 360., ANGLE_STEP_DEGREES)
_WEIGHTS = np.exp(-.5 * (np.arange(-6, 7) / 1.8) ** 2)
_WEIGHTS /= _WEIGHTS.sum()


@lru_cache(maxsize=4)
def _maps(center_offset_x, radii=_RADII):
    theta = np.deg2rad(_ANGLES + 90.)
    rr = np.asarray(radii, np.float32)
    xx = 26. + center_offset_x + np.cos(theta[:, None]) * rr
    yy = 26. + CENTER_OFFSET_Y + np.sin(theta[:, None]) * rr
    return xx.astype(np.float32), yy.astype(np.float32)


def _longest_gap(mask):
    if not mask.any():
        return len(mask)
    length = longest = 0
    for supported in np.r_[mask, mask]:
        length = 0 if supported else length + 1
        longest = max(longest, length)
    return min(longest, len(mask))


def _sample(frame, x, y, radius_scale, center_offset_x):
    if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8
            or frame.shape != (1080, 1920, 3)):
        return None, 'ring requires native 1920x1080 uint8 BGR image'
    try:
        if (not math.isfinite(float(radius_scale))
                or abs(float(radius_scale) - 1.) > 1e-4):
            return None, 'ring scale has not been validated'
        center_offset_x = float(center_offset_x)
        if center_offset_x not in (-.5, .5):
            return None, 'ring horizontal centre offset has not been validated'
        if not math.isfinite(float(x)) or not math.isfinite(float(y)):
            return None, 'invalid ring position'
        x, y = int(round(x)), int(round(y))
    except (TypeError, ValueError, OverflowError):
        return None, 'invalid ring geometry'
    if x-26 < 0 or y-26 < 0 or x+27 > frame.shape[1] or y+27 > frame.shape[0]:
        return None, 'ring ROI outside frame'
    patch = frame[y-26:y+27, x-26:x+27]
    xx, yy = _maps(float(center_offset_x))
    # Interpolating wrapped HSV hue creates spurious colours at red 0/179.
    sampled = cv2.remap(patch, xx, yy, cv2.INTER_LINEAR)
    hsv = cv2.cvtColor(sampled, cv2.COLOR_BGR2HSV)
    signal = hsv[:, :, 2].max(axis=1).astype(np.float32)
    smooth = np.convolve(np.r_[signal[-6:], signal, signal[:6]], _WEIGHTS, mode='valid')
    sx, sy = _maps(float(center_offset_x), (17.5, 18., 24.5, 25.))
    surrounding = cv2.remap(patch, sx, sy, cv2.INTER_LINEAR).max(axis=2).astype(np.float32)
    prominence = signal - np.maximum(surrounding[:, :2].mean(axis=1), surrounding[:, 2:].mean(axis=1))
    return {'patch': patch, 'hsv': hsv, 'sampled': sampled, 'signal': signal,
            'smooth': smooth, 'prominence': prominence, 'x': x, 'y': y,
            'center_offset_x': center_offset_x}, None


def diagnostic_profile(frame, x, y=933, radius_scale=1., center_offset_x=-.5):
    """JSON samples for offline inspection, not an independent reference."""
    data, reason = _sample(frame, x, y, radius_scale, center_offset_x)
    if data is None:
        return {'valid': False, 'reason': reason}
    return {'valid': True, 'angle_degrees': _ANGLES.tolist(),
            'native_bgr_samples': data['sampled'].tolist(),
            'brightness': data['signal'].tolist(),
            'spatially_filtered_brightness': data['smooth'].tolist(),
            'radial_prominence': data['prominence'].tolist(),
            'center_xy': [data['x'] + data['center_offset_x'], data['y'] + CENTER_OFFSET_Y],
            'radii_px': list(_RADII), 'angle_step_degrees': ANGLE_STEP_DEGREES}


def read_ring(frame, x, y=933, radius_scale=1., qualified=False, center_offset_x=-.5):
    """Read one recognized native slot; feedback qualification defaults false."""
    evidence = {}

    def result(state, reason, degrees=None):
        readable = degrees is not None
        point = None
        if readable:
            theta = math.radians(degrees + 90.)
            point = [round(data['x'] + data['center_offset_x'] + NATIVE_RADIUS_PX * math.cos(theta), 3),
                     round(data['y'] + CENTER_OFFSET_Y + NATIVE_RADIUS_PX * math.sin(theta), 3)]
        return {'readable': readable, 'ratio': round(degrees / 360., 5) if readable else None,
                'feedback_eligible': bool(qualified) if readable else False,
                'reason': reason, 'endpoint_degrees': round(degrees, 3) if readable else None,
                'endpoint_xy': point, 'visual_state': state, 'ring_evidence': dict(evidence)}

    data, reason = _sample(frame, x, y, radius_scale, center_offset_x)
    if data is None:
        return result('unreadable', reason)
    hsv, smooth = data['hsv'], data['smooth']
    hue, saturation, value = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    warm = ((hue < 32) | (hue > 170)) & (saturation > 90)
    bright = ((value >= 155) & (saturation < 90)) | ((value >= 110) & warm)
    angular_bright = bright.any(axis=1)
    # Black occlusion is not an unfilled arc or true zero.
    supported = data['signal'] >= 12
    gap = _longest_gap(supported) * ANGLE_STEP_DEGREES
    evidence.update(center_xy=[data['x'] + data['center_offset_x'], data['y'] + CENTER_OFFSET_Y],
                    radius_px=NATIVE_RADIUS_PX, start_degrees=0., full_end_degrees=360.,
                    supported_fraction=round(float(supported.mean()), 5),
                    longest_unsupported_degrees=round(gap, 3),
                    bright_fraction=round(float(angular_bright.mean()), 5))
    if supported.mean() < .97 or gap > 6.:
        return result('unreadable', 'ring coverage is missing or black-occluded')
    if angular_bright.mean() >= .995:
        prominence_fraction = float((data['prominence'] > 25.).mean())
        evidence['prominent_fraction'] = round(prominence_fraction, 5)
        if prominence_fraction < .65:
            return result('unreadable', 'bright patch lacks a distinct circular ring')
        return result('full', 'complete visible bright circular ring', 360.)

    center = cv2.cvtColor(data['patch'][15:38, 14:39], cv2.COLOR_BGR2HSV)
    red_center = (((center[:, :, 0] < 12) | (center[:, :, 0] > 170))
                  & (center[:, :, 1] > 130) & (center[:, :, 2] > 120))
    base_red = (((hue < 18) | (hue > 170)) & (saturation > 65)
                & (value > 12) & (value < 110))
    evidence['red_base_fraction'] = round(float(base_red.any(axis=1).mean()), 5)
    bright_start = bool(angular_bright[:16].any() or angular_bright[-16:].any())
    evidence['bright_fixed_start'] = bright_start
    if (angular_bright.mean() < .015 and not bright_start and red_center.mean() >= .08
            and base_red.any(axis=1).mean() >= .65):
        return result('empty', 'recognized red icon and visible dark red empty-ring base', 0.)
    # Symmetric outer percentiles also retain short nonzero arcs and small
    # unfilled gaps near full; a 5th percentile erases gaps below 18 degrees.
    low, high = float(np.percentile(smooth, 1)), float(np.percentile(smooth, 99))
    evidence.update(low_plateau=round(low, 4), high_plateau=round(high, 4))
    if high < 110 or high-low < 45:
        return result('unreadable', 'ring fill/background contrast insufficient')
    threshold = (low+high)/2.
    evidence['endpoint_threshold'] = round(threshold, 4)
    active = smooth >= threshold
    seeds = np.flatnonzero(active[4:40])
    if not len(seeds) or seeds[0] > 8:
        return result('unreadable', 'fixed ring start is not visible')
    i = 4 + int(seeds[0])
    while i < len(active) and active[i]:
        i += 1
    if i >= len(active) or i < 6:
        return result('unreadable', 'moving ring endpoint is not clear')
    # The fixed-start cap may reach across 360, but no other islands/holes.
    if active[min(i+9, len(active)):716].any():
        return result('unreadable', 'disconnected bright ring islands or internal gaps')
    prominence_fraction = float((data['prominence'][4:i] > 25.).mean())
    evidence['prominent_fraction'] = round(prominence_fraction, 5)
    if prominence_fraction < .65:
        return result('unreadable', 'filled arc lacks radial ring contrast')
    a, b = float(smooth[i-1]), float(smooth[i])
    frac = float(np.clip((a-threshold)/(a-b), 0., 1.)) if a != b else 0.
    degrees = (i-1+frac) * ANGLE_STEP_DEGREES
    evidence['endpoint_bracket_degrees'] = [(i-1)*ANGLE_STEP_DEGREES, i*ANGLE_STEP_DEGREES]
    return result('partial', 'visible fixed-geometry ring endpoint; accuracy qualification is separate', degrees)
