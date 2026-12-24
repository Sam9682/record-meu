import importlib.util
from pathlib import Path
from unittest.mock import MagicMock, patch

from hypothesis import given, settings, strategies as st

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("record_meu", ROOT / "record-meu.py")
record_meu = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(record_meu)


def make_scenario(width, height, ignore_https, browser_path):
    return {
        "output": {"width": width, "height": height, "browser_path": browser_path},
        "target": {"ignore_https_errors": ignore_https},
    }


# Feature: browser-google-signin-blocked, Property 1: Bug Condition -
# Browser launched without automation signals
# **Validates: Requirements 1.2, 2.2**
@settings(max_examples=100, deadline=None)
@given(
    width=st.integers(320, 3840),
    height=st.integers(240, 2160),
    ignore_https=st.booleans(),
    headless=st.booleans(),
    browser_path=st.sampled_from(["", "/nonexistent/chrome", str(ROOT / "record-meu.py")]),
)
def test_launch_has_no_automation_signals(width, height, ignore_https, headless, browser_path):
    p = MagicMock()
    with patch.object(record_meu, "HEADLESS", headless):
        record_meu.launch_browser(p, make_scenario(width, height, ignore_https, browser_path))

    kwargs = p.chromium.launch.call_args.kwargs
    assert "--disable-blink-features=AutomationControlled" in kwargs.get("args", [])
    assert "--enable-automation" in kwargs.get("ignore_default_args", [])


# Feature: browser-google-signin-blocked, Property 2: Preservation -
# Launch and context settings unchanged
# **Validates: Requirements 3.1, 3.2, 3.3, 3.4**
@settings(max_examples=100, deadline=None)
@given(
    width=st.integers(320, 3840),
    height=st.integers(240, 2160),
    ignore_https=st.booleans(),
    headless=st.booleans(),
    browser_path=st.sampled_from(["", "/nonexistent/chrome", str(ROOT / "record-meu.py")]),
)
def test_launch_and_context_settings_preserved(width, height, ignore_https, headless, browser_path):
    p = MagicMock()
    with patch.object(record_meu, "HEADLESS", headless):
        record_meu.launch_browser(p, make_scenario(width, height, ignore_https, browser_path))

    launch_kwargs = p.chromium.launch.call_args.kwargs
    assert launch_kwargs["headless"] is headless
    if browser_path and Path(browser_path).exists():
        assert launch_kwargs["executable_path"] == browser_path
    else:
        assert "executable_path" not in launch_kwargs

    ctx_kwargs = p.chromium.launch.return_value.new_context.call_args.kwargs
    viewport = {"width": width, "height": height}
    assert ctx_kwargs["viewport"] == viewport
    assert ctx_kwargs["record_video_dir"] == str(record_meu.VIDEO_DIR)
    assert ctx_kwargs["record_video_size"] == viewport
    assert ctx_kwargs["ignore_https_errors"] is ignore_https
