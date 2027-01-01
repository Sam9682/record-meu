"""
Demo recorder: automate a scripted demo, record it, export MP4 / GIF.

Targets
    web         a web site in Chromium (chatbot, forms, ...)
    vscode      VS Code (locally or on WSL), driven like a web page
    powershell  a PowerShell session, rendered as a terminal window
    bash        a bash session, rendered as a terminal window

A scenario (JSON file, by default in scenarios/) = a target + an ordered list
of steps. Steps can be automatic (ask a question, run a command, type in a
field, click...) or manual (log in yourself, approve an MFA prompt...).
Any step can be "hidden": it is executed but cut out of the final video
(login pages, credential setup, ...). Secrets are asked at run time and never
saved in the scenario.

Setup
    uv tool install git+https://github.com/Sam9682/record-meu.git
    recmeu init .                           # create scenarios/ videos/ music/ photo-speaker/
    playwright install chromium             # only if no local Chromium (see browser_path)

Run
    recmeu                       # menu on scenarios/oracle.json
    recmeu scenarios/x.json      # menu on another scenario
    recmeu scenarios/x.json --run   # record directly, no menu
"""
import argparse
import base64
import codecs
import copy
import ctypes
import getpass
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import wave
from collections import namedtuple
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright, Error as PlaywrightError
from speaker_batch import effective_batch_flag, work_dir  # pure logic, no heavy imports

# Code folder (where the package is installed) and work folder (the user's
# scenarios/, videos/, music/...: $RECMEU_HOME, else the current directory).
CODE_DIR = Path(__file__).resolve().parent
SCRIPT_DIR = work_dir()
SCENARIO_DIR = SCRIPT_DIR / "scenarios"
DEFAULT_SCENARIO = SCENARIO_DIR / "oracle.json"
VIDEO_DIR = SCRIPT_DIR / "videos"
# Locally installed Chromium (target of the Start Menu shortcut
# C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Chromium.lnk)
CHROMIUM_PATH = r"C:\Program Files\Chromium\Application\chrome.exe"
HEADLESS = False

WEB, VSCODE, TERMINALS = "web", "vscode", ("powershell", "bash")
TARGET_TYPES = (WEB, VSCODE) + TERMINALS
PAGES = {WEB, VSCODE}  # targets driven as a web page through Playwright

# --------------------------------------------------------------------------
# Scenario schema: (key, label, kind, default, choices)
# kind: str | int | float | bool | choice | list
# --------------------------------------------------------------------------
F = namedtuple("F", "key label kind default choices", defaults=(None,))

CHAT_FIELDS = [
    F("input_selectors", "Chat input selectors, first visible wins (separated by |)",
      "list", ["textarea", "input[type=text]", "input:not([type])",
               "[contenteditable=true]"]),
    F("send_selector", "Send button selector (empty = press Enter)", "str", ""),
    F("answer_selector", "Selector of one bot answer (optional)", "str",
      ".message.assistant"),
]
WSL_DISTRO = F("wsl_distro", "WSL distribution (empty = default one)", "str", "")

TARGET_FIELDS = {
    WEB: [
        F("url", "Start URL", "str", "https://opcp-psmc.com:6124/oracle"),
        *CHAT_FIELDS,
        F("ignore_https_errors", "Ignore HTTPS certificate errors", "bool", True),
    ],
    VSCODE: [
        F("code_path", "VS Code executable: auto | path to Code.exe", "str", "auto"),
        F("remote", "Open the folder: local | wsl (VS Code Remote - WSL)", "choice",
          "wsl", ["local", "wsl"]),
        WSL_DISTRO,
        F("folder", "Folder to open (Linux path when remote = wsl, empty = none)",
          "str", ""),
        F("profile_dir", "Demo VS Code profile (settings + extensions), relative to "
          "this script", "str", "vscode-demo-profile"),
        F("uninstall_first", "Extension ids uninstalled before the run, so the demo "
          "can install them (separated by |)", "list", []),
        *CHAT_FIELDS,
        F("close_at_end", "Close VS Code at the end", "bool", True),
    ],
    "terminal": [
        F("cwd", "Working directory (relative to this script)", "str", "."),
        F("prompt", "Prompt shown, {cwd} = current dir (empty = shell default)", "str", ""),
        F("title", "Window title (empty = shell default)", "str", ""),
        F("font_size", "Font size (px)", "int", 16),
        F("shell_exe", "Bash only: auto (first bash in PATH) | wsl | git | path to bash.exe",
          "str", "auto"),
        WSL_DISTRO,
        F("user", "Bash on WSL / Linux: run as this user (empty = default user)", "str", ""),
        F("load_profile", "Load the user's profile (~/.profile + ~/.bashrc / PowerShell "
          "profile): PATH, venv, aliases", "bool", False),
    ],
}

TIMING_FIELDS = [
    F("typing_delay_ms", "Typing delay per character (ms)", "int", 45),
    F("pause_after_step", "Pause after each answer / command, so viewers can read (s)",
      "float", 3),
    F("max_wait_per_answer", "Web: max wait for a chatbot answer (s)", "int", 120),
    F("answer_stable_for", "Web: answer is finished when unchanged for (s)", "float", 4),
    F("manual_timeout", "Max wait for a manual step (s, 0 = forever)", "int", 600),
]

# Piper voices (https://huggingface.co/rhasspy/piper-voices), downloaded once
# into voices/, then used fully offline
TTS_VOICES = {
    "fr": {"female": "fr_FR-siwis-medium", "male": "fr_FR-tom-medium"},
    "en": {"female": "en_US-amy-medium", "male": "en_US-ryan-medium"},
    "es": {"female": "es_ES-sharvard-medium", "male": "es_ES-davefx-medium"},
    "de": {"female": "de_DE-kerstin-low", "male": "de_DE-thorsten-medium"},
}
VOICES_DIR = SCRIPT_DIR / "voices"

# Edge TTS neural voices (Microsoft, Internet required), same languages as TTS_VOICES
EDGE_VOICES = {
    "fr": {"female": "fr-FR-VivienneMultilingualNeural",
           "male": "fr-FR-RemyMultilingualNeural"},
    "en": {"female": "en-US-AriaNeural", "male": "en-US-GuyNeural"},
    "es": {"female": "es-ES-ElviraNeural", "male": "es-ES-AlvaroNeural"},
    "de": {"female": "de-DE-KatjaNeural", "male": "de-DE-ConradNeural"},
}

SPEAKER_POSITIONS = ["top-left", "top-right", "bottom-left", "bottom-right"]
SPEAKER_ENGINES = ["motion", "did", "command", "ai"]
SPEAKER_AI_DEVICES = ["auto", "cpu", "cuda", "remote"]
SPEAKER_AI_PREPROCESS = ["crop", "resize", "full", "extcrop", "extfull"]
SPEAKER_AI_RESOLUTIONS = ["256", "512"]
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp")

OUTPUT_FIELDS = [
    F("name", "Output file name (no extension)", "str", "demo"),
    F("width", "Video width (px)", "int", 1280),
    F("height", "Video height (px)", "int", 720),
    F("mp4", "Export MP4", "bool", True),
    F("music", "Background music file for the MP4 (relative to this script; "
      "empty = none). Looped, faded out at the end", "str", ""),
    F("music_volume", "Background music volume (1.0 = original)", "float", 0.25),
    F("tts_engine", "Narration: engine (edge = natural Microsoft voices, needs "
      "Internet; piper = offline)", "choice", "edge", ["edge", "piper"]),
    F("tts_language", "Narration (text to speech): voice language",
      "choice", "fr", list(TTS_VOICES)),
    F("tts_voice_female", "Narration: Piper voice used for 'female' (empty = default "
      "of the language)", "str", ""),
    F("tts_voice_male", "Narration: Piper voice used for 'male' (empty = default of "
      "the language)", "str", ""),
    F("tts_speed", "Narration: speaking speed (1.0 = normal, 1.2 = faster)", "float", 1.0),
    F("tts_volume", "Narration volume (1.0 = original)", "float", 1.0),
    F("speaker", "Show an animated photo of a speaker in a corner of the MP4 "
      "(moves with the narration)", "bool", False),
    F("speaker_folder", "Speaker: photo folder (relative to this script)", "str",
      "photo-speaker"),
    F("speaker_photo", "Speaker: photo file name in the folder (empty = first "
      "image in alphabetical order; png, jpg, jpeg, webp)", "str", ""),
    F("speaker_position", "Speaker: corner of the video", "choice", "bottom-right",
      SPEAKER_POSITIONS),
    F("speaker_size", "Speaker: photo width in percent of the video width (5 to 50)",
      "int", 18),
    F("speaker_margin", "Speaker: distance in px between the photo and the video "
      "edges", "int", 20),
    F("speaker_motion", "Speaker: movement strength (0 = still, 1.0 = normal)",
      "float", 1.0),
    F("speaker_engine", "Speaker: how the speaker is animated. motion = photo that "
      "only moves with the voice; did = realistic talking head generated by the D-ID "
      "API (key in speaker_api_key_env); command = your own local AI model "
      "(SadTalker, Wav2Lip, MuseTalk...) run through speaker_command; ai = "
      "AI-animated photo (lip sync, blinking, head movement) generated locally on "
      "CPU / NVIDIA GPU or on a remote GPU server, configured by the speaker_ai_* "
      "keys", "choice", "motion", SPEAKER_ENGINES),
    F("speaker_command", "Speaker (engine command): shell command that writes the "
      "talking video. Placeholders: {photo} {audio} {output} {output_dir}", "str", ""),
    F("speaker_api_key_env", "Speaker (engine did): name of the environment variable "
      "that holds the D-ID API key", "str", "DID_API_KEY"),
    F("speaker_ai_backend", "Speaker (engine ai): animation backend", "choice",
      "sadtalker", ["sadtalker"]),
    F("speaker_ai_device", "Speaker (engine ai): auto = NVIDIA GPU if usable, else "
      "CPU | cpu | cuda (local NVIDIA GPU) | remote (GPU server at "
      "speaker_ai_remote_url)", "choice", "auto", SPEAKER_AI_DEVICES),
    F("speaker_ai_path", "Speaker (engine ai): SadTalker folder (relative to this "
      "script)", "str", "tools/SadTalker"),
    F("speaker_ai_remote_url", "Speaker (engine ai, device remote): base URL of the "
      "GPU server (the photo and the narration are sent to it; use HTTPS)", "str", ""),
    F("speaker_ai_remote_token_env", "Speaker (engine ai, device remote): name of the "
      "environment variable that holds the bearer token", "str", "SPEAKER_AI_TOKEN"),
    F("speaker_ai_preprocess", "Speaker (engine ai): how SadTalker handles the photo "
      "(crop | resize | full | extcrop | extfull)", "choice", "crop",
      SPEAKER_AI_PREPROCESS),
    F("speaker_ai_still", "Speaker (engine ai): little head movement", "bool", False),
    F("speaker_ai_expression_scale", "Speaker (engine ai): expression strength "
      "(0.0 to 2.0, 1.0 = normal)", "float", 1.0),
    F("speaker_ai_pose_style", "Speaker (engine ai): head pose style (0 to 45)",
      "int", 0),
    F("speaker_ai_resolution", "Speaker (engine ai): face resolution (256 = faster, "
      "512 = sharper)", "choice", "256", SPEAKER_AI_RESOLUTIONS),
    F("speaker_ai_cache", "Speaker (engine ai): reuse a clip already generated for "
      "the same photo, narration and settings", "bool", True),
    F("speaker_ai_timeout_min", "Speaker (engine ai): stop the animation after this "
      "many minutes and use the moving photo (min 1)", "int", 30),
    F("speaker_ai_batch", "Speaker (engine ai): batch mode, default for all steps: "
      "do not run the animation during the recording, use the moving photo and "
      "queue the clip for --run-batch", "bool", False),
    F("gif", "Export GIF", "bool", True),
    F("gif_speed", "GIF speed factor", "float", 2.0),
    F("gif_fps", "GIF frames per second", "int", 10),
    F("gif_width", "GIF width (px)", "int", 960),
    F("delete_raw", "Delete the raw .webm after export (it may show hidden steps)",
      "bool", True),
    F("browser_path", "Browser executable (empty = Playwright's Chromium)", "str",
      CHROMIUM_PATH),
]

HIDE = F("hide", "Hide this step in the final video", "bool", False)
DOTS_FIELD = F("display_3_dots_moving", "Show 3 moving dots (10% of the screen) while the "
               "step runs, to show it waits for a result", "bool", False)
BUBBLE_POSITIONS = ["auto", "top", "bottom", "left", "right"]
# Comic-style speech bubble shown while any step runs (empty text = no bubble)
BUBBLE_FIELDS = [
    F("bubble", "Speech bubble shown during the step (empty = none)", "str", ""),
    F("bubble_target", "Bubble: CSS selector it points at (empty = corner of the "
      "screen; terminal: #cur = the cursor)", "str", ""),
    F("bubble_target_to_skip", "Bubble: number of matching elements to skip "
      "(2 = point at the 3rd visible match)", "int", 0),
    F("bubble_position", "Bubble: side of the target", "choice", "auto",
      BUBBLE_POSITIONS),
    F("bubble_x", "Bubble: X of its top-left corner (px from the left, -1 = automatic)",
      "int", -1),
    F("bubble_y", "Bubble: Y of its top-left corner (px from the top, -1 = automatic)",
      "int", -1),
    F("bubble_seconds", "Bubble: max seconds it stays on screen from the start of the "
      "step, then it disappears even if the step is still running (0 = until the step ends)",
      "float", 0),
    F("bubble_seconds_extra", "Bubble: extra seconds it stays after the step ends",
      "float", 0),
]
# Narration (text to speech) read aloud when the step starts. It may
# last longer than the step: it then overlaps the following steps.
SPEECH_FIELDS = [
    F("speech", "Narration read aloud when the step starts (empty = none)", "str", ""),
    F("speech_voice", "Narration: voice", "choice", "female", ["female", "male"]),
    F("speaker_ai_batch", "Narration (engine ai): batch mode for this step "
      "(inherit = use the output setting, on = queue the clip for --run-batch, "
      "off = animate during the recording)", "choice", "inherit",
      ["inherit", "on", "off"]),
]
ALL = set(TARGET_TYPES)
STEP_TYPES = {
    "ask": dict(targets=PAGES, help="Type a question in the chat box, send it, "
                "wait until the answer is complete", fields=[
        F("text", "Question", "str", "")]),
    "type": dict(targets=PAGES, help="Type text in a field (login, search...)", fields=[
        F("selector", "CSS selector of the field (empty = the focused element)", "str",
          "input[type=text]"),
        F("text", "Text to type", "str", ""),
        F("secret", "Secret: asked at run time, never saved (password)", "bool", False),
        F("press_enter", "Press Enter after typing", "bool", False),
        F("wait_answer", "Then wait until the answer is complete (chat: use with "
          "press_enter)", "bool", False)]),
    "key": dict(targets=PAGES, help="Press a key or a shortcut (Enter, Control+Shift+X...)",
                fields=[
        F("keys", "Keys, Playwright syntax, several separated by spaces", "str", "Enter")]),
    "click": dict(targets=PAGES, help="Click an element", fields=[
        F("selector", "CSS selector to click", "str", "button[type=submit]"),
        F("wait_answer", "Then wait until the page stops changing (AI generation...)",
          "bool", False)]),
    "select": dict(targets={WEB}, help="Choose an option in a drop-down list", fields=[
        F("selector", "CSS selector of the <select>", "str", "select"),
        F("option", "Option to choose (visible text)", "str", "")]),
    "wait_for": dict(targets=PAGES, help="Wait until an element is visible (end of an "
                     "install, page loaded...)", fields=[
        F("selector", "CSS selector to wait for", "str", ""),
        F("timeout", "Max seconds to wait", "int", 120)]),
    "scroll": dict(targets=PAGES, help="Scroll slowly through an element (or the page), "
                   "so viewers can read it", fields=[
        F("selector", "CSS selector of the element (empty = whole page)", "str", ""),
        F("seconds", "Duration of the scroll (s)", "float", 10)]),
    "goto": dict(targets={WEB}, help="Open a URL in the current tab", fields=[
        F("url", "URL", "str", "")]),
    "run": dict(targets=set(TERMINALS), help="Type a command, run it, wait until it "
                "finishes", fields=[
        F("command", "Command", "str", ""),
        F("timeout", "Max seconds to wait for the command to finish", "int", 300)]),
    "secret": dict(targets=set(TERMINALS), help="Run a command containing a secret asked "
                   "at run time (shown as ********)", fields=[
        F("prompt", "Question asked at run time", "str", "Password"),
        F("command", "Command, {value} = the secret", "str",
          "$env:OS_PASSWORD = '{value}'")]),
    "clear": dict(targets=set(TERMINALS), help="Clear the terminal screen", fields=[]),
    "manual": dict(targets=ALL, help="Pause: you act yourself (login, MFA...), the "
                   "script continues when the condition is met", fields=[
        F("message", "Instruction shown in the console", "str",
          "Do the manual action in the window"),
        F("until", "Continue when (web: enter/url/selector, terminal: enter)",
          "choice", "enter", ["enter", "url", "selector"]),
        F("value", "URL part or CSS selector to wait for (empty = target URL)",
          "str", "")], hide=True),
    "wait": dict(targets=ALL, help="Wait a few seconds", fields=[
        F("seconds", "Seconds", "float", 2)]),
    "title": dict(targets=ALL, help="Full-screen title card in big bold text, shown "
                  "for a few seconds (recorded in the video)", fields=[
        F("text", "Title", "str", "Hello ! Demonstration of OpenStack"),
        F("subtitle", "Subtitle (optional)", "str", ""),
        F("seconds", "Seconds on screen (after the typing, if any)", "float", 4),
        F("font_size", "Title font size (px)", "int", 64),
        F("typewriter", "Type the title 1 char at a time, as if someone typed it",
          "bool", False),
        F("typewriter_ms", "Typewriter: delay per character (ms)", "int", 70)]),
    "bubble": dict(targets=ALL, help="Comic-style speech bubble alone, shown for a few "
                   "seconds to comment the screen", fields=[
        F("text", "Bubble text", "str", "Look here!"),
        F("target", "CSS selector it points at (empty = corner of the screen; "
          "terminal: #cur = the cursor)", "str", ""),
        F("target_to_skip", "Number of matching elements to skip (2 = point at the "
          "3rd visible match)", "int", 0),
        F("position", "Side of the target", "choice", "auto", BUBBLE_POSITIONS),
        F("x", "X of its top-left corner (px from the left, -1 = automatic)", "int", -1),
        F("y", "Y of its top-left corner (px from the top, -1 = automatic)", "int", -1),
        F("seconds", "Seconds on screen", "float", 4)]),
}

