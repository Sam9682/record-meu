"""Example AI speaker scenarios load without error (Requirements 11.3, 11.4)."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("record_meu", ROOT / "record-meu.py")
record_meu = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(record_meu)

DEVICES = ["cpu", "cuda", "remote"]


@pytest.mark.parametrize("device", DEVICES)
def test_example_scenario_loads(device):
    path = ROOT / "scenarios" / f"ai-speaker-{device}.json"
    assert path.exists()
    sc = record_meu.load_scenario(path)
    out = sc["output"]
    assert out["speaker_engine"] == "ai"
    assert out["speaker_ai_device"] == device
    narrated = [s for s in sc["steps"] if s.get("speech")]
    assert narrated


def test_remote_example_has_url():
    sc = record_meu.load_scenario(ROOT / "scenarios" / "ai-speaker-remote.json")
    assert sc["output"]["speaker_ai_remote_url"].startswith("https://")


def test_batch_example_flags():
    sc = record_meu.load_scenario(ROOT / "scenarios" / "ai-speaker-batch.json")
    out = sc["output"]
    assert out["speaker_ai_batch"] is True
    assert out["speaker_engine"] == "ai"
    assert out["speaker_ai_device"] == "cpu"
    narrated = [s for s in sc["steps"] if s.get("speech")]
    assert len(narrated) >= 2
    flags = {s["speaker_ai_batch"] for s in narrated}
    assert "off" in flags
    assert flags & {"inherit", "on"}
