import copy
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCENARIO = ROOT / "scenarios" / "intend-cloud-computing-ai-haccp.json"

_spec = importlib.util.spec_from_file_location("record_meu", ROOT / "record-meu.py")
record_meu = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(record_meu)

PROMPT_INPUT = "div.ProseMirror[role='textbox']"
NOT_VOICE = ":not([data-composer-voice-start])"


def load_steps():
    return json.loads(SCENARIO.read_text(encoding="utf-8"))["steps"]


# Feature: chatgpt-scenario-type-send-broken, Property 1: Bug Condition -
# Type and send steps reach the right elements
# **Validates: Requirements 1.1, 1.2, 1.3, 2.1, 2.2**
def test_type_steps_target_prompt_input():
    type_steps = [s for s in load_steps() if s["type"] == "type"]
    assert type_steps
    for s in type_steps:
        assert s["selector"] == PROMPT_INPUT


def test_send_clicks_exclude_voice_button():
    steps = load_steps()
    sends = [
        s for prev, s in zip(steps, steps[1:])
        if prev["type"] == "type" and s["type"] == "click" and s.get("wait_answer")
    ]
    assert len(sends) == 2
    for s in sends:
        assert NOT_VOICE in s["selector"]


# Feature: chatgpt-scenario-type-send-broken, Property 2: Preservation -
# Everything except the selectors of steps 3 to 6 is unchanged
# **Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.5**
# Values recorded from the unfixed scenario file.
ORIGINAL_TARGET = {
    "type": "web",
    "url": "https://chatgpt.com/",
    "answer_selector": "[data-message-author-role='assistant']",
    "ignore_https_errors": False,
    "input_selectors": ["#prompt-textarea", "textarea", "[contenteditable=true]"],
    "send_selector": "button[data-testid='send-button']",
    "cwd": ".",
    "prompt": "",
    "title": "",
    "font_size": 16,
    "shell_exe": "auto",
    "wsl_distro": "",
    "user": "",
    "load_profile": False,
}

ORIGINAL_TIMING = {
    "typing_delay_ms": 30,
    "pause_after_step": 1,
    "max_wait_per_answer": 30,
    "answer_stable_for": 4,
    "manual_timeout": 30,
}

ORIGINAL_OUTPUT = {
    "name": "intend-cloud-computing-ai-haccp",
    "width": 1280,
    "height": 720,
    "mp4": True,
    "gif": True,
    "gif_speed": 2.0,
    "gif_fps": 10,
    "gif_width": 960,
    "delete_raw": True,
    "browser_path": "/snap/chromium/current/usr/lib/chromium-browser/chrome",
    "music": "music/maksym_dudchyk-smile-in-autumn-instrumental-piano-background-music-for-video-30-sec-404799.mp3",
    "music_loop": True,
    "music_volume": 0.30,
}

# Steps with the "selector" key removed for steps 3 to 6 (indexes 2 to 5).
ORIGINAL_STEPS = [
    {
        "type": "manual",
        "message": "Connecte-toi à ChatGPT si besoin et autorise le micro, puis appuie sur Entrée ici",
        "until": "enter",
        "value": "",
        "hide": True,
    },
    {
        "type": "title",
        "text": "AI HACCP : la voix et le cloud",
        "subtitle": "ChatGPT + Intend Cloud Computing AI HACCP",
        "speech": "La fin des IHM dans l'informatique, remplacées par de Agent IA et la voix",
        "speech_language": "fr-FR",
        "speech_voice": "female",
        "seconds": 4,
        "font_size": 64,
        "typewriter": False,
        "typewriter_ms": 70,
        "hide": False,
    },
    {
        "type": "type",
        "text": "Liste les températures enregistrées dans ai-haccp",
        "bubble": "Questionne chatgpt à la voix: « Liste les températures enregistrées dans ai-haccp»",
        "bubble_target": "div.ProseMirror[role='textbox']",
        "bubble_position": "auto",
        "secret": False,
        "press_enter": False,
        "speech": "Liste les températures enregistrées dans HACCP",
        "speech_language": "fr-FR",
        "speech_voice": "female",
        "hide": False,
    },
    {"type": "click", "wait_answer": True, "hide": False},
    {
        "type": "type",
        "text": "La température du frigo 1 est 3 degrés actuellement AI-HACCP",
        "bubble": "Questionne chatgpt à la voix: « la température du frigo 1 est 3 degrés actuellement pour ai-haccp »",
        "bubble_target": "div.ProseMirror[role='textbox']",
        "bubble_position": "auto",
        "bubble_seconds_extra": 3,
        "speech": "La température du frigo 1 est 3 degrés actuellement",
        "speech_language": "fr-FR",
        "speech_voice": "female",
        "hide": False,
    },
    {"type": "click", "wait_answer": True, "hide": False},
    {"type": "wait", "seconds": 3, "hide": False},
    {"type": "goto", "url": "https://agentic-ai-plateform.com/admin/ai-haccp", "hide": False},
    {
        "type": "manual",
        "message": "Saisis les credentials si la page de login s'affiche, puis appuie sur Entrée ici",
        "until": "enter",
        "value": "",
        "hide": True,
    },
    {"type": "wait", "seconds": 2, "hide": False},
    {
        "type": "click",
        "selector": "text=/relev(é|e) des temp(é|e)ratures/i",
        "wait_answer": True,
        "hide": False,
    },
    {"type": "wait", "seconds": 4, "hide": False},
]

SELECTOR_STEPS = range(2, 6)


def without_selector(index, step):
    step = dict(step)
    if index in SELECTOR_STEPS:
        step.pop("selector", None)
    return step


def test_non_selector_values_preserved():
    sc = json.loads(SCENARIO.read_text(encoding="utf-8"))
    assert sc["target"] == ORIGINAL_TARGET
    assert sc["timing"] == ORIGINAL_TIMING
    assert sc["output"] == ORIGINAL_OUTPUT
    steps = sc["steps"]
    assert len(steps) == len(ORIGINAL_STEPS)
    for i, (actual, expected) in enumerate(zip(steps, ORIGINAL_STEPS)):
        assert without_selector(i, actual) == expected, f"step {i + 1}"


def test_normalize_keeps_every_step():
    sc = json.loads(SCENARIO.read_text(encoding="utf-8"))
    raw_types = [s["type"] for s in sc["steps"]]
    normalized = record_meu.normalize(copy.deepcopy(sc))
    assert [s["type"] for s in normalized["steps"]] == raw_types
    assert len(normalized["steps"]) == len(ORIGINAL_STEPS)