# Title card. With ms > 0 (typewriter), the title is typed 1 char every ms with
# a blinking caret, then the subtitle fades in; the promise resolves once the
# typing is over. The untyped rest stays in the layout (transparent), so the
# centered text does not move while it grows. DOM calls only (Trusted Types).
TITLE_JS = """([text, sub, size, ms]) => new Promise(done => {
  const d = document.createElement('div');
  d.id = '__demo_title__';
  d.style.cssText = 'position:fixed;inset:0;z-index:2147483647;display:flex;' +
    'flex-direction:column;align-items:center;justify-content:center;gap:24px;' +
    'background:#0b1f3a;color:#fff;text-align:center;padding:40px;' +
    'font-family:"Segoe UI",Arial,sans-serif';
  const h = document.createElement('div');
  h.style.cssText = `font-size:${size}px;font-weight:800;line-height:1.2`;
  d.appendChild(h);
  let s = null;
  if (sub) {
    s = document.createElement('div');
    s.textContent = sub;
    s.style.cssText = `font-size:${Math.round(size * 0.45)}px;opacity:.8`;
    d.appendChild(s);
  }
  if (!(ms > 0)) {
    h.textContent = text;
    document.body.appendChild(d);
    return done();
  }
  const typed = document.createElement('span');
  const caret = document.createElement('span');
  const rest = document.createElement('span');
  caret.style.cssText = 'display:inline-block;width:.06em;height:1em;' +
    'margin-right:-.06em;background:#fff;vertical-align:-.1em';
  rest.style.color = 'transparent';
  rest.textContent = text;
  h.append(typed, caret, rest);
  if (s) { s.style.opacity = '0'; s.style.transition = 'opacity .6s'; }
  document.body.appendChild(d);
  const chars = Array.from(text);   // keep emoji / accents in one piece
  let i = 0, on = true;
  const blink = setInterval(() => {
    if (!d.isConnected) return clearInterval(blink);
    on = !on; caret.style.opacity = on ? '1' : '0';
  }, 500);
  (function tick() {
    if (i >= chars.length) {
      if (s) s.style.opacity = '.8';
      return done();
    }
    i++;
    typed.textContent = chars.slice(0, i).join('');
    rest.textContent = chars.slice(i).join('');
    setTimeout(tick, ms);
  })();
})"""


SCROLL_JS = """([sel, ms]) => new Promise(done => {
  const el = sel ? document.querySelector(sel) : null;
  const scrollable = e => e.scrollHeight > e.clientHeight + 5 &&
    /auto|scroll/.test(getComputedStyle(e).overflowY);
  const root = document.scrollingElement || document.documentElement;
  let box = null;   // inner container to scroll; null = the window
  const biggest = root => [...root.querySelectorAll('*')].filter(scrollable)
    .sort((a, b) => b.scrollHeight - a.scrollHeight)[0] || null;
  if (!el) {
    // no selector (or no match): the window if it scrolls, else the biggest scrollable block
    if ((document.scrollingElement || document.documentElement).scrollHeight - innerHeight <= 5)
      box = biggest(document.body);
  } else {
    if (scrollable(el)) box = el;
    else {
      // nearest scrollable ancestor (chat thread, side panel...)
      for (let p = el.parentElement; p && p !== document.body && p !== root; p = p.parentElement)
        if (scrollable(p)) { box = p; break; }
      // else the window if it scrolls, else a scrollable descendant (wrapper selector)
      if (!box && root.scrollHeight - innerHeight <= 5) {
        box = biggest(el);
      }
    }
  }
  const t0 = performance.now();
  const ease = x => x < .5 ? 2 * x * x : 1 - (-2 * x + 2) ** 2 / 2;
  let set, from, to;
  if (box) {
    set = v => box.scrollTo({top: v, behavior: 'instant'});
    const max = box.scrollHeight - box.clientHeight;
    if (box !== el && box.contains(el)) {   // element inside the container: show it
      const bt = box.getBoundingClientRect().top, r = el.getBoundingClientRect();
      const off = r.top - bt + box.scrollTop;
      from = Math.min(max, Math.max(0, off - 90));
      to = Math.min(max, Math.max(from, off + r.height - box.clientHeight + 40));
    } else { from = 0; to = max; }          // the container itself, or inside the element
    box.scrollTo({top: from, behavior: 'instant'});
  } else {
    const max = root.scrollHeight - innerHeight;
    from = scrollY; to = max;
    if (el) {
      const r = el.getBoundingClientRect();
      from = Math.min(max, Math.max(0, r.top + scrollY - 90));   // below a fixed header
      to = Math.min(max, Math.max(from, r.bottom + scrollY - innerHeight + 40));
      window.scrollTo(0, from);
    }
    set = v => window.scrollTo(0, v);
  }
  (function step(now) {
    const k = Math.min(1, (now - t0) / Math.max(ms, 1));
    set(from + (to - from) * ease(k));
    k < 1 ? requestAnimationFrame(step) : done();
  })(t0);
})"""


def show_title(page, st):
    """Cover the page with a title card (typed char by char when
    st['typewriter']), keep it st['seconds'], then remove it."""
    ms = st["typewriter_ms"] if st.get("typewriter") else 0
    page.evaluate(TITLE_JS, [st["text"], st["subtitle"], st["font_size"], ms])
    page.wait_for_timeout(st["seconds"] * 1000)
    page.evaluate("() => document.getElementById('__demo_title__')?.remove()")


# Speech bubble: white rounded box, thick black outline, triangular tail pointing
# at the target element. pointer-events:none so clicks go through it. Built with
# DOM calls only (no innerHTML: VS Code enforces Trusted Types).
BUBBLE_JS = """([text, sel, pos, px, py, skip]) => {
  document.getElementById('__demo_bubble__')?.remove();
  const W = innerWidth, H = innerHeight, M = 16, T = 18, INK = '#111';
  let r = null;
  if (sel) {
    try {
      // Only visible matches count (hidden duplicates would shift the index)
      const els = [...document.querySelectorAll(sel)].filter(e => {
        const q = e.getBoundingClientRect();
        return q.width || q.height;
      });
      const el = els[Math.max(0, skip | 0)];
      const b = el && el.getBoundingClientRect();
      if (b && (b.width || b.height) && b.bottom > 0 && b.top < H) r = b;
    } catch (e) {}
  }
  const d = document.createElement('div');
  d.id = '__demo_bubble__';
  d.style.cssText = 'position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none;' +
    'box-sizing:border-box;max-width:min(460px,45vw);padding:14px 20px;background:#fff;' +
    `color:${INK};border:3px solid ${INK};border-radius:22px;box-shadow:5px 5px 0 ${INK};` +
    'font:bold 22px/1.3 "Comic Neue","Comic Sans MS","Chalkboard SE","Segoe Print",cursive;' +
    'white-space:pre-wrap;text-align:left';
  d.textContent = text;
  document.body.appendChild(d);
  const bw = d.offsetWidth, bh = d.offsetHeight;
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  let x, y, dir, off;   // dir = direction the tail points to
  if (!r) {             // no target: a corner, decorative tail
    const left = pos === 'left';
    const top = pos === 'top';
    x = left ? M + 10 : W - bw - M - 10;
    y = top ? M + 10 : H - bh - M - T - 10;
    if (pos === 'bottom' || pos === 'top') x = (W - bw) / 2;
    dir = top ? 'up' : 'down';
    off = left ? 40 : bw - 50;
    if (top) y += T;
  } else {
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    const room = {top: r.top, bottom: H - r.bottom, left: r.left, right: W - r.right};
    let side = pos;
    if (!room.hasOwnProperty(side)) {
      if (room.top >= bh + T + M) side = 'top';
      else if (room.bottom >= bh + T + M) side = 'bottom';
      else side = Object.keys(room).reduce((a, b) => room[a] >= room[b] ? a : b);
    }
    if (side === 'top' || side === 'bottom') {
      x = clamp(cx - bw / 2, M, W - bw - M);
      y = side === 'top' ? r.top - T - bh : r.bottom + T;
      y = clamp(y, M, H - bh - M);
      dir = side === 'top' ? 'down' : 'up';
      off = clamp(cx - x, 28, bw - 28);
    } else {
      x = side === 'left' ? r.left - T - bw : r.right + T;
      x = clamp(x, M, W - bw - M);
      y = clamp(cy - bh / 2, M, H - bh - M);
      dir = side === 'left' ? 'right' : 'left';
      off = clamp(cy - y, 24, bh - 24);
    }
  }
  // Explicit top-left corner (px >= 0 / py >= 0) overrides the computed one.
  // With a target, the tail is re-aimed from the new place towards the target.
  const fx = Number.isFinite(px) && px >= 0, fy = Number.isFinite(py) && py >= 0;
  if (fx) x = px;
  if (fy) y = py;
  if ((fx || fy) && r) {
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    if (cy > y + bh) { dir = 'down'; off = clamp(cx - x, 28, bw - 28); }
    else if (cy < y) { dir = 'up'; off = clamp(cx - x, 28, bw - 28); }
    else if (cx > x + bw) { dir = 'right'; off = clamp(cy - y, 24, bh - 24); }
    else { dir = 'left'; off = clamp(cy - y, 24, bh - 24); }
  }
  d.style.left = `${Math.round(x)}px`;
  d.style.top = `${Math.round(y)}px`;
  const tail = (s, color) => {
    const t = document.createElement('div');
    const st = t.style, clear = `${s}px solid transparent`, fill = `${s}px solid ${color}`;
    st.position = 'absolute'; st.width = st.height = '0';
    if (dir === 'down' || dir === 'up') {
      st.left = `${off - 3 - s}px`; st.borderLeft = clear; st.borderRight = clear;
      if (dir === 'down') { st.top = '100%'; st.borderTop = fill; }
      else { st.bottom = '100%'; st.borderBottom = fill; }
    } else {
      st.top = `${off - 3 - s}px`; st.borderTop = clear; st.borderBottom = clear;
      if (dir === 'right') { st.left = '100%'; st.borderLeft = fill; }
      else { st.right = '100%'; st.borderRight = fill; }
    }
    d.appendChild(t);
  };
  tail(T + 6, INK);   // outline
  tail(T, '#fff');    // fill, also opens the box border where the tail starts
  const origin = {down: `${off}px 100%`, up: `${off}px 0`,
                  right: `100% ${off}px`, left: `0 ${off}px`}[dir];
  d.style.transformOrigin = origin;
  d.animate([{transform: 'scale(.4)', opacity: 0}, {transform: 'scale(1.06)', opacity: 1, offset: .7},
             {transform: 'scale(1)', opacity: 1}], {duration: 320, easing: 'ease-out'});
}"""

BUBBLE_EXISTS_JS = "() => !!document.getElementById('__demo_bubble__')"
BUBBLE_REMOVE_JS = "() => document.getElementById('__demo_bubble__')?.remove()"
# Remove the current bubble after ms and flag the page, so the extra time after
# the step is not applied to a bubble that already timed out.
BUBBLE_EXPIRE_JS = """(ms) => {
  delete document.documentElement.dataset.bubbleExpired;
  const el = document.getElementById('__demo_bubble__');
  if (!el) return;
  setTimeout(() => {
    if (el.isConnected) { el.remove(); document.documentElement.dataset.bubbleExpired = '1'; }
  }, ms);
}"""
BUBBLE_EXPIRED_JS = "() => document.documentElement.dataset.bubbleExpired === '1'"


def show_bubble(page, text, target="", position="auto", x=-1, y=-1, skip=0):
    """Show a speech bubble on the page (replaces the previous one). Never raises.

    x / y >= 0 place the bubble's top-left corner at that point (CSS px of the
    window); -1 keeps the automatic placement for that axis. skip = number of
    visible elements matching target to skip (2 = point at the 3rd one).
    """
    try:
        page.evaluate(BUBBLE_JS, [text, target, position, int(x), int(y), int(skip)])
    except PlaywrightError as e:
        print(f"    ! could not show the bubble: {short(e, 150)}")


def remove_bubble(page):
    try:
        page.evaluate(BUBBLE_REMOVE_JS)
    except PlaywrightError:
        pass


# Waiting dots: three animated dots in a 10vw x 10vh box centered on the page.
# Built with DOM calls only (Trusted Types); the keyframes go in a <style>
# filled with textContent. pointer-events:none keeps the page clickable.
DOTS_JS = """() => {
  document.getElementById('__demo_dots__')?.remove();
  const box = document.createElement('div');
  box.id = '__demo_dots__';
  box.style.cssText = 'position:fixed;z-index:2147483647;pointer-events:none;' +
    'width:10vw;height:10vh;left:50%;top:50%;transform:translate(-50%,-50%);' +
    'display:flex;flex-direction:row;justify-content:space-evenly;align-items:center;' +
    'margin:0;padding:0;box-sizing:border-box';
  const style = document.createElement('style');
  style.textContent = '@keyframes __demo_dots_bounce__ {' +
    '0%,60%,100% {transform:translateY(0);opacity:1}' +
    '30% {transform:translateY(-2vh);opacity:0.35}}';
  box.appendChild(style);
  for (let i = 0; i < 3; i++) {
    const dot = document.createElement('div');
    dot.style.cssText = 'width:min(2.4vw,4vh);height:min(2.4vw,4vh);border-radius:50%;' +
      'background:#fff;border:3px solid #222;box-sizing:border-box;flex:none;' +
      'animation:__demo_dots_bounce__ 0.9s ease-in-out infinite;' +
      'animation-delay:' + (i * 0.15) + 's';
    box.appendChild(dot);
  }
  (document.body || document.documentElement).appendChild(box);
}"""
DOTS_EXISTS_JS = "() => !!document.getElementById('__demo_dots__')"
DOTS_REMOVE_JS = "() => document.getElementById('__demo_dots__')?.remove()"


def show_dots(page):
    """Show the waiting dots overlay (replaces the previous one). Never raises."""
    try:
        page.evaluate(DOTS_JS)
    except PlaywrightError as e:
        print(f"    ! could not show the waiting dots: {short(e, 150)}")


def remove_dots(page):
    try:
        page.evaluate(DOTS_REMOVE_JS)
    except PlaywrightError:
        pass


def show_step_bubble(page, st):
    show_bubble(page, st["bubble"], st["bubble_target"], st["bubble_position"],
                st["bubble_x"], st["bubble_y"], st["bubble_target_to_skip"])


def step_bubble_start(page, st):
    """Show the bubble attached to a step (if any) before the step runs."""
    if page is not None and st.get("bubble") and not st["hide"]:
        show_step_bubble(page, st)
        if st.get("bubble_seconds", 0) > 0:
            try:
                page.evaluate(BUBBLE_EXPIRE_JS, st["bubble_seconds"] * 1000)
            except PlaywrightError:
                pass
        return True
    return False


def step_bubble_end(first_page, page, st):
    """Keep the step's bubble bubble_seconds_extra more, then remove it.

    The step may have navigated (goto, link click) or switched tab, which
    drops the bubble: it is shown again on the current page for the extra time.
    A bubble that already timed out (bubble_seconds) is not shown again.
    """
    if page is not None and st["bubble_seconds_extra"] > 0:
        try:
            expired = page.evaluate(BUBBLE_EXPIRED_JS)
            if not expired and not page.evaluate(BUBBLE_EXISTS_JS):
                show_step_bubble(page, st)
        except PlaywrightError:
            expired = False
        if not expired:
            page.wait_for_timeout(st["bubble_seconds_extra"] * 1000)
    for pg in {id(first_page): first_page, id(page): page}.values():
        if pg is not None:
            remove_bubble(pg)


def step_dots_start(page, st):
    """Show the waiting dots for a step flagged display_3_dots_moving.

    A domcontentloaded listener shows them again after a navigation.
    Returns a handle (page, listener) for step_dots_end, or None. Never raises.
    """
    if page is None or not st.get("display_3_dots_moving") or st.get("hide"):
        return None
    show_dots(page)

    def on_loaded(*_args):
        show_dots(page)

    try:
        page.on("domcontentloaded", on_loaded)
    except PlaywrightError:
        return None
    return (page, on_loaded)


