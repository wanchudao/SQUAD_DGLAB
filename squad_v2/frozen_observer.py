"""Single-frame FP32 observer, with the same model input and decision as the freeze."""

from hashlib import file_digest
import json
import math
from pathlib import Path
from threading import Lock

import cv2
import numpy as np


INPUT = (1, 3, 360, 640)
MEAN = np.asarray((0.485, 0.456, 0.406), dtype=np.float32)
STD = np.asarray((0.229, 0.224, 0.225), dtype=np.float32)


def sha256(path):
    with Path(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def validate_frame(frame):
    if not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[2] != 3 or not frame.size:
        raise ValueError("expected a nonempty uint8 BGR frame")


def prepare_reference(frame):
    """Resize the entire capture, then apply the original RGB ImageNet transform."""
    validate_frame(frame)
    small = frame if frame.shape[:2] == (360, 640) else cv2.resize(frame, (640, 360), interpolation=cv2.INTER_LINEAR)
    rgb = small[:, :, ::-1].astype(np.float32) / 255.0
    return np.ascontiguousarray(((rgb - MEAN) / STD).transpose(2, 0, 1)[None])


class ReusablePreprocessor:
    """Reuse BGR and NCHW buffers. The returned array is overwritten on the next call."""

    def __init__(self):
        samples = np.arange(256, dtype=np.float32)[:, None] / 255.0
        lookup = (samples - MEAN[None, :]) / STD[None, :]
        self.lut = np.ascontiguousarray(lookup[:, ::-1][:, None, :])
        self.resized = np.empty((360, 640, 3), dtype=np.uint8)
        self.normalized = np.empty((360, 640, 3), dtype=np.float32)
        self.tensor = np.empty(INPUT, dtype=np.float32)
        self.planes = tuple(self.tensor[0])

    def __call__(self, frame):
        validate_frame(frame)
        if frame.shape[:2] != (360, 640):
            frame = cv2.resize(frame, (640, 360), dst=self.resized, interpolation=cv2.INTER_LINEAR)
        cv2.LUT(frame, self.lut, dst=self.normalized)
        cv2.mixChannels([self.normalized], self.planes, (2, 0, 1, 1, 0, 2))
        return self.tensor


def probability(logit):
    if not math.isfinite(logit):
        raise ValueError("model returned a nonfinite logit")
    if logit >= 0:
        return 1.0 / (1.0 + math.exp(-logit))
    value = math.exp(logit)
    return value / (1.0 + value)


def open_onnx(path, backend, adapter_index=0, cpu_threads=2, strict_placement=False, profile_prefix=None):
    import onnxruntime as ort

    if backend not in ("directml", "cpu") or cpu_threads < 1 or adapter_index < 0:
        raise ValueError("unsupported backend or adapter settings")
    directml = backend == "directml"
    cpu = "CPUExecutionProvider"
    provider = "DmlExecutionProvider" if directml else cpu
    if provider not in ort.get_available_providers():
        raise RuntimeError(f"{provider} unavailable")
    options = ort.SessionOptions()
    options.enable_mem_pattern = not directml
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.intra_op_num_threads = cpu_threads
    options.inter_op_num_threads = 1
    if profile_prefix is not None:
        options.enable_profiling = True
        options.profile_file_prefix = str(profile_prefix)
    providers = [provider]
    if directml:
        providers = [(provider, {"device_id": adapter_index})]
        if strict_placement:
            options.add_session_config_entry("session.disable_cpu_ep_fallback", "1")
        else:
            providers.append(cpu)
    session = ort.InferenceSession(str(path), options, providers=providers)
    session.disable_fallback()
    if session.get_providers()[0] != provider:
        raise RuntimeError(f"{provider} did not initialize")
    if len(session.get_inputs()) != 1 or len(session.get_outputs()) != 1:
        raise ValueError("unexpected observer graph inputs or outputs")
    inp, = session.get_inputs()
    out, = session.get_outputs()
    if tuple(inp.shape) != INPUT or inp.type != "tensor(float)" or tuple(out.shape) != (1, 1) or out.type != "tensor(float)":
        raise ValueError("observer must accept one FP32 RGB image and return one FP32 logit")
    return session


class FrozenObserver:
    """A small batch-1 inference adapter without a Torch dependency."""

    def __init__(self, model, *, sha256_expected, threshold, backend, adapter_index=0, cpu_threads=2,
                 strict_placement=True, preparation="lut", profile_prefix=None):
        model = Path(model).resolve(strict=True)
        if sha256(model) != sha256_expected or not 0 < threshold < 1:
            raise ValueError("model or cutoff does not match the frozen settings")
        if preparation not in ("lut", "reference"):
            raise ValueError("unknown preprocessing implementation")
        self.threshold = threshold
        self.prepare = ReusablePreprocessor() if preparation == "lut" else prepare_reference
        self.session = open_onnx(model, backend, adapter_index, cpu_threads, strict_placement, profile_prefix)
        self.name = self.session.get_inputs()[0].name
        self.output = self.session.get_outputs()[0].name
        self._input = {self.name: None}
        self._output = [self.output]
        self._lock = Lock()

    @classmethod
    def from_config(cls, filename):
        path = Path(filename)
        config = json.loads(path.read_bytes())
        return cls(path.parent / config["model"], **config["runtime"])

    def predict(self, frame):
        with self._lock:
            self._input[self.name] = self.prepare(frame)
            raw, = self.session.run(self._output, self._input)
            logit = float(raw[0, 0])
        score = probability(logit)
        return {"logit": logit, "score": score, "alarm": score >= self.threshold}
