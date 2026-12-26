"""Backend_Registry: maps backend names to AnimationBackend classes."""
from __future__ import annotations

from .base import AnimationBackend

REGISTRY: dict[str, type[AnimationBackend]] = {}


def register(cls):
    """Class decorator: register `cls` under `cls.name`."""
    if not getattr(cls, "name", ""):
        raise ValueError("a backend needs a non-empty 'name'")
    REGISTRY[cls.name] = cls
    return cls


def get_backend(name):
    """Return the class registered under `name`, or None."""
    if not isinstance(name, str):
        return None
    return REGISTRY.get(name)


def registered_names() -> list[str]:
    return sorted(REGISTRY)

# Register built-in backends (sadtalker imports no heavy libraries).
from . import sadtalker as _sadtalker  # noqa: E402,F401