def step_dots_refresh(page):
    """Show the dots again on the current page if they are missing (tab switch)."""
    if page is None:
        return
    try:
        if not page.evaluate(DOTS_EXISTS_JS):
            show_dots(page)
    except PlaywrightError as e:
        print(f"    ! could not refresh the waiting dots: {short(e, 150)}")


def step_dots_end(handle, first_page, page):
    """Unregister the navigation listener and remove the dots. Accepts None."""
    if handle is None:
        return
    try:
        handle[0].remove_listener("domcontentloaded", handle[1])
    except PlaywrightError:
        pass
    for pg in {id(first_page): first_page, id(page): page}.values():
        if pg is not None:
            remove_dots(pg)


def bubble_step(page, st):
    """'bubble' step: show a bubble for st['seconds'], then remove it."""
    show_bubble(page, st["text"], st["target"], st["position"], st["x"], st["y"],
                st["target_to_skip"])
    page.wait_for_timeout(st["seconds"] * 1000)
    remove_bubble(page)


def target_group(target_type):
    return target_type if target_type in PAGES else "terminal"


def step_fields(step_type):
    extra = [] if step_type == "bubble" else BUBBLE_FIELDS
    return STEP_TYPES[step_type]["fields"] + extra + SPEECH_FIELDS + [HIDE, DOTS_FIELD]


def new_step(step_type):
    step = {"type": step_type}
    for f in step_fields(step_type):
        step[f.key] = copy.deepcopy(f.default)
    step["hide"] = STEP_TYPES[step_type].get("hide", False)
    return step


def normalize(sc):
    """Fill missing keys with defaults (old / hand-written scenario files)."""
    sc.setdefault("target", {})
    sc["target"].setdefault("type", WEB)
    for group in TARGET_FIELDS.values():
        for f in group:
            sc["target"].setdefault(f.key, copy.deepcopy(f.default))
    for section, fields in (("timing", TIMING_FIELDS), ("output", OUTPUT_FIELDS)):
        sc.setdefault(section, {})
        for f in fields:
            sc[section].setdefault(f.key, copy.deepcopy(f.default))
    steps = []
    for st in sc.get("steps", []):
        if st.get("type") not in STEP_TYPES:
            print(f"  ! unknown step type ignored: {st}")
            continue
        if DOTS_FIELD.key in st and not isinstance(st[DOTS_FIELD.key], bool):
            raise ValueError(f"step '{st['type']}': '{DOTS_FIELD.key}' must be true or "
                             f"false, got {st[DOTS_FIELD.key]!r}")
        full = new_step(st["type"])
        full.update(st)
        steps.append(full)
    sc["steps"] = steps
    return sc


def default_oracle_scenario():
    sc = normalize({"target": {"type": WEB}})
    login = new_step("manual")
    login.update(message="Log in to the oracle in the browser window "
                         "(the demo starts once the oracle page is loaded)",
                 until="url", value="")
    sc["steps"].append(login)
    for q in [
        "What is OVH OPCP?",
        "Is OVH OPCP based on OpenStack for the underlying layer ?",
        "Can you list the commands of OpenStack?",
        "Generate a paragraph to communicate on LinkedIn that this is an example of "
        "using OVH AI LLM on OVH tooling/OS on OVHcloud servers, a full first "
        "sovereign solution.",
    ]:
        st = new_step("ask")
        st["text"] = q
        sc["steps"].append(st)
    return sc


def default_powershell_scenario():
    sc = normalize({"target": {"type": "powershell", "prompt": "PS C:\\demo> "}})
    sc["output"]["name"] = "demo-openstack"
    setup = new_step("run")
    setup.update(command=". .\\venv\\Scripts\\Activate.ps1; . .\\creds-openstack.ps1",
                 hide=True)
    sc["steps"].append(setup)
    for cmd in ["openstack --version", "openstack server list", "openstack network list"]:
        st = new_step("run")
        st["command"] = cmd
        sc["steps"].append(st)
    return sc


def load_scenario(path):
    path = Path(path)
    if not path.exists():
        if path.resolve() == DEFAULT_SCENARIO.resolve():
            save_scenario(default_oracle_scenario(), path)
            example = SCENARIO_DIR / "openstack-powershell.json"
            if not example.exists():
                save_scenario(default_powershell_scenario(), example)
            print(f"Created {path} and {example}")
        else:
            raise FileNotFoundError(path)
    with open(path, encoding="utf-8") as fh:
        return normalize(json.load(fh))


def save_scenario(sc, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    out = copy.deepcopy(sc)
    for st in out.get("steps", []):  # keep files short: no bubble keys when unused
        if st.get("type") != "bubble" and not st.get("bubble"):
            for f in BUBBLE_FIELDS:
                st.pop(f.key, None)
        if not st.get("speech"):
            for f in SPEECH_FIELDS:
                st.pop(f.key, None)
        if not st.get(DOTS_FIELD.key):
            st.pop(DOTS_FIELD.key, None)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2, ensure_ascii=False)


# --------------------------------------------------------------------------
# Console menu
# --------------------------------------------------------------------------
def fmt_value(f, value):
    if f.kind == "bool":
        return "yes" if value else "no"
    if f.kind == "list":
        return " | ".join(value or [])
    return "" if value is None else str(value)


def prompt_value(f, current):
    """Ask a new value for field f. Enter keeps it, '-' empties a text field."""
    choices = f" ({'/'.join(f.choices)})" if f.choices else (" (y/n)" if f.kind == "bool"
                                                              else "")
    while True:
        raw = input(f"  {f.label}{choices} [{fmt_value(f, current)}]: ").strip()
        if raw == "":
            return current
        try:
            if raw == "-" and f.kind in ("str", "list"):
                return [] if f.kind == "list" else ""
            if f.kind == "int":
                return int(raw)
            if f.kind == "float":
                return float(raw)
            if f.kind == "bool":
                if raw.lower() in ("y", "yes", "o", "oui", "true", "1"):
                    return True
                if raw.lower() in ("n", "no", "non", "false", "0"):
                    return False
                raise ValueError
            if f.kind == "choice":
                if raw in f.choices:
                    return raw
                if raw.isdigit() and 1 <= int(raw) <= len(f.choices):
                    return f.choices[int(raw) - 1]
                raise ValueError
            if f.kind == "list":
                return [s.strip() for s in raw.split("|") if s.strip()]
            return raw
        except ValueError:
            print("    invalid value, try again")


def edit_fields(d, fields):
    for f in fields:
        d[f.key] = prompt_value(f, d.get(f.key, f.default))


def short(text, n=70):
    text = str(text)
    return text if len(text) <= n else text[: n - 3] + "..."


def describe_step(st):
    t = st["type"]
    if t == "ask":
        s = f'"{short(st["text"])}"'
    elif t == "type":
        s = f'{st["selector"] or "(focused)"} <- ' + ("<secret asked at run time>" if st["secret"]
                                        else f'"{short(st["text"], 40)}"')
        s += " + Enter" if st["press_enter"] else ""
    elif t == "key":
        s = st["keys"]
    elif t == "wait_for":
        s = f'{st["selector"]}  (max {st["timeout"]} s)'
    elif t == "click":
        s = st["selector"] + ("  + wait until the page stops changing"
                              if st["wait_answer"] else "")
    elif t == "select":
        s = f'{st["selector"]} = "{short(st["option"], 40)}"'
    elif t == "scroll":
        s = f'{st["selector"] or "page"} ({st["seconds"]} s)'
    elif t == "goto":
        s = st["url"]
    elif t == "run":
        s = short(st["command"])
    elif t == "secret":
        s = f'{short(st["command"], 50)}  ({st["prompt"]} asked at run time)'
    elif t == "manual":
        cond = {"enter": "press Enter in this console",
                "url": f"URL contains {st['value']}" if st["value"] else "target URL loaded",
                "selector": f"{st['value']} visible"}[st["until"]]
        s = f"{short(st['message'], 50)}  -> until {cond}"
    elif t == "wait":
        s = f"{st['seconds']} s"
    elif t == "title":
        s = f'"{short(st["text"], 50)}"  ({st["seconds"]} s)'
        if st.get("typewriter"):
            s += f'  [typewriter {st["typewriter_ms"]} ms/char]'
    elif t == "bubble":
        s = f'"{short(st["text"], 50)}"' + (f' -> {st["target"]}' if st["target"] else "")
        if st["target"] and st["target_to_skip"] > 0:
            s += f' (#{st["target_to_skip"] + 1})'
        if st["x"] >= 0 or st["y"] >= 0:
            s += f'  @({st["x"] if st["x"] >= 0 else "auto"},{st["y"] if st["y"] >= 0 else "auto"})'
        s += f'  ({st["seconds"]} s)'
    else:
        s = ""
    if t != "bubble" and st.get("bubble"):
        s += f'  [bubble: "{short(st["bubble"], 40)}"]'
    if st.get("speech"):
        s += f'  [speech {st["speech_voice"]}: "{short(st["speech"], 40)}"]'
    if st.get(DOTS_FIELD.key) is True:
        s += "  [dots]"
    return s


def show(sc, path, dirty):
    t = sc["target"]
    print("\n" + "=" * 78)
    print(f" Scenario: {path}" + ("   (modified, not saved)" if dirty else ""))
    if t["type"] == WEB:
        print(f" Target  : web  {t['url']}")
    elif t["type"] == VSCODE:
        where = f"wsl:{t['wsl_distro'] or 'default'}" if t["remote"] == "wsl" else "local"
        print(f" Target  : vscode  {where}  {t['folder']}")
    else:
        print(f" Target  : {t['type']}  (cwd: {t['cwd']})")
    o = sc["output"]
    outs = [x for x, on in ((".mp4", o["mp4"]), (".gif", o["gif"])) if on]
    print(f" Output  : videos/{o['name']}_<datetime>{' + '.join(outs)}  {o['width']}x{o['height']}")
    print("-" * 78)
    if not sc["steps"]:
        print("  (no steps - use 'a' to add one)")
    for i, st in enumerate(sc["steps"], 1):
        flags = " [hidden]" if st["hide"] else ""
        if t["type"] not in STEP_TYPES[st["type"]]["targets"]:
            flags += f" [!not for {t['type']}: skipped]"
        print(f" {i:>2}. {st['type']:<7} {describe_step(st)}{flags}")
    print("-" * 78)
    print(" r run | a [N] add | e N edit | d N delete | m N M move | c N copy |"
          " h N hide/show")
    print(" t target | o timing & output | i FILE import lines | s [FILE] save |"
          " l FILE load | n new | q quit")


def choose_step_type(target_type):
    types = [k for k, v in STEP_TYPES.items() if target_type in v["targets"]]
    for i, k in enumerate(types, 1):
        print(f"   {i}. {k:<7} {STEP_TYPES[k]['help']}")
    raw = input("  Step type (number or name): ").strip()
    if raw.isdigit() and 1 <= int(raw) <= len(types):
        return types[int(raw) - 1]
    return raw if raw in types else None


def edit_target(sc):
    t = sc["target"]
    t["type"] = prompt_value(F("type", "Target type", "choice", WEB, list(TARGET_TYPES)),
                             t["type"])
    edit_fields(t, TARGET_FIELDS[target_group(t["type"])])


def parse_index(arg, sc, allow_end=False):
    try:
        n = int(arg)
    except (TypeError, ValueError):
        return None
    limit = len(sc["steps"]) + (1 if allow_end else 0)
    return n - 1 if 1 <= n <= limit else None


def menu(path):
    path = Path(path)
    sc = load_scenario(path)
    dirty = False
    while True:
        show(sc, path, dirty)
        try:
            cmd, _, arg = input("> ").strip().partition(" ")
        except EOFError:
            return
        args = arg.split()
        cmd = cmd.lower()
        steps = sc["steps"]
        try:
            if cmd == "q":
                if dirty and input("  Unsaved changes. Save first? (y/n) ").lower().startswith("y"):
                    save_scenario(sc, path)
                return
            elif cmd == "r":
                if dirty and input("  Save the scenario before running? (y/n) ").lower().startswith("y"):
                    save_scenario(sc, path)
                    dirty = False
                run_scenario(sc)
            elif cmd == "a":
                pos = parse_index(args[0], sc, allow_end=True) if args else len(steps)
                if pos is None:
                    print("  ! invalid position")
                    continue
                st_type = choose_step_type(sc["target"]["type"])
                if not st_type:
                    print("  ! unknown step type")
                    continue
                st = new_step(st_type)
                edit_fields(st, step_fields(st_type))
                steps.insert(pos, st)
                dirty = True
            elif cmd in ("e", "d", "c", "h"):
                i = parse_index(args[0] if args else None, sc)
                if i is None:
                    print("  ! give a valid step number, e.g. 'e 2'")
                    continue
                if cmd == "e":
                    print(f"  Editing step {i + 1} ({steps[i]['type']}) - Enter keeps "
                          "the value, '-' empties it")
                    edit_fields(steps[i], step_fields(steps[i]["type"]))
                elif cmd == "d":
                    steps.pop(i)
                elif cmd == "c":
                    steps.insert(i + 1, copy.deepcopy(steps[i]))
                else:
                    steps[i]["hide"] = not steps[i]["hide"]
                dirty = True
            elif cmd == "m":
                i = parse_index(args[0] if args else None, sc)
                j = parse_index(args[1] if len(args) > 1 else None, sc)
                if i is None or j is None:
                    print("  ! usage: m FROM TO, e.g. 'm 5 2'")
                    continue
                steps.insert(j, steps.pop(i))
                dirty = True
            elif cmd == "t":
                edit_target(sc)
                dirty = True
            elif cmd == "o":
                print("  -- Timing --")
                edit_fields(sc["timing"], TIMING_FIELDS)
                print("  -- Output --")
                edit_fields(sc["output"], OUTPUT_FIELDS)
                dirty = True
            elif cmd == "i":
                if not arg:
                    print("  ! usage: i FILE  (one question / command per line, "
                          "# = comment)")
                    continue
                kind = "ask" if sc["target"]["type"] in PAGES else "run"
                key = "text" if kind == "ask" else "command"
                n = 0
                for line in Path(arg.strip('"')).read_text(encoding="utf-8").splitlines():
                    if line.strip() and not line.lstrip().startswith("#"):
                        st = new_step(kind)
                        st[key] = line.strip()
                        steps.append(st)
                        n += 1
                print(f"  {n} '{kind}' steps imported")
                dirty = dirty or n > 0
            elif cmd == "s":
                if arg:
                    path = Path(arg.strip('"'))
                save_scenario(sc, path)
                dirty = False
                print(f"  saved to {path}")
            elif cmd == "l":
                if not arg:
                    print("  ! usage: l FILE")
                    continue
                if dirty and not input("  Discard unsaved changes? (y/n) ").lower().startswith("y"):
                    continue
                path = Path(arg.strip('"'))
                sc, dirty = load_scenario(path), False
            elif cmd == "n":
                if dirty and not input("  Discard unsaved changes? (y/n) ").lower().startswith("y"):
                    continue
                name = input("  New scenario file name (e.g. my-demo): ").strip() or "new"
                path = SCENARIO_DIR / (name if name.endswith(".json") else name + ".json")
                sc = normalize({})
                edit_target(sc)
                sc["output"]["name"] = path.stem
                dirty = True
            elif cmd:
                print("  ! unknown command")
        except KeyboardInterrupt:
            print("\n  (cancelled)")
        except (OSError, ValueError) as e:
            print(f"  ! {e}")


# --------------------------------------------------------------------------
# Run helpers
# --------------------------------------------------------------------------
Segment = namedtuple("Segment", "start end hidden kind speech voice index batch",
                 defaults=("", "female", None, False))
# a title card needs no lead-in, but the overlay takes a moment to reach the
# recording: cut this much after the title step starts
TITLE_RENDER_LAG = 0.3


def collect_secrets(sc):
    """Ask every secret before the recording starts. Returns {step index: value}."""
    secrets = {}
    for i, st in enumerate(sc["steps"]):
        if sc["target"]["type"] not in STEP_TYPES[st["type"]]["targets"]:
            continue
        if st["type"] == "secret":
            secrets[i] = getpass.getpass(f"  Step {i + 1} - {st['prompt']}: ")
        elif st["type"] == "type" and st["secret"]:
            secrets[i] = getpass.getpass(f"  Step {i + 1} - value for {st['selector']}: ")
    return secrets


def wait_for_enter(message, idle):
    """Wait for Enter in the console while idle() keeps the browser alive."""
    done = threading.Event()

    def reader():
        try:
            input(f"    {message}\n    >>> press Enter here to continue... ")
        except EOFError:
            pass
        done.set()

    threading.Thread(target=reader, daemon=True).start()
    while not done.is_set():
        idle()


HIDE_WEBDRIVER_SCRIPT = (
    "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
)


