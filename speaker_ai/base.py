"""Backend interface and Model_Parameters for the AI animated speaker."""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .progress import ProgressReporter

EXPRESSION_MIN, EXPRESSION_MAX = 0.0, 2.0
POSE_MIN, POSE_MAX = 0, 45
RESOLUTIONS = (256, 512)
PREPROCESS_CHOICES = ("crop", "resize", "full", "extcrop", "extfull")
DEFAULT_BACKEND = "sadtalker"
DEFAULT_PREPROCESS = "crop"
DEFAULT_RESOLUTION = 256
DEFAULT_EXPRESSION = 1.0
DEFAULT_POSE = 0


@dataclass(frozen=True)
class AnimationParams:
    """Model_Parameters: the settings that change the generated pixels."""
    backend: str
    preprocess: str
    still: bool
    expression_scale: float
    pose_style: int
    resolution: int


class AnimationBackend(ABC):
    """Turns a photo and a driving audio file into a talking video clip."""
    name: str = ""
    license_info: dict = {}

    @classmethod
    @abstractmethod
    def is_available(cls, out: dict) -> tuple[bool, str]:
        """Return (ok, message). The message holds an install hint when not ok."""

    @abstractmethod
    def animate(self, photo: Path, audio: Path, params: AnimationParams,
                device: str, workdir: Path, progress: "ProgressReporter",
                out: dict) -> Path:
        """Write a Talking_Clip and return its path. Raise on failure."""


def _to_float(value, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return default if math.isnan(number) else number


def _to_int(value, default: int) -> int:
    number = _to_float(value, float(default))
    if math.isinf(number):
        return POSE_MAX if number > 0 else POSE_MIN
    return int(round(number))


def _to_bool(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def ai_params(out: dict) -> AnimationParams:
    """Build Model_Parameters from an Output_Section, clamping each value.

    `speaker_ai_resolution` is stored as the string "256" or "512" and is
    converted to int. Unknown resolutions and preprocess values fall back to
    the defaults.
    """
    expression = min(EXPRESSION_MAX, max(EXPRESSION_MIN, _to_float(
        out.get("speaker_ai_expression_scale", DEFAULT_EXPRESSION),
        DEFAULT_EXPRESSION)))
    pose = min(POSE_MAX, max(POSE_MIN, _to_int(
        out.get("speaker_ai_pose_style", DEFAULT_POSE), DEFAULT_POSE)))
    resolution = _to_int(out.get("speaker_ai_resolution", DEFAULT_RESOLUTION),
                         DEFAULT_RESOLUTION)
    if resolution not in RESOLUTIONS:
        resolution = DEFAULT_RESOLUTION
    preprocess = str(out.get("speaker_ai_preprocess", DEFAULT_PREPROCESS)).strip().lower()
    if preprocess not in PREPROCESS_CHOICES:
        preprocess = DEFAULT_PREPROCESS
    backend = str(out.get("speaker_ai_backend", DEFAULT_BACKEND) or DEFAULT_BACKEND)
    return AnimationParams(
        backend=backend,
        preprocess=preprocess,
        still=_to_bool(out.get("speaker_ai_still", False)),
        expression_scale=expression,
        pose_style=pose,
        resolution=resolution,
    )
