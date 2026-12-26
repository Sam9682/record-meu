"""Device selection for AI speaker animation."""
import subprocess

DEVICES = ("auto", "cpu", "cuda", "remote")


def cuda_usable() -> bool:
    """True when `nvidia-smi` is present and exits with code 0."""
    try:
        result = subprocess.run(
            ["nvidia-smi"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
        return result.returncode == 0
    except Exception:
        return False


def resolve_device(requested: str, cuda_ok: bool) -> tuple[str, str | None]:
    """Return (device, warning). device is always "cpu", "cuda" or "remote"."""
    if requested == "remote":
        return "remote", None
    if requested == "cuda":
        if cuda_ok:
            return "cuda", None
        return "cpu", "no usable NVIDIA GPU found (nvidia-smi failed), running on CPU"
    if requested == "cpu":
        return "cpu", None
    if requested == "auto":
        return ("cuda" if cuda_ok else "cpu"), None
    return ("cuda" if cuda_ok else "cpu"), f"unknown device '{requested}', using auto selection"