def browser_launch_kwargs(o):
    """Arguments for chromium.launch, without automation signals."""
    kwargs = {
        "headless": HEADLESS,
        "ignore_default_args": ["--enable-automation"],
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    if o["browser_path"] and Path(o["browser_path"]).exists():
        kwargs["executable_path"] = o["browser_path"]
    return kwargs


def context_kwargs(sc):
    """Arguments for browser.new_context."""
    o = sc["output"]
    viewport = {"width": o["width"], "height": o["height"]}
    return {
        "viewport": viewport,
        "record_video_dir": str(VIDEO_DIR),
        "record_video_size": viewport,
        "ignore_https_errors": bool(sc["target"].get("ignore_https_errors", True)),
    }


def launch_browser(p, sc):
    browser = p.chromium.launch(**browser_launch_kwargs(sc["output"]))
    context = browser.new_context(**context_kwargs(sc))
    context.add_init_script(HIDE_WEBDRIVER_SCRIPT)
    return browser, context


class Cuts(list):
    """Intervals to cut from the video, plus the narration cues:
    cues = [(seconds in the final video, text, voice), ...].
    cue_meta[i] = (step index, effective speaker_ai_batch flag) for cues[i]."""
    cues = ()
    cue_meta = ()


def video_time(t, cuts):
    """Position in the final video of the recording time t (s)."""
    return t - sum(max(0.0, min(b, t) - a) for a, b in cuts)


def compute_cuts(t0, segments):
    """Video intervals (s, relative to the recording start) to remove:
    everything before the first visible step (except 1 s of lead-in, or none
    when it is a title card, so the video starts on it) + hidden steps."""
    visible = [s for s in segments if not s.hidden]
    if not visible:
        return Cuts()
    cuts = []
    first = visible[0].start - t0
    if visible[0].kind == "title":
        cuts.append((0.0, first + TITLE_RENDER_LAG))
    elif first > 1:
        cuts.append((0.0, first - 1))
    cuts += [(max(s.start - t0, 0.0), s.end - t0) for s in segments if s.hidden]
    cuts = sorted((a, b) for a, b in cuts if b > a)
    merged = []
    for a, b in cuts:
        if merged and a <= merged[-1][1] + 0.05:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    result = Cuts(merged)
    result.cues = [(max(0.0, video_time(s.start - t0, merged)), s.speech, s.voice)
                   for s in visible if s.speech.strip()]
    result.cue_meta = [(s.index, s.batch) for s in visible if s.speech.strip()]
    return result


def run_scenario(sc):
    ttype = sc["target"]["type"]
    skipped = [i + 1 for i, st in enumerate(sc["steps"])
               if ttype not in STEP_TYPES[st["type"]]["targets"]]
    if skipped:
        print(f"  ! steps {skipped} do not apply to a {ttype} target and will be skipped")
    if not any(not st["hide"] for st in sc["steps"]):
        print("  ! no visible step: nothing to record")
        return
    secrets = collect_secrets(sc)
    VIDEO_DIR.mkdir(exist_ok=True)
    # e.g. videos/demo_2026-11-25_14-30-05.mp4 - each run gets its own files
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    base = VIDEO_DIR / f"{sc['output']['name']}_{stamp}"
    raw = base.with_name(base.name + "_raw.webm")
    runner = {WEB: run_web, VSCODE: run_vscode}.get(ttype, run_terminal)
    if ttype == VSCODE:
        raw = raw.with_suffix(".mkv")  # encoded live from the DevTools screencast
    print("\n>>> Recording - Ctrl+C stops the scenario and keeps what was recorded\n")
    cuts = runner(sc, secrets, raw)
    if raw.exists():
        convert(raw, cuts, sc["output"], base)
    else:
        print("!!! No video recorded.")


def run_steps(sc, execute, page_of=None):
    """Run every applicable step with execute(index, step); return the segments.

    page_of() returns the page currently recorded: it is used to show the
    speech bubble attached to a step while the step runs.
    """
    segments = []
    ttype = sc["target"]["type"]
    steps = sc["steps"]
    try:
        for i, st in enumerate(steps):
            if ttype not in STEP_TYPES[st["type"]]["targets"]:
                continue
            tag = " (hidden)" if st["hide"] else ""
            print(f">>> [{i + 1}/{len(steps)}] {st['type']}: {describe_step(st)}{tag}")
            start = time.time()
            first_page = page_of() if page_of else None
            bubble = step_bubble_start(first_page, st)
            dots = step_dots_start(first_page, st)
            try:
                execute(i, st)
            except PlaywrightError as e:
                print(f"    ! error on this step, continuing: {short(e, 300)}")
            finally:
                try:
                    if bubble:
                        step_bubble_end(first_page, page_of(), st)
                finally:
                    if dots:
                        step_dots_refresh(page_of())
                        step_dots_end(dots, first_page, page_of())
            segments.append(Segment(start, time.time(), st["hide"], st["type"],
                                    st.get("speech", ""), st.get("speech_voice", "female"),
                                    i, effective_batch_flag(st, sc["output"])))
    except KeyboardInterrupt:
        print("\n>>> Stopped by user - exporting what was recorded")
    except TimeoutError as e:
        print(f"\n!!! {e} - stopping the scenario")
    return segments


# --------------------------------------------------------------------------
# Web target
# --------------------------------------------------------------------------
def url_matches(page_url, value, target_url):
    if value:
        return value in page_url
    cur, tgt = urlparse(page_url), urlparse(target_url)
    return (cur.hostname == tgt.hostname
            and cur.path.rstrip("/").startswith(tgt.path.rstrip("/")))


def search_frames(page, all_frames, skip_main=False):
    """Frames to look into: the page only, or (VS Code) the webviews first."""
    if not all_frames:
        return [page.main_frame]
    frames = [f for f in page.frames if f != page.main_frame]
    return frames if skip_main else frames + [page.main_frame]


def find_input(page, selectors, all_frames=False, skip_main=False):
    """Return the first visible + enabled chat input locator, or None."""
    for frame in search_frames(page, all_frames, skip_main):
        for sel in selectors:
            try:
                loc = frame.locator(sel)
                for i in range(loc.count()):
                    el = loc.nth(i)
                    if el.is_visible() and el.is_enabled():
                        return el
            except PlaywrightError:
                continue  # frame detached / navigating
    return None


def answer_count(page, selector):
    if not selector:
        return 0
    try:
        return page.locator(selector).count()
    except PlaywrightError:
        return 0


def body_text(page, all_frames=False):
    parts = []
    for frame in search_frames(page, all_frames):
        try:
            parts.append(frame.locator("body").inner_text(timeout=5000))
        except PlaywrightError:
            pass
    return "\n".join(parts)


def wait_for_answer(page, sc, previous_count, previous_text, scroll=True):
    """Wait until a new answer appears and its text stops changing (streaming done).
    Uses answer_selector when it matches, otherwise watches the whole page text
    (VS Code: the workbench and its webviews)."""
    tm, sel = sc["timing"], sc["target"]["answer_selector"]
    all_frames = sc["target"]["type"] == VSCODE
    deadline = time.time() + tm["max_wait_per_answer"]
    use_selector = None
    last_text, stable_since, started = None, time.time(), False
    while time.time() < deadline:
        if use_selector is None:
            if answer_count(page, sel) > previous_count:
                use_selector = True
            elif body_text(page, all_frames) != previous_text:
                use_selector = answer_count(page, sel) > previous_count
        if use_selector:
            try:
                text = page.locator(sel).last.inner_text(timeout=5000)
            except PlaywrightError:
                text = ""
        else:
            text = body_text(page, all_frames)
        if text != last_text:
            if last_text is not None:
                started = True
            last_text, stable_since = text, time.time()
        elif started and time.time() - stable_since >= tm["answer_stable_for"]:
            return True
        if scroll:
            page.mouse.wheel(0, 2000)  # keep the newest text in view
        page.wait_for_timeout(300)
    print(f"    ! no complete answer after {tm['max_wait_per_answer']}s, moving on")
    return False


def page_executor(sc, secrets, context, state):
    """Step runner shared by the web and VS Code targets.
    state["page"] = current page, state["recorded"] = page shown in the video.
    Returns execute(index, step)."""
    t, tm = sc["target"], sc["timing"]
    delay = tm["typing_delay_ms"]
    vscode = t["type"] == VSCODE

    def idle():
        pages = [pg for pg in context.pages if not pg.is_closed()]
        if pages:
            pages[0].wait_for_timeout(300)
        else:
            time.sleep(0.3)

    def switch_to(pg):
        if pg is not state["page"]:
            print(f"    -> continuing in tab {pg.url}")
        state["page"] = pg
        pg.bring_to_front()

    def manual(st):
        print(f"    {st['message']}")
        if st["until"] == "enter":
            wait_for_enter("When done:", idle)
            live = [pg for pg in context.pages if not pg.is_closed()]
            if state["page"].is_closed() and live:
                switch_to(live[-1])
            return
        timeout = tm["manual_timeout"]
        deadline = time.time() + timeout if timeout else None
        matched_since, last_urls = {}, None
        print("    (waiting automatically" + ("" if vscode else ", every tab is watched") + ")")
        while True:
            pages = [state["page"]] if vscode else \
                [pg for pg in context.pages if not pg.is_closed()]
            urls = [pg.url for pg in pages]
            if urls != last_urls and not vscode:
                print("    open tabs:", urls)
                last_urls = urls
            for pg in pages:
                try:
                    if st["until"] == "url":
                        ok = url_matches(pg.url, st["value"], t["url"])
                    else:
                        ok = pg.locator(st["value"]).first.is_visible()
                except PlaywrightError:
                    ok = False  # page is navigating, retry
                if not ok:
                    matched_since.pop(pg, None)
                    continue
                # must stay matched 2 s (ignores JS redirects to the login page)
                if time.time() - matched_since.setdefault(pg, time.time()) >= 2:
                    switch_to(pg)
                    return
            if deadline and time.time() > deadline:
                raise TimeoutError(f"manual step not completed after {timeout}s")
            idle()

    def ask(st):
        page = state["page"]
        chat_input, end = None, time.time() + 30
        while not chat_input and time.time() < end:
            # VS Code: chat UIs are webviews (iframes), the workbench has many other
            # text fields: look in the webviews only for the first 10 s
            webviews_only = vscode and time.time() < end - 20
            chat_input = find_input(page, t["input_selectors"], vscode, webviews_only)
            if not chat_input:
                page.wait_for_timeout(500)
        if not chat_input:
            print("    ! no chat input found (check input_selectors in 't')")
            return
        previous_count = answer_count(page, t["answer_selector"])
        chat_input.click()
        chat_input.press_sequentially(st["text"], delay=delay)
        previous_text = body_text(page, vscode)
        page.wait_for_timeout(500)
        if t["send_selector"]:
            page.click(t["send_selector"])
        else:
            chat_input.press("Enter")
        wait_for_answer(page, sc, previous_count, previous_text, scroll=not vscode)
        page.wait_for_timeout(tm["pause_after_step"] * 1000)

    def execute(i, st):
        if not st["hide"] and state["recorded"] is None:
            state["recorded"] = state["page"]
        page, kind = state["page"], st["type"]
        if kind == "manual":
            manual(st)
        elif kind == "ask":
            ask(st)
        elif kind == "type":
            text = secrets.get(i, st["text"])
            previous_count = answer_count(page, t["answer_selector"])
            previous_text = body_text(page, vscode)
            if st["selector"]:
                field = page.locator(st["selector"]).first
                field.click()
                field.press_sequentially(text, delay=delay)
                if st["press_enter"]:
                    field.press("Enter")
            else:  # type in the focused element (e.g. after a shortcut)
                page.keyboard.type(text, delay=delay)
                if st["press_enter"]:
                    page.keyboard.press("Enter")
            if st["wait_answer"]:
                wait_for_answer(page, sc, previous_count, previous_text, scroll=not vscode)
            page.wait_for_timeout(800)
        elif kind == "key":
            for key in st["keys"].split():
                page.keyboard.press(key)
                page.wait_for_timeout(300)
            page.wait_for_timeout(800)
        elif kind == "click":
            previous_count = answer_count(page, t["answer_selector"])
            previous_text = body_text(page, vscode)
            page.locator(st["selector"]).first.click()
            if st["wait_answer"]:
                wait_for_answer(page, sc, previous_count, previous_text, scroll=False)
            page.wait_for_timeout(800)
        elif kind == "wait_for":
            page.locator(st["selector"]).first.wait_for(state="visible",
                                                        timeout=st["timeout"] * 1000)
            page.wait_for_timeout(500)
        elif kind == "select":
            field = page.locator(st["selector"]).first
            field.scroll_into_view_if_needed()
            field.select_option(label=st["option"])
            page.wait_for_timeout(800)
        elif kind == "scroll":
            page.evaluate(SCROLL_JS, [st["selector"], st["seconds"] * 1000])
            page.wait_for_timeout(tm["pause_after_step"] * 1000)
        elif kind == "goto":
            page.goto(st["url"])
        elif kind == "title":
            show_title(page, st)
        elif kind == "bubble":
            bubble_step(page, st)
        elif kind == "wait":
            page.wait_for_timeout(st["seconds"] * 1000)
        if state["recorded"] is not None and state["page"] is not state["recorded"]:
            print("    ! the demo moved to another tab: only the first tab "
                  "is in the video")

    return execute


def run_web(sc, secrets, raw):
    t = sc["target"]
    created = {}  # page -> time its video started

    with sync_playwright() as p:
        browser, context = launch_browser(p, sc)
        context.on("page", lambda pg: created.setdefault(pg, time.time()))
        state = {"page": context.new_page(), "recorded": None}
        created.setdefault(state["page"], time.time())
        execute = page_executor(sc, secrets, context, state)

        segments = []
        try:
            if t["url"]:
                try:
                    state["page"].goto(t["url"])  # may redirect to a login page
                except PlaywrightError as e:
                    print(f"    ! could not open {t['url']}: {short(e, 200)}")
            segments = run_steps(sc, execute, lambda: state["page"])
        finally:
            recorded = state["recorded"]
            video = recorded.video if recorded else None
            context.close()  # finalizes all .webm files
            if video:
                video.save_as(str(raw))
            browser.close()
        # remove the other tabs' videos (login pages, credentials typed)
        for f in VIDEO_DIR.glob("*.webm"):
            if f != raw and f.name.endswith(".webm") and not f.name.endswith("_raw.webm"):
                f.unlink(missing_ok=True)
        t0 = created.get(recorded, segments[0].start if segments else 0)
        return compute_cuts(t0, segments)


# --------------------------------------------------------------------------
# VS Code target (Electron window driven over the DevTools protocol)
# --------------------------------------------------------------------------
# Settings of the demo profile, written once (edit the file afterwards):
# no welcome page, trust prompt, tips, release notes, Copilot chat...
DEMO_VSCODE_SETTINGS = {
    "security.workspace.trust.enabled": False,
    "workbench.startupEditor": "none",
    "workbench.tips.enabled": False,
    "workbench.enableExperiments": False,
    "workbench.secondarySideBar.defaultVisibility": "hidden",
    "window.restoreWindows": "none",
    "update.mode": "none",
    "update.showReleaseNotes": False,
    "extensions.autoUpdate": False,
    "extensions.ignoreRecommendations": True,
    "telemetry.telemetryLevel": "off",
    "chat.disableAIFeatures": True,
}


def find_code_exe(path):
    if path and path.lower() != "auto":
        return path if Path(path).exists() else None
    candidates = []
    cli = shutil.which("code")  # ...\Microsoft VS Code\bin\code.cmd
    if cli:
        candidates.append(Path(cli).resolve().parent.parent / "Code.exe")
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" /
                          "Microsoft VS Code" / "Code.exe")
    if os.environ.get("ProgramFiles"):
        candidates.append(Path(os.environ["ProgramFiles"]) / "Microsoft VS Code" / "Code.exe")
    return next((str(c) for c in candidates if c.exists()), None)


def vscode_env():
    """Environment without the variables of a VS Code we may be running in."""
    return {k: v for k, v in os.environ.items()
            if not k.startswith("VSCODE_") and k != "ELECTRON_RUN_AS_NODE"}


def code_cli(exe, ext_dir, *args):
    cli = Path(exe).parent / "bin" / ("code.cmd" if os.name == "nt" else "code")
    return subprocess.run([str(cli), "--extensions-dir", str(ext_dir), *args],
                          capture_output=True, text=True, env=vscode_env(), timeout=300)


def print_output(r):
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    if out:
        print("    | " + out.replace("\n", "\n    | "))


def fix_line_endings(ext_dir):
    """The Remote - WSL extension runs its scripts/*.sh inside Linux: with CRLF
    line endings (git core.autocrlf on a committed profile) they fail with
    "/usr/bin/env: 'sh\\r'" and VS Code only says "WSL Daemon exited with code 0"."""
    for script in ext_dir.glob("ms-vscode-remote.remote-wsl-*/scripts/*.sh"):
        content = script.read_bytes()
        if b"\r\n" in content:
            script.write_bytes(content.replace(b"\r\n", b"\n"))
            print(f"    fixed CRLF line endings in {script.name}")


def prepare_vscode(t, exe, profile):
    """Demo profile (settings, Remote - WSL extension), extensions to uninstall.
    Returns (user data dir, extensions dir)."""
    data, ext_dir = profile / "data", profile / "extensions"
    settings = data / "User" / "settings.json"
    if not settings.exists():
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(json.dumps(DEMO_VSCODE_SETTINGS, indent=2), encoding="utf-8")
        print(f"    demo VS Code profile created in {profile}")
    ext_dir.mkdir(parents=True, exist_ok=True)
    if t["remote"] == "wsl" and not any(ext_dir.glob("ms-vscode-remote.remote-wsl-*")):
        print("    installing the Remote - WSL extension in the demo profile...")
        print_output(code_cli(exe, ext_dir, "--install-extension",
                              "ms-vscode-remote.remote-wsl"))
    if t["remote"] == "wsl":
        fix_line_endings(ext_dir)
    ids = [e for e in t["uninstall_first"] if e]
    if ids:
        print(f"    uninstalling {', '.join(ids)} (the demo installs it again)")
        if t["remote"] == "wsl":
            # all VS Code servers of the distribution share ~/.vscode-server/extensions
            script = ('for s in ~/.vscode-server/bin/*/bin/code-server '
                      '~/.vscode-server/cli/servers/*/server/bin/code-server; do '
                      '[ -x "$s" ] || continue; for e in "$@"; do '
                      '"$s" --uninstall-extension "$e"; done; break; done')
            distro = ["-d", t["wsl_distro"]] if t["wsl_distro"] else []
            print_output(subprocess.run(["wsl.exe", *distro, "-e", "bash", "-c", script,
                                         "_", *ids],
                                        capture_output=True, text=True, timeout=300))
        else:
            print_output(code_cli(exe, ext_dir, *[a for e in ids
                                                  for a in ("--uninstall-extension", e)]))
    return data, ext_dir


def free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def launch_vscode(p, sc):
    """Start VS Code with a DevTools port and connect Playwright to its window.
    Returns (process, browser, workbench page)."""
    t, o = sc["target"], sc["output"]
    exe = find_code_exe(t["code_path"])
    if not exe:
        raise RuntimeError("VS Code not found (set 'code_path' in the target)")
    profile = Path(t["profile_dir"] or "vscode-demo-profile")
    profile = profile if profile.is_absolute() else SCRIPT_DIR / profile
    data, ext_dir = prepare_vscode(t, exe, profile)
    port = free_port()
    args = [exe, f"--remote-debugging-port={port}", f"--user-data-dir={data}",
            f"--extensions-dir={ext_dir}", "--new-window", "--skip-welcome",
            "--skip-release-notes", "--disable-workspace-trust"]
    if t["folder"]:
        if t["remote"] == "wsl":
            distro = t["wsl_distro"] or subprocess.run(
                ["wsl.exe", "-e", "sh", "-c", "echo $WSL_DISTRO_NAME"],
                capture_output=True, text=True, timeout=120).stdout.strip()
            folder = "/" + t["folder"].lstrip("/")
            args += ["--folder-uri", f"vscode-remote://wsl+{distro}{folder}"]
        else:
            args.append(t["folder"])
    print(f"    starting {' '.join(args)}")
    proc = subprocess.Popen(args, env=vscode_env(), stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    browser, deadline = None, time.time() + 90
    while not browser:
        try:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        except PlaywrightError:
            if time.time() > deadline or proc.poll() is not None:
                close_vscode(proc)
                raise RuntimeError("could not connect to VS Code (is another VS Code "
                                   "already using this profile_dir?)")
            time.sleep(1)
    page = None
    while not page:  # the workbench window, not the shared / utility processes
        page = next((pg for ctx in browser.contexts for pg in ctx.pages
                     if "workbench" in pg.url), None)
        if not page:
            if time.time() > deadline:
                raise RuntimeError("VS Code window not found")
            time.sleep(0.5)
    page.locator(".monaco-workbench").first.wait_for(timeout=60000)
    resize_window(page, o["width"], o["height"])
    return proc, browser, page


def resize_window(page, width, height):
    """Best effort: make the window content exactly the size of the video, so
    the recording fills the frame (no black bars) and stays sharp.

    VS Code's Electron does not implement Browser.getWindowForTarget, but it
    lets the page resize its own window. Whether resizeTo() sizes the content
    or the outer window depends on the platform: measure and correct."""
    try:
        page.evaluate("() => window.moveTo(40, 40)")
        ask = [width, height]
        for _ in range(3):
            page.evaluate("([w, h]) => window.resizeTo(w, h)", ask)
            page.wait_for_timeout(300)
            got = page.evaluate("() => [innerWidth, innerHeight]")
            if got == [width, height]:
                return
            ask = [a + t - g for a, t, g in zip(ask, (width, height), got)]
        print(f"    ! VS Code window content is {got[0]}x{got[1]} instead of "
              f"{width}x{height} (screen too small?): the video will have bars")
    except PlaywrightError as e:
        print(f"    ! could not resize the VS Code window: {short(e, 150)}")


class ScreencastRecorder:
    """Record a window Playwright did not open (VS Code) through the DevTools
    screencast. ffmpeg encodes it live at a constant frame rate: the last frame
    is repeated while the screen does not change."""

    def __init__(self, page, out_path, width, height, fps=25):
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            raise RuntimeError("ffmpeg is needed to record VS Code "
                               "(winget install ffmpeg, or pip install imageio-ffmpeg)")
        self.fps, self.frame, self.t0 = fps, None, None
        self.stopped = threading.Event()
        vf = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
              f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,format=yuv420p")
        self.proc = subprocess.Popen(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "image2pipe", "-c:v", "mjpeg", "-framerate", str(fps), "-i", "-",
             "-vf", vf, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
             str(out_path)], stdin=subprocess.PIPE)
        self.cdp = page.context.new_cdp_session(page)
        self.cdp.on("Page.screencastFrame", self._on_frame)
        self.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 90,
                                               "maxWidth": width, "maxHeight": height})
        self.thread = threading.Thread(target=self._writer, daemon=True)
        self.thread.start()

    def _on_frame(self, params):
        self.frame = base64.b64decode(params["data"])
        if self.t0 is None:
            self.t0 = time.time()
        try:
            self.cdp.send("Page.screencastFrameAck", {"sessionId": params["sessionId"]})
        except PlaywrightError:
            pass

    def _writer(self):
        written = 0
        while not self.stopped.is_set():
            if self.t0 is not None:
                due = int((time.time() - self.t0) * self.fps) + 1
                try:
                    while written < due:
                        self.proc.stdin.write(self.frame)
                        written += 1
                except OSError:
                    return
            time.sleep(0.5 / self.fps)

    def stop(self):
        try:
            self.cdp.send("Page.stopScreencast")
        except PlaywrightError:
            pass
        self.stopped.set()
        self.thread.join(timeout=5)
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        self.proc.wait(timeout=120)


def close_vscode(proc):
    if proc.poll() is not None:
        return
    if os.name == "nt":  # the whole tree: renderers, extension host...
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       capture_output=True)
    else:
        proc.terminate()


def run_vscode(sc, secrets, raw):
    o = sc["output"]
    with sync_playwright() as p:
        proc, browser, page = launch_vscode(p, sc)
        state = {"page": page, "recorded": None}
        execute = page_executor(sc, secrets, page.context, state)
        recorder, segments, t0 = None, [], None
        try:
            recorder = ScreencastRecorder(page, raw, o["width"], o["height"])
            segments = run_steps(sc, execute, lambda: state["page"])
        finally:
            if recorder:
                recorder.stop()
                t0 = recorder.t0
            browser.close()  # only disconnects from VS Code
            if sc["target"]["close_at_end"]:
                close_vscode(proc)
        if t0 is None:
            raw.unlink(missing_ok=True)
            return []
        return compute_cuts(t0, segments)


# --------------------------------------------------------------------------
# Terminal target (PowerShell / bash rendered in the browser)
# --------------------------------------------------------------------------
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\x1b[()][0-9A-B]")

SHELL_THEMES = {
    "powershell": dict(title="Windows PowerShell", prompt="PS {cwd}> ", bg="#012456",
                       fg="#eeedf0", p="#eeedf0", c="#f9f1a5"),
    "bash": dict(title="bash", prompt="user@demo:{cwd}$ ", bg="#1e1e1e", fg="#cccccc",
                 p="#16c60c", c="#ffffff"),
}

TERMINAL_HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
html,body{margin:0;height:100%;background:BG}
#win{position:absolute;inset:0;display:flex;flex-direction:column;background:BG}
#bar{height:32px;flex:none;background:#1f1f1f;color:#ddd;display:flex;align-items:center;
  padding:0 14px;font:13px "Segoe UI",Arial,sans-serif}
#bar .t{flex:1} #bar .w{letter-spacing:22px;color:#aaa}
#screen{flex:1;margin:0;padding:10px 14px;overflow:hidden;color:FG;
  font:FONTpx/1.35 "Cascadia Mono",Consolas,"Courier New",monospace;
  white-space:pre-wrap;word-break:break-all}
.p{color:PCOL} .c{color:CCOL}
#cur{display:inline-block;width:.6em;background:FG;animation:b 1s steps(1) infinite}
@keyframes b{50%{opacity:0}}
</style></head><body><div id="win"><div id="bar"><span class="t">TITLE</span>
<span class="w">&#8212;&#9744;&#10005;</span></div><pre id="screen"></pre></div>
<script>
const scr = document.getElementById('screen');
const cursor = document.createElement('span'); cursor.id = 'cur'; cursor.innerHTML = '&nbsp;';
let line;
function newLine() { line = document.createElement('span'); scr.appendChild(line); }
newLine();
window.term = {
  write(text, cls) {
    for (const part of text.split(/(\\r\\n|\\n|\\r)/)) {
      if (part === '\\n' || part === '\\r\\n') { line.appendChild(document.createTextNode('\\n')); newLine(); }
      else if (part === '\\r') { line.textContent = ''; }
      else if (part) { const s = document.createElement('span'); if (cls) s.className = cls;
                       s.textContent = part; line.appendChild(s); }
    }
    while (scr.childNodes.length > 3000) scr.removeChild(scr.firstChild);
    line.appendChild(cursor);
    scr.scrollTop = scr.scrollHeight;
  },
  clear() { scr.textContent = ''; newLine(); line.appendChild(cursor); },
};
term.write('', '');
</script></body></html>"""


def git_bash():
    git = shutil.which("git")
    candidates = [Path(git).resolve().parent.parent / "usr" / "bin" / "bash.exe"] if git else []
    candidates.append(Path(r"C:\Program Files\Git\usr\bin\bash.exe"))
    return next((str(c) for c in candidates if c.exists()), None)


def bash_command(t, cwd, profile):
    """Return (exe, argv) for the bash selected in the target."""
    choice = (t.get("shell_exe") or "auto").strip()
    user = (t.get("user") or "").strip()
    flags = ["--noediting", "-li"] if profile else ["--noprofile", "--norc"]
    if choice.lower() == "wsl":
        exe = shutil.which("wsl")
        args = [exe or "wsl.exe"]
        if t.get("wsl_distro"):
            args += ["-d", t["wsl_distro"]]
        if user:
            args += ["-u", user]
        return exe, args + ["--cd", str(cwd), "--", "bash", *flags]
    if choice.lower() == "git":
        exe = git_bash()
    elif choice.lower() == "auto":
        exe = shutil.which("bash")
    else:
        exe = choice if Path(choice).exists() else shutil.which(choice)
    if user and os.name != "nt":
        return exe, ["sudo", "-u", user, "--", exe, *flags]
    if user:
        print(f"    ! 'user' is only used with shell_exe = wsl (or on Linux), ignored")
    return exe, [exe, *flags]


class Shell:
    """A persistent PowerShell / bash process. Each command is followed by a
    marker echo, so we know exactly when it has finished (and the new cwd)."""

    def __init__(self, kind, cwd, target=None):
        self.kind = kind
        t = target or {}
        profile = bool(t.get("load_profile"))
        env = dict(os.environ)
        if kind == "powershell":
            exe = shutil.which("pwsh") or shutil.which("powershell")
            args = [exe, "-NoLogo", *([] if profile else ["-NoProfile"]),
                    "-ExecutionPolicy", "Bypass", "-Command", "-"]
        else:
            exe, args = bash_command(t, cwd, profile)
            env["CHERE_INVOKING"] = "1"  # Git Bash login shell: stay in cwd, not $HOME
        if not exe:
            raise RuntimeError(f"{kind} not found (check 'shell_exe' in the target)")
        print(f"    shell: {' '.join(args)}")
        if kind == "powershell" and os.name == "nt":
            # Python tools (openstack CLI...) print in the same code page as PowerShell
            env.setdefault("PYTHONIOENCODING", f"cp{ctypes.windll.kernel32.GetConsoleOutputCP() or ctypes.windll.kernel32.GetOEMCP()}")
        else:
            env.setdefault("PYTHONIOENCODING", "utf-8")
        self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, cwd=str(cwd), env=env)
        self.q = queue.Queue()
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.buf, self.marker, self.cwd = "", None, str(cwd)
        self.stdin_encoding = "utf-8"
        threading.Thread(target=self._reader, daemon=True).start()
        if kind == "powershell":
            # Windows PowerShell reads stdin / writes stdout in the console code
            # pages (e.g. cp850), whatever [Console]::OutputEncoding says
            cps = self.run_silent("[Console]::InputEncoding.CodePage; "
                                  "[Console]::OutputEncoding.CodePage").split()
            if len(cps) == 2 and all(c.isdigit() for c in cps):
                try:
                    self.stdin_encoding = codecs.lookup(f"cp{cps[0]}").name
                    self.decoder = codecs.getincrementaldecoder(f"cp{cps[1]}")(
                        errors="replace")
                except LookupError:
                    pass
            self.run_silent("$ProgressPreference = 'SilentlyContinue'")
        else:
            # an interactive shell (-i, needed so ~/.bashrc is read) prints its
            # prompt on stderr: blank it (also after a venv "activate" changes it),
            # and disable "!" history expansion
            self.run_silent("stty -echo 2>/dev/null; "
                            "PS1=''; PS2=''; PROMPT_COMMAND=\"PS1=''\"; set +H 2>/dev/null; "
                            "export TERM=dumb", timeout=120)

    def _reader(self):
        while True:
            data = self.proc.stdout.read1(4096)
            if not data:
                self.q.put(None)
                return
            self.q.put(data)

    def start(self, command):
        self.marker = f"__DEMO_DONE_{uuid.uuid4().hex[:10]}__"
        # split in the command text, so a shell echoing its input (WSL gives
        # bash a pseudo-terminal) is not mistaken for the end marker
        m1, m2 = self.marker[:7], self.marker[7:]
        if self.kind == "powershell":
            end = f'Write-Output ("{m1}" + "{m2}" + (Get-Location).Path)'
        else:
            end = f'echo "{m1}""{m2}$PWD"'
        self.proc.stdin.write((command + "\n" + end + "\n").encode(self.stdin_encoding,
                                                                    errors="replace"))
        self.proc.stdin.flush()

    def poll(self):
        """Return (new output text, finished)."""
        exited = False
        while True:
            try:
                data = self.q.get_nowait()
            except queue.Empty:
                break
            if data is None:
                exited = True
                break
            self.buf += self.decoder.decode(data)
        idx = self.buf.find(self.marker)
        if idx >= 0:
            nl = self.buf.find("\n", idx)
            if nl >= 0:
                text = self.buf[:idx]
                self.cwd = self.buf[idx + len(self.marker):nl].strip() or self.cwd
                self.buf = self.buf[nl + 1:]
                return ANSI_RE.sub("", text), True
            text, self.buf = self.buf[:idx], self.buf[idx:]
            return ANSI_RE.sub("", text), exited
        # keep back a possible beginning of the marker
        keep = 0
        for k in range(min(len(self.marker) - 1, len(self.buf)), 0, -1):
            if self.marker.startswith(self.buf[-k:]):
                keep = k
                break
        text = self.buf[: len(self.buf) - keep]
        self.buf = self.buf[len(self.buf) - keep:]
        if exited:
            text, self.buf = text + self.buf, ""
        return ANSI_RE.sub("", text), exited

    def run_silent(self, command, timeout=60):
        self.start(command)
        out, deadline = [], time.time() + timeout
        while time.time() < deadline:
            text, done = self.poll()
            out.append(text)
            if done:
                break
            time.sleep(0.05)
        return "".join(out)

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()


def run_terminal(sc, secrets, raw):
    t, tm = sc["target"], sc["timing"]
    theme = SHELL_THEMES[t["type"]]
    prompt_tpl = t["prompt"] or theme["prompt"]
    cwd = Path(t["cwd"] or ".")
    cwd = cwd if cwd.is_absolute() else (SCRIPT_DIR / cwd).resolve()
    print(f"    starting {t['type']} in {cwd}")
    shell = Shell(t["type"], cwd, t)

    html = TERMINAL_HTML
    for k, v in (("BG", theme["bg"]), ("FG", theme["fg"]), ("PCOL", theme["p"]),
                 ("CCOL", theme["c"]), ("FONT", str(t["font_size"]))):
        html = html.replace(k, v)
    html = html.replace("TITLE", (t["title"] or theme["title"])
                        .replace("&", "&amp;").replace("<", "&lt;"))

    with sync_playwright() as p:
        browser, context = launch_browser(p, sc)
        page = context.new_page()
        t0 = time.time()
        view = {"line_start": True}

        def write(text, cls=""):
            if text:
                page.evaluate("([t, c]) => term.write(t, c)", [text, cls])
                view["line_start"] = text.endswith("\n")

        def show_prompt(redraw=False):
            if redraw:
                write("\r")
            elif not view["line_start"]:
                write("\n")
            write(prompt_tpl.replace("{cwd}", shell.cwd), "p")

        def run_command(real, shown, hidden, timeout):
            old_cwd = shell.cwd
            if not hidden:
                for ch in shown:
                    write(ch, "c")
                    page.wait_for_timeout(tm["typing_delay_ms"])
                page.wait_for_timeout(400)
                write("\n")
            shell.start(real)
            deadline = time.time() + timeout
            while True:
                text, done = shell.poll()
                if text:
                    if hidden:
                        print("    | " + text.rstrip().replace("\n", "\n    | "))
                    else:
                        write(text)
                if done:
                    break
                if time.time() > deadline:
                    print(f"    ! still running after {timeout}s, moving on")
                    break
                page.wait_for_timeout(50)
            if hidden:
                if shell.cwd != old_cwd:
                    show_prompt(redraw=True)
                return
            show_prompt()
            page.wait_for_timeout(tm["pause_after_step"] * 1000)

        def execute(i, st):
            kind = st["type"]
            if kind == "run":
                run_command(st["command"], st["command"], st["hide"], st["timeout"])
            elif kind == "secret":
                real = st["command"].replace("{value}", secrets.get(i, ""))
                shown = st["command"].replace("{value}", "********")
                run_command(real, shown, st["hide"], 60)
            elif kind == "clear":
                page.evaluate("() => term.clear()")
                view["line_start"] = True
                show_prompt()
            elif kind == "manual":
                print(f"    {st['message']}")
                wait_for_enter("When done:", lambda: page.wait_for_timeout(300))
            elif kind == "title":
                show_title(page, st)
            elif kind == "bubble":
                bubble_step(page, st)
            elif kind == "wait":
                page.wait_for_timeout(st["seconds"] * 1000)

        try:
            page.set_content(html)
            show_prompt()
            page.wait_for_timeout(1000)
            segments = run_steps(sc, execute, lambda: page)
        finally:
            video = page.video
            context.close()
            if video:
                video.save_as(str(raw))
            browser.close()
            shell.close()
        for f in VIDEO_DIR.glob("*.webm"):
            if not f.name.endswith("_raw.webm"):
                f.unlink(missing_ok=True)
        return compute_cuts(t0, segments)


# --------------------------------------------------------------------------
# Speaker overlay geometry
# --------------------------------------------------------------------------
if "SPEAKER_MAX_SCALE" not in globals():
    SPEAKER_MAX_SCALE = 0.08
if "SPEAKER_MAX_SHIFT" not in globals():
    SPEAKER_MAX_SHIFT = 0.03  # fraction of overlay height


def overlay_geometry(position, size_pct, margin, video_w, video_h, photo_w, photo_h):
    """Return (x, y, w, h) of the base overlay box.

    The box has the photo aspect ratio, sits in the requested corner at
    `margin` pixels from the two nearest edges, and is shrunk if needed so
    that the maximally animated box (scale 1 + SPEAKER_MAX_SCALE, centred on
    the base box, raised by SPEAKER_MAX_SHIFT * h) stays inside the frame.
    """
    size_pct = max(5, min(50, size_pct))
    margin = max(0, int(margin))
    w = max(1, round(video_w * size_pct / 100))

    def extents(w):
        h = max(1, round(w * photo_h / photo_w))
        ex = math.ceil(w * SPEAKER_MAX_SCALE / 2)
        grow = math.ceil(h * SPEAKER_MAX_SCALE / 2)
        up = grow + math.ceil(h * SPEAKER_MAX_SHIFT)
        return h, ex, up, grow

    def fits(w):
        h, ex, up, down = extents(w)
        return (w + 2 * max(margin, ex) <= video_w
                and h + max(margin, up) + max(margin, down) <= video_h)

    while w > 1 and not fits(w):
        w -= 1
    while margin > 0 and not fits(w):  # frame too small for the margin: reduce it
        margin -= 1
    h, ex, up, down = extents(w)
    left = position.endswith("left")
    top = position.startswith("top")
    x = max(margin, ex) if left else video_w - w - max(margin, ex)
    y = max(margin, up) if top else video_h - h - max(margin, down)
    return x, y, w, h


# --------------------------------------------------------------------------
# Speaker photo: loudness envelope and frame transform
# --------------------------------------------------------------------------
if "SPEAKER_MAX_SCALE" not in globals():
    SPEAKER_MAX_SCALE = 0.08
if "SPEAKER_MAX_SHIFT" not in globals():
    SPEAKER_MAX_SHIFT = 0.03  # fraction of overlay height

_ENVELOPE_SILENCE_FLOOR = 1e-3
_ENVELOPE_ATTACK = 0.6
_ENVELOPE_RELEASE = 0.2


def compute_envelope(samples, sample_rate, fps, n_frames):
    """Per-video-frame loudness in 0..1: windowed RMS / peak RMS, smoothed."""
    n_frames = max(0, int(n_frames))
    if n_frames == 0:
        return []
    n = len(samples)
    if n == 0 or sample_rate <= 0 or fps <= 0:
        return [0.0] * n_frames
    win = sample_rate / fps
    rms = []
    for i in range(n_frames):
        a = int(round(i * win))
        b = min(n, int(round((i + 1) * win)))
        if b <= a:
            rms.append(0.0)
            continue
        acc = 0.0
        for k in range(a, b):
            v = float(samples[k])
            acc += v * v
        rms.append((acc / (b - a)) ** 0.5)
    peak = max(rms)
    if not peak >= _ENVELOPE_SILENCE_FLOOR:
        return [0.0] * n_frames
    out = []
    prev = 0.0
    for r in rms:
        x = r / peak
        alpha = _ENVELOPE_ATTACK if x > prev else _ENVELOPE_RELEASE
        prev = prev + alpha * (x - prev)
        out.append(min(1.0, max(0.0, prev)))
    return out


def frame_transform(level, motion):
    """Return (scale, dy) for a loudness level; dy is a fraction of height, upward negative."""
    return (1.0 + SPEAKER_MAX_SCALE * motion * level,
            -SPEAKER_MAX_SHIFT * motion * level)


# --------------------------------------------------------------------------
# Speaker photo resolution
# --------------------------------------------------------------------------
def resolve_speaker_photo(out, script_dir):
    """Speaker photo path, or None. Uses speaker_folder/speaker_photo when that file
    exists; when speaker_photo is empty, the first image (sorted by name) of the folder."""
    folder = Path(out.get("speaker_folder") or "photo-speaker")
    if not folder.is_absolute():
        folder = Path(script_dir) / folder
    name = out.get("speaker_photo") or ""
    if name:
        path = folder / name
        return path if path.is_file() else None
    if not folder.is_dir():
        return None
    images = sorted(p for p in folder.iterdir()
                    if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS)
    return images[0] if images else None


# --------------------------------------------------------------------------
# Export
# --------------------------------------------------------------------------
def find_ffmpeg():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        return None


def voice_name(out, voice):
    """Piper voice name for 'female' / 'male' (output settings, else the language default)."""
    custom = out.get(f"tts_voice_{voice}", "")
    return custom or TTS_VOICES.get(out.get("tts_language", "fr"), TTS_VOICES["en"])[voice]


def edge_voice_name(out, voice):
    """Edge TTS voice name for 'female' / 'male'. A custom name is used only if it
    contains 'Neural' (otherwise it is a Piper name); else the language default,
    else the English one."""
    custom = out.get(f"tts_voice_{voice}", "")
    if custom and "Neural" in custom:
        return custom
    return EDGE_VOICES.get(out.get("tts_language", "fr"), EDGE_VOICES["en"])[voice]


def edge_rate(speed):
    """Edge TTS rate string ('+20%') from a speed factor, clamped to -50..+100."""
    pct = max(-50, min(100, round((float(speed) - 1) * 100)))
    return f"{pct:+d}%"


def ensure_voice(name):
    """Path of the Piper model `name`; downloaded once into voices/ if missing."""
    model = VOICES_DIR / f"{name}.onnx"
    if not model.exists():
        print(f"    downloading the Piper voice {name} (once, then offline)...")
        VOICES_DIR.mkdir(exist_ok=True)
        import importlib.util
        module = ("piper_tts" if importlib.util.find_spec("piper_tts") else "piper") + ".download_voices"
        subprocess.run([sys.executable, "-m", module,
                        "--download-dir", str(VOICES_DIR), name], check=True)
    return model


def piper_synthesize(text, name, cfg, path, voices):
    """Write `text` as a WAV at `path` with the Piper voice `name`. `voices` is a
    dict used as cache of the loaded voices. Raises on failure."""
    try:
        from piper_tts import PiperVoice  # piper-tts >= 1.9 (the 'piper' name is deprecated)
    except ImportError:
        from piper import PiperVoice
    if name not in voices:
        voices[name] = PiperVoice.load(ensure_voice(name))
    with wave.open(str(path), "wb") as fh:
        voices[name].synthesize_wav(text, fh, syn_config=cfg)


def edge_synthesize(text, voice, rate, path):
    """Write `text` as an MP3 at `path` with the Edge TTS voice `voice` and rate
    (e.g. '+20%'). Raises on failure (ImportError, network, invalid voice...)."""
    import asyncio
    import edge_tts
    asyncio.run(edge_tts.Communicate(text, voice, rate=rate).save(str(path)))


def synthesize_cues(cues, out, folder):
    """Generate one audio clip per narration cue (MP3 with Edge TTS, WAV with Piper).
    Engine = out["tts_engine"]; with "edge", each cue falls back to Piper if Edge
    TTS is missing or fails. Returns [(seconds in the video, clip path)]; blank
    cues and cues that fail with every engine are skipped."""
    use_edge = out.get("tts_engine", "edge") == "edge"
    if use_edge:
        try:
            import edge_tts  # noqa: F401  (only to check it is installed)
        except ImportError:
            print("!!! edge-tts is not installed (pip install edge-tts) - using Piper")
            use_edge = False
    speed = float(out.get("tts_speed", 1.0))
    try:
        try:
            from piper_tts import SynthesisConfig  # piper-tts >= 1.9
        except ImportError:
            from piper import SynthesisConfig
        cfg = SynthesisConfig(length_scale=1.0 / max(speed, 0.1))
    except ImportError:
        cfg = None  # piper_synthesize raises for each cue that needs it
    rate = edge_rate(speed)
    voices, clips = {}, []
    for i, (start, text, voice) in enumerate(cues):
        if not text or not text.strip():
            continue
        if use_edge:
            mp3 = folder / f"speech_{i}.mp3"
            try:
                edge_synthesize(text, edge_voice_name(out, voice), rate, mp3)
                clips.append((start, mp3))
                continue
            except Exception as e:  # no network, service error, invalid voice...
                print(f"    ! narration {i + 1}: Edge TTS failed ({short(e, 200)}), using Piper")
                try:
                    mp3.unlink()
                except OSError:
                    pass
        wav = folder / f"speech_{i}.wav"
        try:
            piper_synthesize(text, voice_name(out, voice), cfg, wav, voices)
            clips.append((start, wav))
        except Exception as e:  # piper missing, missing voice, no network for the download...
            print(f"    ! narration {i + 1} skipped: {short(e, 200)}")
            try:
                wav.unlink()
            except OSError:
                pass
    return clips

def add_audio(ffmpeg, mp4, out, cues, narration_wav=None, cue_clips_dir=None,
              cue_clips=None):
    """Add the background music and / or the narration to the MP4 (the video is
    copied, not re-encoded). Music: looped, faded out over the last 2 s.
    Narration clips start at their cue and may overlap each other. On any
    problem the MP4 is left without sound.
    When narration_wav is given and narration clips exist, the narration-only
    mix (no music, video length) is also written there. Returns that Path when
    the file was written, else None.
    When cue_clips_dir is given, each cue's narration WAV is copied there
    (cue_<n>.wav) and, if the list cue_clips is given, (path, start, duration)
    tuples are appended to it. The return value is unchanged."""
    narration_written = None
    track = None
    if out.get("music"):
        track = Path(out["music"])
        if not track.is_absolute():
            track = SCRIPT_DIR / track
        if not track.is_file():
            print(f"!!! Music file not found: {track} - no music")
            track = None
    probe = subprocess.run([ffmpeg, "-hide_banner", "-i", str(mp4)],
                           capture_output=True, text=True)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", probe.stderr)
    if not m:
        print("!!! Could not read the video length - MP4 left without sound")
        return None
    length = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    tmp = mp4.with_name(mp4.stem + "_audio.mp4")
    workdir = mp4.with_name(mp4.stem + "_speech")
    try:
        clips = []
        if cues:
            workdir.mkdir(exist_ok=True)
            clips = synthesize_cues(cues, out, workdir)
        if cue_clips_dir is not None and clips:
            # keep each cue's narration WAV (windows mode): (path, start, duration)
            Path(cue_clips_dir).mkdir(parents=True, exist_ok=True)
            for k, (start, wav) in enumerate(clips):
                try:
                    dest = Path(cue_clips_dir) / f"cue_{k + 1}.wav"
                    shutil.copyfile(wav, dest)
                    with wave.open(str(dest), "rb") as w:
                        dur = w.getnframes() / float(w.getframerate())
                    if cue_clips is not None:
                        cue_clips.append((dest, start, dur))
                except (OSError, wave.Error) as e:
                    print(f"    ! narration clip {k + 1} not kept ({short(e, 150)})")
        if not track and not clips:
            return None
        if narration_wav is not None and clips:
            # narration alone (no music), same timing / volume as the final mix,
            # padded or trimmed to the video length
            ncmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
            nchains, nmix = [], []
            for k, (start, wav) in enumerate(clips):
                ncmd += ["-i", str(wav)]
                ms = int(start * 1000)
                nchains.append(f"[{k}:a]aresample=44100,adelay={ms}|{ms},"
                               f"volume={out['tts_volume']}[n{k}]")
                nmix.append(f"[n{k}]")
            nchains.append("".join(nmix) + f"amix=inputs={len(nmix)}:normalize=0:"
                           "dropout_transition=0,apad[nout]")
            ncmd += ["-filter_complex", ";".join(nchains), "-map", "[nout]",
                     "-t", f"{length:.2f}", str(narration_wav)]
            try:
                Path(narration_wav).parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(ncmd, check=True)
                narration_written = Path(narration_wav)
            except (subprocess.CalledProcessError, OSError) as e:
                Path(narration_wav).unlink(missing_ok=True)
                print(f"    ! narration track not written ({short(e, 150)})")
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(mp4)]
        chains, mix = [], []
        n = 1
        if track:
            cmd += ["-stream_loop", "-1", "-i", str(track)]
            fade_at = max(0.0, length - 2.0)
            chains.append(f"[{n}:a]volume={out['music_volume']},"
                          f"afade=t=out:st={fade_at:.2f}:d=2.0[a{n}]")
            mix.append(f"[a{n}]")
            n += 1
        for start, wav in clips:
            cmd += ["-i", str(wav)]
            ms = int(start * 1000)
            chains.append(f"[{n}:a]aresample=44100,adelay={ms}|{ms},"
                          f"volume={out['tts_volume']}[a{n}]")
            mix.append(f"[a{n}]")
            n += 1
            if start >= length:
                print(f"    ! a narration starts after the end of the video: {wav.name}")
        chains.append("".join(mix) + f"amix=inputs={len(mix)}:normalize=0:"
                      "dropout_transition=0[aout]")
        cmd += ["-filter_complex", ";".join(chains), "-map", "0:v", "-map", "[aout]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{length:.2f}",
                "-movflags", "+faststart", str(tmp)]
        subprocess.run(cmd, check=True)
        tmp.replace(mp4)
        print("    audio added:" + (f" music {track.name}" if track else "") +
              (f" narration x{len(clips)}" if clips else ""))
        return narration_written
    except (subprocess.CalledProcessError, OSError) as e:
        tmp.unlink(missing_ok=True)
        print(f"!!! ffmpeg could not add the audio ({short(e, 150)}) - MP4 left without sound")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


SPEAKER_FPS = 25


def read_pcm(ffmpeg, wav):
    """Decode `wav` to mono signed 16-bit at 16 kHz through ffmpeg stdout.
    Returns (samples as array('h'), sample_rate). Raises on ffmpeg failure."""
    from array import array
    rate = 16000
    r = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(wav),
                        "-f", "s16le", "-acodec", "pcm_s16le", "-ac", "1",
                        "-ar", str(rate), "-"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    samples = array("h")
    data = r.stdout
    samples.frombytes(data[:len(data) - len(data) % 2])
    if sys.byteorder == "big":
        samples.byteswap()
    return samples, rate


def _multipart_upload(url, field, path, mime, headers):
    """POST `path` as multipart/form-data field `field`; returns the decoded JSON."""
    import urllib.request
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; "
            f"filename=\"{Path(path).name}\"\r\nContent-Type: {mime}\r\n\r\n"
            ).encode() + Path(path).read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        **headers, "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())
def _did_talking_head(ffmpeg, photo, wav, out, workdir):
    """Realistic talking head from the D-ID API (photo + narration audio -> MP4).
    Returns the clip path. Raises on failure."""
    import urllib.request
    key = os.environ.get(out.get("speaker_api_key_env") or "DID_API_KEY", "")
    if not key:
        raise RuntimeError("D-ID API key missing: set the environment variable "
                           f"{out.get('speaker_api_key_env') or 'DID_API_KEY'}")
    api = "https://api.d-id.com"
    auth = {"Authorization": f"Basic {key}", "Accept": "application/json"}
    mp3 = workdir / "narration.mp3"
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(wav),
                    "-ac", "1", "-b:a", "96k", str(mp3)], check=True)
    mime = {".png": "image/png", ".webp": "image/webp"}.get(photo.suffix.lower(),
                                                            "image/jpeg")
    print("    D-ID: uploading photo and narration...")
    img_url = _multipart_upload(f"{api}/images", "image", photo, mime, auth)["url"]
    aud_url = _multipart_upload(f"{api}/audios", "audio", mp3, "audio/mpeg", auth)["url"]
    payload = json.dumps({"source_url": img_url,
                          "script": {"type": "audio", "audio_url": aud_url},
                          "config": {"stitch": True}}).encode()
    req = urllib.request.Request(f"{api}/talks", data=payload, method="POST",
                                 headers={**auth, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        talk_id = json.loads(r.read())["id"]
    print("    D-ID: generating the talking head (can take a few minutes)...")
    deadline = time.time() + 1800
    while time.time() < deadline:
        time.sleep(5)
        req = urllib.request.Request(f"{api}/talks/{talk_id}", headers=auth)
        with urllib.request.urlopen(req, timeout=60) as r:
            info = json.loads(r.read())
        status = info.get("status")
        if status == "done":
            clip = workdir / "talking.mp4"
            with urllib.request.urlopen(info["result_url"], timeout=300) as r:
                clip.write_bytes(r.read())
            return clip
        if status in ("error", "rejected"):
            raise RuntimeError(f"D-ID {status}: {short(json.dumps(info.get('error') or info), 200)}")
    raise RuntimeError("D-ID timed out")
def _command_talking_head(photo, wav, out, workdir):
    """Talking head from a local AI model driven by `speaker_command`.
    Returns the clip path. Raises on failure."""
    template = (out.get("speaker_command") or "").strip()
    if not template:
        raise RuntimeError("speaker_command is empty")
    target = workdir / "talking.mp4"
    outdir = workdir / "result"
    outdir.mkdir(exist_ok=True)
    cmd = template
    for key, val in (("{photo}", photo), ("{audio}", wav), ("{output}", target),
                     ("{output_dir}", outdir)):
        cmd = cmd.replace(key, subprocess.list2cmdline([str(val)]))
    print("    running the speaker model (can take several minutes)...")
    subprocess.run(cmd, shell=True, check=True)
    if target.is_file():
        return target
    found = sorted(workdir.rglob("*.mp4"), key=lambda p: p.stat().st_mtime)
    if not found:
        raise RuntimeError("the speaker command produced no .mp4 "
                           "(write it to {output}, or into {output_dir})")
    return found[-1]
def generate_talking_head(ffmpeg, photo, wav, out, workdir):
    """Clip of the photo speaking `wav`, from the engine chosen by speaker_engine;
    None (with a warning) if it cannot be produced."""
    engine = out.get("speaker_engine", "motion")
    try:
        workdir.mkdir(exist_ok=True)
        if engine == "did":
            return _did_talking_head(ffmpeg, photo, wav, out, workdir)
        if engine == "command":
            return _command_talking_head(photo, wav, out, workdir)
        if engine == "ai":
            # lazy import: no AI code is loaded for the other engines
            from speaker_ai import generate_ai_clip
            return generate_ai_clip(ffmpeg, photo, wav, out, workdir)
        print(f"!!! Unknown speaker_engine '{engine}'")
    except Exception as e:
        print(f"!!! Talking head ({engine}) failed ({short(e, 300)})")
    return None
def overlay_talking_head(ffmpeg, mp4, tmp, clip, out, video_w, video_h, length):
    """Overlay the talking-head `clip` (its audio is dropped; the MP4 audio is kept)."""
    probe = subprocess.run([ffmpeg, "-hide_banner", "-i", str(clip)],
                           capture_output=True, text=True)
    ms = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})", probe.stderr)
    if not ms:
        raise RuntimeError("cannot read the talking-head video size")
    x, y, w, h = overlay_geometry(
        out.get("speaker_position", "bottom-right"),
        float(out.get("speaker_size", 18)), int(out.get("speaker_margin", 20)),
        video_w, video_h, int(ms[1]), int(ms[2]))
    w, h = w - w % 2, h - h % 2
    fc = (f"[1:v]scale={w}:{h},setsar=1,drawbox=0:0:{w}:{h}:color=white:t=2[s];"
          f"[0:v][s]overlay={x}:{y}:eof_action=repeat,format=yuv420p[v]")
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(mp4), "-i", str(clip), "-filter_complex", fc,
                    "-map", "[v]", "-map", "0:a?", "-t", f"{length:.3f}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-color_range", "tv",
                    "-crf", "20", "-c:a", "copy", "-movflags", "+faststart", str(tmp)],
                   check=True)
def _motion_frames(ffmpeg, photo, out, video_w, video_h, length, narration_wav):
    """Moving_Photo frames for overlay_windows: (ox, oy, cw, ch, n_frames, frames),
    `frames` yielding raw RGBA canvases of cw x ch. Same drawing as add_speaker."""
    from PIL import Image, ImageDraw
    with Image.open(photo) as im:
        img = im.convert("RGBA")
    n_frames = max(1, math.ceil(length * SPEAKER_FPS))
    motion = max(0.0, float(out.get("speaker_motion", 1.0)))
    samples, rate = None, 16000
    if narration_wav is not None and Path(narration_wav).is_file():
        samples, rate = read_pcm(ffmpeg, narration_wav)
    levels = (compute_envelope(samples, rate, SPEAKER_FPS, n_frames)
              if samples is not None else [0.0] * n_frames)
    x, y, w, h = overlay_geometry(
        out.get("speaker_position", "bottom-right"),
        float(out.get("speaker_size", 18)), int(out.get("speaker_margin", 20)),
        video_w, video_h, img.width, img.height)
    ex = math.ceil(w * SPEAKER_MAX_SCALE / 2)
    grow = math.ceil(h * SPEAKER_MAX_SCALE / 2)
    up = grow + math.ceil(h * SPEAKER_MAX_SHIFT)
    cw, ch = w + 2 * ex, h + up + grow
    ox, oy = x - ex, y - up
    if ox < 0 or oy < 0 or ox + cw > video_w or oy + ch > video_h:
        raise RuntimeError("speaker overlay does not fit in the video")
    base = img.resize((w, h), Image.LANCZOS)
    ImageDraw.Draw(base).rectangle([0, 0, w - 1, h - 1],
                                   outline=(255, 255, 255, 255), width=2)
    scaled_cache, raw_cache = {}, {}

    def render(level):
        scale, dy = frame_transform(level, motion)
        sw, sh = max(1, round(w * scale)), max(1, round(h * scale))
        left = round(ex + w / 2 - sw / 2)
        top = round(up + h / 2 + dy * h - sh / 2)
        key = (sw, sh, left, top)
        data = raw_cache.get(key)
        if data is None:
            pic = scaled_cache.get((sw, sh))
            if pic is None:
                pic = base if (sw, sh) == (w, h) else base.resize((sw, sh), Image.LANCZOS)
                scaled_cache[(sw, sh)] = pic
            canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            canvas.paste(pic, (left, top))
            data = canvas.tobytes()
            if len(raw_cache) < 256:
                raw_cache[key] = data
        return data

    def frames():
        for i in range(n_frames + 2):
            yield render(levels[min(i, n_frames - 1)])
    return ox, oy, cw, ch, n_frames, frames()
def overlay_windows(ffmpeg, mp4, tmp, windows, out, video_w, video_h, length,
                    photo=None, narration_wav=None):
    """Time-limited overlays on `mp4`, written to `tmp` (audio copied).
    `windows` = list of (start, end, clip); `clip` is an AI clip path, or None
    to show the Moving_Photo (needs `photo`, animated from `narration_wav`) for
    that range. Each clip is scaled, delayed with setpts=PTS+start/TB and
    enabled only in [start, end]. The Moving_Photo is shown everywhere outside
    the clip ranges (the whole video when no window has a clip).
    Raises on failure; the caller keeps the previous MP4."""
    wins = sorted((float(s), float(e), c) for s, e, c in windows if float(e) > float(s))
    clips = [(s, e, Path(c)) for s, e, c in wins if c is not None]
    # Moving_Photo is hidden only while a clip is on screen
    hide = "".join(f"*not(between(t,{s:.3f},{e:.3f}))" for s, e, _ in clips)
    motion_enable = f":enable='1{hide}'" if clips else ""
    need_motion = (not clips) or sum(e - s for s, e, _ in clips) < length - 0.05
    if need_motion and photo is None:
        raise RuntimeError("the Moving_Photo needs the speaker photo")

    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(mp4)]
    chain, cur, idx = [], "[0:v]", 1
    motion = None
    if need_motion:
        motion = _motion_frames(ffmpeg, photo, out, video_w, video_h, length,
                                narration_wav)
        ox, oy, cw, ch = motion[:4]
        cmd += ["-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{cw}x{ch}",
                "-framerate", str(SPEAKER_FPS), "-i", "-"]
        chain.append(f"{cur}[{idx}:v]overlay={ox}:{oy}:format=auto:shortest=1"
                     f"{motion_enable}[m]")
        cur, idx = "[m]", idx + 1
    for n, (s, e, clip) in enumerate(clips):
        probe = subprocess.run([ffmpeg, "-hide_banner", "-i", str(clip)],
                               capture_output=True, text=True)
        ms = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})", probe.stderr)
        if not ms:
            raise RuntimeError("cannot read the talking-head video size")
        x, y, w, h = overlay_geometry(
            out.get("speaker_position", "bottom-right"),
            float(out.get("speaker_size", 18)), int(out.get("speaker_margin", 20)),
            video_w, video_h, int(ms[1]), int(ms[2]))
        w, h = w - w % 2, h - h % 2
        cmd += ["-i", str(clip)]
        last = n == len(clips) - 1
        chain.append(f"[{idx}:v]scale={w}:{h},setsar=1,"
                     f"drawbox=0:0:{w}:{h}:color=white:t=2,setpts=PTS+{s:.3f}/TB[c{n}]")
        chain.append(f"{cur}[c{n}]overlay={x}:{y}:eof_action=repeat:"
                     f"enable='between(t,{s:.3f},{e:.3f})'"
                     f"{',format=yuv420p' if last else ''}[{'v' if last else f'o{n}'}]")
        cur, idx = f"[o{n}]", idx + 1
    if not clips:
        chain[-1] = chain[-1].rsplit("[", 1)[0] + ",format=yuv420p[v]"
    cmd += ["-filter_complex", ";".join(chain), "-map", "[v]", "-map", "0:a?",
            "-t", f"{length:.3f}", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-color_range", "tv", "-crf", "20", "-c:a", "copy",
            "-movflags", "+faststart", str(tmp)]
    import tempfile
    errlog = tempfile.TemporaryFile()
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE if motion else None,
                            stderr=errlog)
    try:
        if motion:
            try:
                for frame in motion[5]:
                    proc.stdin.write(frame)
            except (BrokenPipeError, OSError):
                pass  # ffmpeg stopped reading (end of the main video, or an error)
            try:
                proc.stdin.close()
            except OSError:
                pass
        code = proc.wait()
        if code != 0:
            errlog.seek(0)
            msg = errlog.read().decode("utf-8", "replace").strip()
            raise RuntimeError(f"ffmpeg exited with {code}: {short(msg, 200)}")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        errlog.close()
def build_speaker_plan(cues, cue_meta, cue_clips, out):
    """Window plan (speaker_batch.Plan) from the narration cues, their
    (step index, batch flag) and the per-cue clips kept by add_audio
    ((path, start, duration), cues without audio have no clip). A batched
    step without narration audio is skipped with a warning."""
    from speaker_batch import plan_speaker_windows
    items, j = [], 0
    for i, cue in enumerate(cues):
        index, flag = cue_meta[i]
        start = cue[0]
        if j < len(cue_clips) and abs(cue_clips[j][1] - start) < 1e-6:
            wav, _, dur = cue_clips[j]
            j += 1
            items.append((index, start, start + dur,
                          {"speaker_ai_batch": "on" if flag else "off"}, wav))
        elif flag:
            print(f"!!! Step {index + 1}: narration audio is missing - "
                  "skipped for the AI speaker batch")
    return plan_speaker_windows(items, out)


def _add_speaker_windows(ffmpeg, mp4, tmp, out, narration_wav, plan, photo,
                         video_w, video_h, length):
    """`windows` mode of add_speaker: Moving_Photo over the whole MP4, inline
    clips for batch-off Windows, a Batch_Manifest for the batched ones."""
    from speaker_batch import BATCH_DIR, write_manifest
    batched = [w for w in plan.windows if w.batched]
    folder = None
    try:
        batch_id = f"{mp4.stem}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        folder = BATCH_DIR / batch_id
        folder.mkdir(parents=True, exist_ok=True)
        base_mp4 = folder / "base.mp4"
        shutil.copyfile(mp4, base_mp4)
        jobs = []
        for w in batched:
            name = f"step{w.step_index}.wav"
            shutil.copyfile(w.wav, folder / name)
            jobs.append({"step_index": w.step_index, "start": round(w.start, 3),
                         "end": round(min(w.end, length), 3),
                         "wav": f"{batch_id}/{name}", "clip": None,
                         "status": "pending", "error": None})
        # settings needed to regenerate and draw; the token itself is never saved
        # (speaker_*_env keys only hold the name of an environment variable)
        settings = {k: v for k, v in out.items()
                    if k.startswith("speaker_") and k not in
                    ("speaker", "speaker_ai_batch")}
        settings["tts_volume"] = out.get("tts_volume", 1.0)
        settings["speaker_engine"] = "ai"
        manifest = {
            "version": 1, "id": batch_id,
            "created": datetime.now().isoformat(timespec="seconds"),
            "final_mp4": str(mp4.resolve()), "base_mp4": str(base_mp4.resolve()),
            "video": {"width": video_w, "height": video_h,
                      "length": round(length, 3)},
            "photo": str(Path(photo).resolve()), "output": settings,
            "complete": False, "jobs": jobs}
        write_manifest(folder, manifest)
    except Exception as e:
        print(f"!!! AI speaker batch queue not written ({short(e, 200)}) - "
              "keeping the moving photo on the whole MP4")
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
        overlay_windows(ffmpeg, mp4, tmp, [], out, video_w, video_h, length,
                        photo=photo, narration_wav=narration_wav)
        tmp.replace(mp4)
        print(f"    speaker overlay added: {Path(photo).name}")
        return
    print(f"    {len(jobs)} AI speaker clip(s) pending (batch mode). "
          "Generate them with:")
    print("      recmeu --run-batch")

    talk_dir = mp4.with_name(mp4.stem + "_talking")
    talk_dir.mkdir(exist_ok=True)
    windows = []
    for n, w in enumerate(plan.windows):
        end = min(w.end, length)
        clip = None
        if not w.batched:
            clip = generate_talking_head(ffmpeg, photo, w.wav, out,
                                         talk_dir / f"step{n}")
            if clip is None:
                print(f"    step {w.step_index + 1}: moving photo used instead")
            else:
                # keep the inline clip in the manifest as a `done` job, so a later
                # --run-batch rebuild (from the Base_MP4) draws it again
                try:
                    (folder / "clips").mkdir(exist_ok=True)
                    kept = folder / "clips" / f"inline-step{w.step_index}.mp4"
                    shutil.copyfile(clip, kept)
                    name = f"step{w.step_index}.wav"
                    shutil.copyfile(w.wav, folder / name)
                    jobs.append({"step_index": w.step_index,
                                 "start": round(w.start, 3), "end": round(end, 3),
                                 "wav": f"{batch_id}/{name}", "clip": str(kept),
                                 "status": "done", "error": None, "inline": True})
                    jobs.sort(key=lambda j: (j["start"], j["step_index"]))
                    write_manifest(folder, manifest)
                except Exception as e:
                    print(f"!!! Step {w.step_index + 1}: inline clip not saved in "
                          f"the batch queue ({short(e, 200)}); a later --run-batch "
                          "would show the moving photo there")
        windows.append((w.start, end, clip))
    try:
        overlay_windows(ffmpeg, mp4, tmp, windows, out, video_w, video_h, length,
                        photo=photo, narration_wav=narration_wav)
    except Exception as e:
        if not any(c is not None for _, _, c in windows):
            raise
        print(f"!!! Clip overlay failed ({short(e, 200)}) - moving photo only")
        overlay_windows(ffmpeg, mp4, tmp, [], out, video_w, video_h, length,
                        photo=photo, narration_wav=narration_wav)
    tmp.replace(mp4)
    print(f"    speaker overlay added: {Path(photo).name}")


def add_speaker(ffmpeg, mp4, out, narration_wav, plan=None):
    """Draw the animated speaker photo on the MP4 (video re-encoded, audio copied).
    The photo grows / rises with the loudness of `narration_wav` (static when it
    is None or missing). Never raises: on any failure a warning is printed and the
    previous MP4 is kept. `narration_wav` is deleted at the end.
    `plan` (speaker_batch.Plan): mode "windows" defers the AI clips of batched
    steps to the batch queue; None or mode "whole" keeps the whole-track path."""
    mp4 = Path(mp4)
    tmp = mp4.with_name(mp4.stem + "_speaker.mp4")
    errlog = None
    proc = None
    try:
        photo = resolve_speaker_photo(out, SCRIPT_DIR)
        if photo is None:
            print("!!! Speaker photo not found - MP4 left without speaker overlay")
            return
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            print("!!! Pillow is not installed (pip install pillow) - "
                  "MP4 left without speaker overlay")
            return
        try:
            with Image.open(photo) as im:
                img = im.convert("RGBA")
        except Exception as e:
            print(f"!!! Speaker photo cannot be decoded ({short(e, 150)}) - "
                  "MP4 left without speaker overlay")
            return

        probe = subprocess.run([ffmpeg, "-hide_banner", "-i", str(mp4)],
                               capture_output=True, text=True)
        md = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", probe.stderr)
        ms = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})", probe.stderr)
        if not md or not ms:
            print("!!! Could not read the video size / length - "
                  "MP4 left without speaker overlay")
            return
        length = int(md[1]) * 3600 + int(md[2]) * 60 + float(md[3])
        video_w, video_h = int(ms[1]), int(ms[2])
        if plan is not None and plan.mode == "windows":
            _add_speaker_windows(ffmpeg, mp4, tmp, out, narration_wav, plan, photo,
                                 video_w, video_h, length)
            return
        if out.get("speaker_engine", "motion") != "motion":
            if narration_wav is None or not Path(narration_wav).is_file():
                print("!!! A talking head needs a narration (add 'say' to steps) - "
                      "using the moving photo instead")
            else:
                talk_dir = mp4.with_name(mp4.stem + "_talking")
                clip = generate_talking_head(ffmpeg, photo, Path(narration_wav),
                                             out, talk_dir)
                if clip is not None:
                    try:
                        overlay_talking_head(ffmpeg, mp4, tmp, clip, out,
                                             video_w, video_h, length)
                        tmp.replace(mp4)
                        print(f"    talking head added: {photo.name}")
                        return
                    except Exception as e:
                        print(f"!!! Talking head overlay failed ({short(e, 200)})")
                print("    falling back to the moving photo")
        n_frames = max(1, math.ceil(length * SPEAKER_FPS))

        motion = max(0.0, float(out.get("speaker_motion", 1.0)))
        samples = None
        rate = 16000
        if narration_wav is not None and Path(narration_wav).is_file():
            samples, rate = read_pcm(ffmpeg, narration_wav)
        levels = (compute_envelope(samples, rate, SPEAKER_FPS, n_frames)
                  if samples is not None else [0.0] * n_frames)

        x, y, w, h = overlay_geometry(
            out.get("speaker_position", "bottom-right"),
            float(out.get("speaker_size", 18)), int(out.get("speaker_margin", 20)),
            video_w, video_h, img.width, img.height)
        # canvas = the box at maximum animation (same extents as overlay_geometry)
        ex = math.ceil(w * SPEAKER_MAX_SCALE / 2)
        grow = math.ceil(h * SPEAKER_MAX_SCALE / 2)
        up = grow + math.ceil(h * SPEAKER_MAX_SHIFT)
        cw, ch = w + 2 * ex, h + up + grow
        ox, oy = x - ex, y - up
        if ox < 0 or oy < 0 or ox + cw > video_w or oy + ch > video_h:
            print("!!! Speaker overlay does not fit in the video - "
                  "MP4 left without speaker overlay")
            return

        base = img.resize((w, h), Image.LANCZOS)
        ImageDraw.Draw(base).rectangle([0, 0, w - 1, h - 1],
                                       outline=(255, 255, 255, 255), width=2)
        scaled_cache = {}
        raw_cache = {}

        def render(level):
            scale, dy = frame_transform(level, motion)
            sw, sh = max(1, round(w * scale)), max(1, round(h * scale))
            left = round(ex + w / 2 - sw / 2)
            top = round(up + h / 2 + dy * h - sh / 2)
            key = (sw, sh, left, top)
            data = raw_cache.get(key)
            if data is None:
                pic = scaled_cache.get((sw, sh))
                if pic is None:
                    pic = base if (sw, sh) == (w, h) else base.resize((sw, sh), Image.LANCZOS)
                    scaled_cache[(sw, sh)] = pic
                canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
                canvas.paste(pic, (left, top))
                data = canvas.tobytes()
                if len(raw_cache) < 256:
                    raw_cache[key] = data
            return data

        import tempfile
        errlog = tempfile.TemporaryFile()
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(mp4),
               "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{cw}x{ch}",
               "-framerate", str(SPEAKER_FPS), "-i", "-",
               "-filter_complex",
               f"[0:v][1:v]overlay={ox}:{oy}:format=auto:shortest=1,format=yuv420p[v]",
               "-map", "[v]", "-map", "0:a?",
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-color_range", "tv",
               "-crf", "23", "-c:a", "copy", "-movflags", "+faststart", str(tmp)]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=errlog)
        try:
            for i in range(n_frames + 2):  # a little longer than the video: shortest=1 ends it
                proc.stdin.write(render(levels[min(i, n_frames - 1)]))
        except (BrokenPipeError, OSError):
            pass  # ffmpeg stopped reading (end of the main video, or an error)
        try:
            proc.stdin.close()
        except OSError:
            pass
        code = proc.wait()
        if code != 0:
            errlog.seek(0)
            msg = errlog.read().decode("utf-8", "replace").strip()
            raise RuntimeError(f"ffmpeg exited with {code}: {short(msg, 200)}")
        tmp.replace(mp4)
        print(f"    speaker overlay added: {photo.name}")
    except Exception as e:
        print(f"!!! Speaker overlay failed ({short(e, 200)}) - MP4 kept without it")
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait()
        if errlog is not None:
            errlog.close()
        shutil.rmtree(mp4.with_name(mp4.stem + "_talking"), ignore_errors=True)
        try:
            tmp.unlink(missing_ok=True)
            if narration_wav is not None:
                Path(narration_wav).unlink(missing_ok=True)
        except OSError:
            pass


def convert(webm, cuts, out, name):
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        print(f"!!! ffmpeg not found - raw video kept at {webm}")
        print("    Install it (winget install ffmpeg, or pip install imageio-ffmpeg).")
        return
    # constant 25 fps, then drop the hidden / login parts and close the gaps
    base = "fps=25"
    if cuts:
        expr = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in cuts)
        base += f",select='not({expr})',setpts=N/25/TB"
        print("    cut from the video (s): " +
              ", ".join(f"{a:.1f}-{b:.1f}" for a, b in cuts))
    quiet = ["-hide_banner", "-loglevel", "error"]
    done = []
    if out["mp4"]:  # best for LinkedIn: autoplays, sharp, small
        # the raw video is full-range (JPEG) colour: convert it to the standard
        # TV range most players and sites expect, and put the index first so
        # playback starts at once (web, LinkedIn)
        subprocess.run([ffmpeg, *quiet, "-y", "-i", str(webm), "-vf",
                        f"{base},scale=out_range=tv,format=yuv420p",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-color_range", "tv",
                        "-crf", "23", "-movflags", "+faststart",
                        f"{name}.mp4"], check=True)
        done.append(f"{name}.mp4")
        cues = getattr(cuts, "cues", [])
        mp4_path = Path(f"{name}.mp4")
        # kept outside the <name>_speech workdir, which add_audio deletes
        narration_wav = (mp4_path.with_name(mp4_path.stem + "_narration.wav")
                         if out.get("speaker") else None)
        cue_meta = getattr(cuts, "cue_meta", ())
        # batch mode: keep one narration clip per cue (outside the add_audio workdir)
        batching = bool(out.get("speaker") and cues and out.get("speaker_engine") == "ai"
                        and len(cue_meta) == len(cues)
                        and any(flag for _, flag in cue_meta))
        cue_dir = mp4_path.with_name(mp4_path.stem + "_cues") if batching else None
        cue_clips = []
        try:
            written = None
            plan = None
            if out.get("music") or cues:
                if batching:
                    written = add_audio(ffmpeg, mp4_path, out, cues, narration_wav,
                                        cue_clips_dir=cue_dir, cue_clips=cue_clips)
                else:
                    written = add_audio(ffmpeg, mp4_path, out, cues,
                                        narration_wav if cues else None)
            if batching:
                plan = build_speaker_plan(cues, cue_meta, cue_clips, out)
            if out.get("speaker"):
                # add_speaker deletes the narration wav itself; None = static photo
                if plan is not None:
                    add_speaker(ffmpeg, mp4_path, out, written, plan)
                else:
                    add_speaker(ffmpeg, mp4_path, out, written)
        finally:
            if narration_wav is not None:
                narration_wav.unlink(missing_ok=True)
            if cue_dir is not None:
                shutil.rmtree(cue_dir, ignore_errors=True)
    if out["gif"]:
        filters = (f"{base},setpts=PTS/{out['gif_speed']},fps={out['gif_fps']},"
                   f"scale={out['gif_width']}:-1:flags=lanczos")
        palette = VIDEO_DIR / "palette.png"
        subprocess.run([ffmpeg, *quiet, "-y", "-i", str(webm), "-vf",
                        f"{filters},palettegen=stats_mode=diff", str(palette)], check=True)
        subprocess.run([ffmpeg, *quiet, "-y", "-i", str(webm), "-i", str(palette),
                        "-lavfi", f"[0:v]{filters}[x];[x][1:v]paletteuse=dither=bayer:"
                        "bayer_scale=5", f"{name}.gif"], check=True)
        palette.unlink(missing_ok=True)
        done.append(f"{name}.gif")
    if out["delete_raw"] and done:
        webm.unlink(missing_ok=True)
    print("Done: " + (", ".join(done) if done else f"raw video only: {webm}"))


def _help_fields(fields, indent="    "):
    """One line per scenario field: key (type, default) + description."""
    lines = []
    for f in fields:
        kind = "one of " + "|".join(f.choices) if f.kind == "choice" else f.kind
        if f.kind == "list":
            kind = "list of strings"
        lines.append(f'{indent}{f.key} ({kind}, default: {json.dumps(f.default)})')
        lines.append(f"{indent}    {f.label}")
    return lines


def scenario_help():
    """Help text describing the scenario file format, built from the schema."""
    out = [
        "scenario file format (JSON):",
        "  {",
        '    "target": { "type": "web|vscode|powershell|bash", ... },',
        '    "timing": { ... },',
        '    "output": { ... },',
        '    "steps":  [ { "type": "ask", ... }, ... ]',
        "  }",
        "  Missing keys take their default value, so a scenario only needs the",
        "  fields it changes. Edit it by hand or with the interactive menu.",
        "",
        "TARGET (target.type, then the options of that type):",
    ]
    for ttype, fields in TARGET_FIELDS.items():
        title = "powershell / bash" if ttype == "terminal" else ttype
        out.append(f"  [{title}]")
        out += _help_fields(fields, "    ")
    out += ["", "TIMING (\"timing\" object):"]
    out += _help_fields(TIMING_FIELDS, "  ")
    out += ["", "OUTPUT (\"output\" object):"]
    out += _help_fields(OUTPUT_FIELDS, "  ")
    out += ["", "STEPS (\"steps\" list, played in order; \"type\" selects the step):"]
    for name, spec in STEP_TYPES.items():
        targets = "all targets" if set(spec["targets"]) == ALL else \
            ", ".join(t for t in TARGET_TYPES if t in spec["targets"])
        out.append(f"  \"{name}\"  [{targets}]")
        out.append(f"    {spec['help']}")
        out += _help_fields(spec["fields"], "      ")
    out += ["", "OPTIONS COMMON TO EVERY STEP:"]
    out += _help_fields([HIDE, DOTS_FIELD], "  ")
    out.append("  Narration (text to speech, Edge or Piper, read when the step starts;")
    out.append("  it may overlap the next steps; not on hidden steps; MP4 only):")
    out += _help_fields(SPEECH_FIELDS, "    ")
    out.append("  Speech bubble (shown while the step runs, not on hidden steps):")
    out += _help_fields(BUBBLE_FIELDS, "    ")
    out += [
        "",
        "SELECTORS (selector, bubble_target, target, send_selector, ...):",
        "  They are Playwright selectors: standard CSS plus a few extras. When several",
        "  elements match, the first one is used. An empty selector means no element",
        "  (type: the focused element; scroll: the whole page).",
        "    textarea                              tag name",
        "    #send                                 id",
        "    .message.assistant                    classes",
        "    input[name=q]                         attribute",
        "    div.ProseMirror[role='textbox']       tag + class + attribute",
        "    button:not([disabled])                exclusion",
        "    form button[type=submit]              descendant",
        "    text=Sign in                          visible text (Playwright)",
        "    button:has-text(\"Send\")               contains text (Playwright)",
        "    a, button                             any of a comma-separated list",
        "  Prefer stable attributes (data-testid, role, aria-label, name) to generated",
        "  class names. To find one: browser Inspect, right-click the node, Copy >",
        "  Copy selector. A selector that matches nothing makes the step fail.",
        "  Rich-text prompt boxes (ChatGPT) are not <textarea>: use",
        "  div.ProseMirror[role='textbox'].",
        "",
        "Secrets (type steps with secret: true, and secret steps) are asked in the",
        "console before recording and are never saved in the scenario.",
        "",
        "example:",
        '  {"target": {"type": "web", "url": "https://example.com/chat"},',
        '   "output": {"name": "demo", "gif": false},',
        '   "steps": [',
        '     {"type": "manual", "message": "Log in, then press Enter", "hide": true},',
        '     {"type": "title", "text": "Live demo", "seconds": 4},',
        '     {"type": "ask", "text": "What is OVH OPCP?",',
        '      "bubble": "We ask the oracle", "bubble_target": "textarea"}]}',
        "",
        "examples:",
        "  recmeu                      menu on scenarios/oracle.json",
        "  recmeu scenarios/x.json     menu on another scenario",
        "  recmeu scenarios/x.json --run   record directly, no menu",
        "",
        "  recmeu init [DIR]                         create scenarios/, videos/, music/,",
        "                                            photo-speaker/ in DIR (default: .)",
        "",
        "  Files are read from / written to the current folder (or $RECMEU_HOME).",
        "  ./record-meu.sh (repository checkout) accepts the same arguments (Linux /",
        "  macOS / WSL). It uses the project's .venv when there is one, else python3:",
        "  ./record-meu.sh                           menu on scenarios/oracle.json",
        "  ./record-meu.sh scenarios/x.json --run    record directly, no menu",
    ]
    return "\n".join(out)


INIT_FOLDERS = ("scenarios", "videos", "music", "photo-speaker")


def _data_dir(name):
    """Bundled starter files: recmeu_data/<name> once installed, else the repo folder."""
    for base in (CODE_DIR / "recmeu_data", CODE_DIR):
        if (base / name).exists():
            return base / name
    return None


def init_workspace(target="."):
    """recmeu init [DIR]: create scenarios/, videos/, music/ and photo-speaker/ in DIR
    and copy the example scenarios. Existing files are never overwritten."""
    root = Path(target).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    for name in INIT_FOLDERS:
        (root / name).mkdir(exist_ok=True)
    copied = 0
    src = _data_dir("scenarios")
    if src:
        for f in sorted(src.glob("*.json")):
            dest = root / "scenarios" / f.name
            if not dest.exists():
                shutil.copyfile(f, dest)
                copied += 1
    note = _data_dir("music/README.md")
    if note and not (root / "music" / "README.md").exists():
        shutil.copyfile(note, root / "music" / "README.md")
    print(f"Workspace ready in {root}")
    print(f"  folders  : {', '.join(n + '/' for n in INIT_FOLDERS)}")
    print(f"  scenarios: {copied} example(s) copied")
    print(f"Next: cd {root} && recmeu    (or set RECMEU_HOME={root})")
    return 0


def main():
    global HEADLESS
    if sys.argv[1:2] == ["init"]:
        if len(sys.argv) > 3 or sys.argv[2:3] in (["-h"], ["--help"]):
            print("usage: recmeu init [DIR]\n\nCreate scenarios/, videos/, music/ and "
                  "photo-speaker/ in DIR (default: current folder) and copy the "
                  "example scenarios. Existing files are kept.")
            sys.exit(0 if len(sys.argv) == 3 else 2)
        sys.exit(init_workspace(sys.argv[2] if len(sys.argv) == 3 else "."))
    ap = argparse.ArgumentParser(
        description="Automate and record a web, VS Code or terminal demo from a "
                    "JSON scenario, then export it as MP4 and/or GIF.",
        epilog=scenario_help(),
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scenario", nargs="?", default=str(DEFAULT_SCENARIO),
                    help="scenario JSON file (default: scenarios/oracle.json)")
    ap.add_argument("--run", action="store_true", help="record directly, without the menu")
    ap.add_argument("--headless", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--run-batch", nargs="?", const=True, default=None, metavar="MANIFEST",
                    help="generate the queued AI speaker clips (speaker_ai_batch) and "
                         "rebuild the final MP4s; optional manifest.json path or "
                         "folder to process only that one; no browser")
    ap.add_argument("--list-batch", action="store_true",
                    help="list the AI speaker batch queue (pending/done/failed jobs); "
                         "no browser")
    args = ap.parse_args()
    HEADLESS = args.headless
    if args.list_batch:
        from speaker_batch import list_batch
        sys.exit(list_batch())
    if args.run_batch is not None:
        from speaker_batch import run_batch
        only = None if args.run_batch is True else Path(args.run_batch)
        sys.exit(run_batch(only))
    if args.run:
        run_scenario(load_scenario(args.scenario))
    else:
        menu(args.scenario)


if __name__ == "__main__":
    main()
