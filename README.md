# record-meu: scripted demo recorder

`recmeu` plays a scripted demo, records it, and exports a ready-to-share
**MP4** and/or **GIF**, for example for a LinkedIn post. It can drive:

| Target       | What is recorded                                                   |
|--------------|--------------------------------------------------------------------|
| `web`        | A web site in Chromium (chatbot, forms, documentation...)          |
| `powershell` | A real PowerShell session, rendered as a terminal window           |
| `bash`       | A real bash session (local, WSL or Git Bash), rendered as a terminal |

A demo is described by a **scenario**: a JSON file in `scenarios/` that holds a
target, timing and output settings, and an ordered list of **steps**.

## Installation

The tooling is installed with [uv](https://docs.astral.sh/uv/getting-started/installation/)
(for example `curl -LsSf https://astral.sh/uv/install.sh | sh`, or
`powershell -c "irm https://astral.sh/uv/install.ps1 | iex"` on Windows).

```bash
uv tool install git+https://github.com/Sam9682/record-meu.git
playwright install chromium   # only if no local Chromium is set in output.browser_path
```

This puts the `recmeu` command on your PATH. To update it later, run
`uv tool upgrade record-meu`.

### Create a workspace

`recmeu` reads and writes files in the current folder (or in `$RECMEU_HOME`
when set). Create the folders it expects with `recmeu init`:

```bash
mkdir my-demos && cd my-demos
recmeu init .        # or: recmeu init my-demos
```

This creates `scenarios/` (with the example scenarios), `videos/`, `music/`
and `photo-speaker/` under the given folder. Existing files are never
overwritten, so it is safe to run again.

### Development install

```bash
git clone https://github.com/Sam9682/record-meu.git && cd record-meu
uv venv .venv
# Windows: .\.venv\Scripts\Activate.ps1    Linux/macOS: source .venv/bin/activate
uv pip install -r requirements-dev.txt
python -m pytest
```

To convert the recording you need **ffmpeg**. The script uses the `ffmpeg` on
your PATH, or the copy bundled with `imageio-ffmpeg` if there isn't one. If it
finds neither, it keeps the raw `.webm` recording.

## Usage

```bash
recmeu                                  # interactive menu on scenarios/oracle.json
recmeu scenarios/openstack-powershell.json   # menu on another scenario
recmeu scenarios/openstack-powershell.json --run   # record directly, no menu
```

In a repository checkout on Linux, macOS or WSL you can use the wrapper
`record-meu.sh` instead of `recmeu`. It takes the same arguments, uses the project's `.venv`
when there is one (otherwise `python3`, or the interpreter in `$PYTHON`), and
can be called from any directory:

```bash
./record-meu.sh                                  # interactive menu on scenarios/oracle.json
./record-meu.sh scenarios/openstack-bash-opcp-simulator.json --run
./record-meu.sh --help
```

Videos go to `videos/<name>_<YYYY-MM-DD_HH-MM-SS>.mp4` / `.gif`, so each run
gets its own files. Press **Ctrl+C** during a recording to stop the scenario
and keep what was recorded so far.

### Interactive menu

The menu shows the scenario and its numbered steps. It accepts these commands:

| Command      | Action                                                         |
|--------------|----------------------------------------------------------------|
| `r`          | Run (record) the scenario                                      |
| `a [N]`      | Add a step (at the end, or at position N)                      |
| `e N`        | Edit step N (Enter keeps a value, `-` empties it)              |
| `d N`        | Delete step N                                                  |
| `m N M`      | Move step N to position M                                      |
| `c N`        | Duplicate step N                                               |
| `h N`        | Toggle "hidden" on step N                                      |
| `t`          | Edit the target (type, URL, shell...)                          |
| `o`          | Edit timing and output settings                                |
| `i FILE`     | Import a text file: one question (web) or command (terminal) per line, `#` = comment |
| `s [FILE]`   | Save (optionally to another file)                              |
| `l FILE`     | Load another scenario                                          |
| `n`          | New scenario                                                   |
| `q`          | Quit                                                           |

## Scenario steps

| Step       | Targets  | Description and options                                           |
|------------|----------|-------------------------------------------------------------------|
| `ask`      | web, vscode | Type a question in the chat box, send it, wait until the answer is complete. Options: `text` |
| `type`     | web, vscode | Type text in a field. Options: `selector` (empty = the focused element), `text`, `secret` (`true` asks the value at run time, never saved), `press_enter` (`true` presses Enter after typing), `wait_answer` (`true` then waits until the answer is complete, like `ask`; use it with `press_enter` in a chat) |
| `key`      | web, vscode | Press a key or shortcut. Options: `keys` (Playwright syntax, several separated by spaces, e.g. `Control+Shift+X`) |
| `click`    | web, vscode | Click an element. Options: `selector`, `wait_answer` (`true` waits until the page stops changing, for AI generation) |
| `select`   | web      | Choose an option in a drop-down list. Options: `selector`, `option` (visible text) |
| `wait_for` | web, vscode | Wait until an element is visible. Options: `selector`, `timeout` (max seconds, default 120) |
| `scroll`   | web, vscode | Scroll slowly through an element or the page. If the element scrolls itself or sits in a scrollable container (chat thread, side panel), that container is scrolled instead of the window; a wrapper whose content scrolls works too. Options: `selector` (empty or no match = the window, or the biggest scrollable block when the window doesn't scroll), `seconds` (default 10) |
| `goto`     | web      | Open a URL in the current tab. Options: `url`                     |
| `run`      | terminal | Type a command, run it, wait until it finishes. Options: `command`, `timeout` (max seconds, default 300) |
| `secret`   | terminal | Run a command containing a secret asked at run time. Options: `prompt`, `command` (`{value}` = the secret, displayed as `********`) |
| `clear`    | terminal | Clear the terminal screen                                         |
| `manual`   | all      | Pause while you act yourself (login, MFA...). Options: `message`, `until` (`enter`, `url` or `selector`), `value` (URL part or selector to wait for; empty = target URL). Hidden by default |
| `wait`     | all      | Wait a few seconds. Options: `seconds` (default 2)                |
| `title`    | all      | Full-screen title card. Options: `text`, `subtitle`, `seconds`, `font_size`, `typewriter` (`true` types the title one char at a time), `typewriter_ms` (delay per char) |
| `bubble`   | all      | Comic-style speech bubble alone, without doing anything else. Options: `text`, `target`, `target_to_skip`, `position`, `x`, `y`, `seconds` |

Example of `type` with `press_enter`:

```json
{ "type": "type", "selector": "input[name=q]", "text": "OpenStack", "press_enter": true }
```
Every step has a `hide` flag. A hidden step is executed but **cut out of the
final video**, which is useful for login pages or credential setup. Everything
recorded before the first visible step is also cut, except the last second.
Steps that don't apply to the current target type are skipped with a warning.

### Selectors

Several options hold a **selector** that tells the script which element of the
page to use: `selector` (`type`, `click`, `select`, `wait_for`, `scroll`),
`bubble_target` / `target` (bubbles), `until: "selector"` + `value` (`manual`),
and the target's `input_selectors`, `send_selector` and `answer_selector`.
They are Playwright selectors, which means standard CSS plus a few extras.
When several elements match, **the first one** is used (for `type`, `click`,
`select`, `scroll`).

| Selector                                  | Matches                                         |
|-------------------------------------------|-------------------------------------------------|
| `textarea`                                | Any `<textarea>` (tag name)                     |
| `#send`                                   | The element with `id="send"`                    |
| `.message.assistant`                      | Elements with both classes                      |
| `input[name=q]`                           | An attribute value                              |
| `button[data-testid='send-button']`       | An attribute value, quoted                      |
| `div.ProseMirror[role='textbox']`         | Tag + class + attribute (rich-text prompt boxes)|
| `button:not([disabled])`                  | Exclude elements (e.g. `:not([data-composer-voice-start])`) |
| `form button[type=submit]`                | A descendant                                    |
| `text=Sign in`                            | An element by its visible text (Playwright)     |
| `button:has-text("Send")`                 | A button containing text (Playwright)           |
| `a, button`                               | A comma-separated list: any of them             |

An empty selector means "no element": `type` then types in the element that
has the focus, and `scroll` scrolls the whole page.

Tips:

- Prefer stable attributes (`data-testid`, `role`, `aria-label`, `name`) over
  generated class names, which change between releases of a site.
- To find a selector, open the page in a browser, right-click the element,
  choose Inspect, then right-click its node and Copy > Copy selector. Try it in
  the console with `document.querySelectorAll("...")`.
- A selector that matches nothing makes the step wait, then fail. If a site
  changes its markup, give a comma-separated list of alternatives.
- Rich-text boxes (ChatGPT, for example) are `div[contenteditable]` elements,
  not `<textarea>`. Use `div.ProseMirror[role='textbox']` for them.
- A send button may be replaced by another one (a voice button) while the box is
  empty. Exclude the wrong one, for example
  `button[data-composer-primary-action]:not([data-composer-voice-start])`.

```json
{ "type": "type",  "selector": "div.ProseMirror[role='textbox']", "text": "Hello" },
{ "type": "click", "selector": "button[data-testid='send-button']", "wait_answer": true }
```

### Speech bubbles

Any step can carry a comic-style speech bubble that explains what is happening.
The bubble appears when the step starts and disappears when it ends, so it
stays on screen while the question is typed and the answer streams in.

| Field             | Default | Description                                                   |
|-------------------|---------|---------------------------------------------------------------|
| `bubble`          | `""`    | Bubble text (empty = no bubble). `\n` starts a new line        |
| `bubble_target`   | `""`    | CSS selector the bubble's tail points at. Empty = a corner of the screen. Terminals: `#cur` = the cursor |
| `bubble_position` | `auto`  | Side of the target: `auto` (above if there is room, else below, else the roomiest side), `top`, `bottom`, `left`, `right`. Without a target: `top` / `bottom` = centered, `left` = bottom-left corner, otherwise bottom-right |
| `bubble_target_to_skip` | `0` | Number of visible elements matching `bubble_target` to skip: `2` points at the 3rd visible match. Hidden matches aren't counted. Past the last match = no target (corner) |
| `bubble_x`        | `-1`    | X of the bubble's top-left corner, in px from the left of the window. `-1` = automatic (from target / position) |
| `bubble_y`        | `-1`    | Y of the bubble's top-left corner, in px from the top of the window. `-1` = automatic. With a target, the tail is re-aimed from this place towards the target |
| `bubble_seconds`  | `0`     | Maximum seconds the bubble stays on screen, counted from the start of the step. It then disappears even if the step is still running. `0` = until the step ends |
| `bubble_seconds_extra` | `0` | Extra seconds the bubble stays after the step ends, useful for quick steps (`click`, `goto`). If the step navigated to another page, the bubble is shown again there. Not applied when the bubble already timed out through `bubble_seconds` |

```json
{ "type": "ask", "text": "What is OVH OPCP?",
  "bubble": "We ask the oracle a question", "bubble_target": "textarea" }
```

To place the bubble at a fixed point (for example above an input that lives in
a VS Code webview, which a selector can't reach), give its top-left corner in
CSS pixels of the window. A tip: take a screenshot of the recording at the
output size and read the coordinates there.

```json
{ "type": "ask", "text": "How do I list my servers?",
  "bubble": "We ask Shai a question", "bubble_x": 80, "bubble_y": 560,
  "bubble_position": "bottom" }
```

Without a target, `bubble_position` still sets the decorative tail: `top` = tail
up, anything else = tail down.

Bubbles don't block clicks (`pointer-events: none`) and aren't shown on hidden
steps. In VS Code, the tail can only point at the main window: elements inside
webviews (extension panels) live in iframes, so the bubble falls back to a
corner. Bubble keys are only written to the scenario file when `bubble` is set.

### Waiting dots

Any step can show three animated dots over the page to tell viewers that the
scenario is waiting for a result, for example the answer of a chatbot. Like a
bubble, the dots appear when the step starts and are removed when it ends.

| Field                   | Default | Description                                         |
|-------------------------|---------|-----------------------------------------------------|
| `display_3_dots_moving` | `false` | Boolean. `true` shows three moving dots while the step runs |

```json
{ "type": "wait", "seconds": 8, "display_3_dots_moving": true }
```

The dots sit in a box of 10% of the screen width by 10% of its height, centered
on the screen and drawn above the page, with a light fill and a dark outline so
they show on light and dark pages. If the step navigates to another page, they
are shown again there. They don't block clicks (`pointer-events: none`) and
aren't shown on hidden steps. They can be combined with a speech bubble on the
same step, and both stay on screen together. The key is only written to the
scenario file when it is `true`, and a step that has it shows `[dots]` in the
menu.

### Narration (text to speech)

Any step can be narrated with a female or male synthetic voice. Two engines
are available, chosen by the `tts_engine` output setting:

- `edge` (default): natural Microsoft neural voices through
  [edge-tts](https://github.com/rany2/edge-tts). Free, no API key, but it
  **needs an Internet connection**. Requires `uv pip install edge-tts`.
- `piper`: [Piper](https://github.com/OHF-Voice/piper1-gpl), fully **offline**
  but more robotic. Requires `uv pip install piper-tts`.

Piper remains the offline option and the automatic fallback: if `edge-tts` is
not installed, or if a request to Edge fails (no Internet, service error), a
warning is printed and the affected narration is generated with Piper instead.
Set `tts_engine` to `piper` to stay offline and never call Edge.

The voice is read when the step starts and is mixed into the **MP4** (a GIF has
no sound), over the background music if any. A narration longer than its step
simply overlaps the following steps. Hidden steps are not narrated.

| Field          | Default  | Description                                    |
|----------------|----------|------------------------------------------------|
| `speech`       | `""`     | Text read aloud (empty = no narration)         |
| `speech_voice` | `female` | `female` or `male`                             |

```json
{ "type": "ask", "text": "What is OVH OPCP?",
  "speech": "We ask the oracle what OPCP is.", "speech_voice": "male" }
```

Output settings: `tts_engine` (`edge` or `piper`), `tts_language` (`fr`, `en`,
`es`, `de`), `tts_voice_female` / `tts_voice_male` (a voice name, empty = the
language default), `tts_speed` (1.0 = normal) and `tts_volume`.

Default Edge voices per language (used when `tts_voice_female` / `tts_voice_male`
is empty):

| Language | Female                              | Male                              |
|----------|-------------------------------------|-----------------------------------|
| `fr`     | `fr-FR-VivienneMultilingualNeural`  | `fr-FR-RemyMultilingualNeural`    |
| `en`     | `en-US-AriaNeural`                  | `en-US-GuyNeural`                 |
| `es`     | `es-ES-ElviraNeural`                | `es-ES-AlvaroNeural`              |
| `de`     | `de-DE-KatjaNeural`                 | `de-DE-ConradNeural`              |

With the Edge engine, a custom voice name must be an Edge voice (it contains
`Neural`, for example `fr-FR-DeniseNeural`); any other value, such as a Piper
name, is ignored and the default above is used. An unknown language uses the
English voices. `tts_speed` is converted to an Edge rate (1.2 = +20%, limited to
-50%..+100%).

With the Piper engine, a custom voice is a Piper voice name such as
`en_US-lessac-medium`. Voice models are downloaded once into `voices/` the
first time they are needed, then everything runs offline.

### Speaker photo

The MP4 can show a photo of a presenter in a corner of the video. The photo
moves while the narration is spoken, so it looks like a person talking to the
viewers. The overlay is configured in the `output` section and is off by
default.

| Field              | Default         | Description                                    |
|--------------------|-----------------|------------------------------------------------|
| `speaker`          | `false`         | Boolean. `true` draws the animated speaker photo on the MP4 |
| `speaker_folder`   | `photo-speaker` | Folder that holds the photos, relative to the script |
| `speaker_photo`    | `""`            | File name of the photo in the folder. Empty = the first image in alphabetical order |
| `speaker_position` | `bottom-right`  | Corner of the video: `top-left`, `top-right`, `bottom-left`, `bottom-right` |
| `speaker_size`     | `18`            | Photo width in percent of the video width (5 to 50; other values are brought back into that range) |
| `speaker_margin`   | `20`            | Distance in px between the photo and the two nearest video edges |
| `speaker_motion`   | `1.0`           | Movement strength: `0` = still photo, `1.0` = normal |

#### Realistic talking head (generative AI, lip sync)
Set `speaker_engine` to get a person whose mouth, head and eyes move with the
narration. If the engine fails, the moving photo is used instead.
| `speaker_engine` | Description |
|------------------|-------------|
| `motion` (default) | The photo only grows and rises with the voice. No lip sync |
| `did`            | Cloud: the [D-ID](https://www.d-id.com) API animates the photo with the narration. Put your API key in the environment variable named by `speaker_api_key_env` (default `DID_API_KEY`). The photo and the narration are uploaded to D-ID |
| `command`        | Local: runs `speaker_command`, a shell command driving a model such as SadTalker, Wav2Lip or MuseTalk (GPU recommended). Placeholders: `{photo}`, `{audio}`, `{output}` (the .mp4 to write) and `{output_dir}` (if the tool picks its own file name, the newest .mp4 found is used) |
```json
"output": { "speaker": true, "speaker_engine": "did" }
"output": { "speaker": true, "speaker_engine": "command",
            "speaker_command": "python /opt/SadTalker/inference.py --source_image {photo} --driven_audio {audio} --result_dir {output_dir} --still --enhancer gfpgan" }
```
A talking head needs a narration (`say` on at least one step). The motion
fields below only apply to `motion`.
```json
"output": { "name": "demo", "mp4": true,
            "speaker": true, "speaker_photo": "Sam.png",
            "speaker_position": "bottom-left", "speaker_size": 15 }
```

Supported image types are `.png`, `.jpg`, `.jpeg` and `.webp`. The photo keeps
its aspect ratio and always stays fully inside the frame, even at the largest
movement.

The animation follows the **loudness of the narration**: the photo grows
slightly (at most 8% times `speaker_motion`) and rises a little when the voice
is loud, and rests when it is silent. It is **not lip sync**, the mouth does not
move. Without any `speech` in the scenario the photo is shown without movement.

The overlay is added to the **MP4 only**, the GIF has no speaker (and no
sound). It needs **Pillow** (`uv pip install pillow`, listed in
`requirements.txt`). If Pillow is missing, the photo can't be found or decoded,
or ffmpeg fails, a warning is printed and the MP4 is kept without the overlay.

#### AI animated speaker (SadTalker, `speaker_engine: "ai"`)

The `ai` engine turns the photo into a talking video (lip sync, blinking,
expressions, head movement) driven by the narration audio. The first backend is
[SadTalker](https://github.com/OpenTalker/SadTalker). It runs during the MP4
export, on the narration-only track of the final cut video (no music), and the
clip is drawn with `speaker_position`, `speaker_size` and `speaker_margin` like
the other engines. The GIF is unchanged. A narration (`speech` on at least one
step) is required.

Everything is optional. `requirements.txt` has no AI package, and nothing from
the `speaker_ai/` package is imported unless `speaker_engine` is `ai`.
SadTalker runs in its own virtual environment, so its old `torch` and `numpy`
pins never touch the recorder's environment.

**Licenses.** The repository contains no SadTalker code and no model weights.
The install script downloads them from upstream. SadTalker's code is
Apache-2.0, but its model weights have no stated license, so treat them as not
redistributable. See [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) for the
full register (name, version, license, source, redistribution, date checked).
The first time SadTalker runs in a process, the recorder prints its license
name and the path of that file. Use only photos you have the right to use.

##### Install for CPU

```bash
scripts/install_sadtalker.sh --cpu
```

The script lists the licenses and asks you to confirm them (skip the question
with `--yes`). It then clones SadTalker into `tools/SadTalker` (git-ignored),
creates `tools/SadTalker/.venv` with `uv venv`, installs the CPU build of
PyTorch and SadTalker's requirements with `uv pip`, and downloads the weights.
Add `--with-512` for the 512 px weights, `--dir PATH` to install elsewhere,
`--dry-run` to only print the steps. It needs `git`, [uv](https://docs.astral.sh/uv/)
and `curl` or `wget`. uv downloads Python 3.11 (the version SadTalker needs)
when the system has none. Then set:

```json
"output": { "speaker": true, "speaker_engine": "ai", "speaker_ai_device": "cpu" }
```

On CPU, generation can take several minutes per second of speech. The
recorder prints a warning about it. Example: `scenarios/ai-speaker-cpu.json`.

##### Install for a local NVIDIA GPU

```bash
scripts/install_sadtalker.sh --cuda
```

Same steps as above, with the CUDA build of PyTorch (index
`https://download.pytorch.org/whl/cu128`, override with `TORCH_CUDA_INDEX`).
Without `--cpu` or `--cuda`, the script picks the build with `nvidia-smi`. You
need a working NVIDIA driver (`nvidia-smi` must succeed). Then set:

```json
"output": { "speaker": true, "speaker_engine": "ai", "speaker_ai_device": "cuda" }
```

Example: `scenarios/ai-speaker-cuda.json`. With `speaker_ai_device: "auto"` (the
default) the recorder uses `cuda` when `nvidia-smi` works and `cpu` otherwise.

##### Remote_Server (GPU on another machine)

Use this when the recording machine has no GPU. Set the device to `remote`,
give the base URL, and put the bearer token (if the server needs one) in the
environment variable named by `speaker_ai_remote_token_env`:

```bash
export SPEAKER_AI_TOKEN="my-secret-token"
```

```json
"output": { "speaker": true, "speaker_engine": "ai",
            "speaker_ai_device": "remote",
            "speaker_ai_remote_url": "https://gpu.example.com:8443",
            "speaker_ai_remote_token_env": "SPEAKER_AI_TOKEN" }
```

Example: `scenarios/ai-speaker-remote.json`. The client uses only the Python
standard library. On the GPU machine, install SadTalker with
`scripts/install_sadtalker.sh --cuda` and run a server that implements this
protocol. A reference server (`speaker_ai/remote_server.py`) is an optional
part of the project and may not be present in your copy. Any HTTP service
that follows the protocol works. When a token is set, every request carries
`Authorization: Bearer <token>`.

| Call | Request | Response |
|------|---------|----------|
| `POST {url}/v1/animate` | multipart form: `photo`, `audio` (the narration WAV), `params` (JSON: backend, preprocess, still, expression_scale, pose_style, resolution) | `202` with `{"job_id": "...", "queue": n}` |
| `GET {url}/v1/jobs/{id}` | none | `{"status": "queued\|running\|done\|error", "percent": 0..100, "error": "..."}` |
| `GET {url}/v1/jobs/{id}/result` | none | `video/mp4` bytes |

The client polls the job every 3 seconds, shows the percentage, and stops at
`speaker_ai_timeout_min`.

**Privacy of the remote mode.** The speaker photo and the narration audio are
uploaded to the server you configure. Both can identify a person. Use a server
you control or trust, and use an `https://` URL: with plain `http://` the files
and the token cross the network unencrypted. The token is read from the
environment and is never written to the scenario file. The server operator is
responsible for authentication, retention and deletion of the uploaded files.
The `local` modes (`cpu`, `cuda`) send nothing out of your machine. This is
different from the `did` engine, which also uploads to a third party.

##### `speaker_ai_*` keys

| Key | Default | Description |
|-----|---------|-------------|
| `speaker_ai_backend` | `sadtalker` | Animation backend. `sadtalker` is the only built-in one. An unknown name prints a warning with the registered names and uses the moving photo |
| `speaker_ai_device` | `auto` | `auto` (`cuda` if usable, else `cpu`), `cpu`, `cuda` or `remote`. `cuda` without a usable NVIDIA GPU warns and runs on the CPU |
| `speaker_ai_path` | `tools/SadTalker` | SadTalker folder, relative to the script. It holds `inference.py` and, optionally, the `.venv` whose Python is used |
| `speaker_ai_remote_url` | `""` | Base URL of the Remote_Server (used when the device is `remote`) |
| `speaker_ai_remote_token_env` | `SPEAKER_AI_TOKEN` | Name of the environment variable that holds the bearer token. Not set = no token is sent |
| `speaker_ai_preprocess` | `crop` | How SadTalker handles the photo: `crop`, `resize`, `full`, `extcrop`, `extfull`. An unknown value becomes `crop` |
| `speaker_ai_still` | `false` | `true` = SadTalker still mode, little head movement. `false` = head movement on |
| `speaker_ai_expression_scale` | `1.0` | Strength of the expressions. Brought back into 0.0 to 2.0 |
| `speaker_ai_pose_style` | `0` | SadTalker head pose style, 0 to 45 |
| `speaker_ai_resolution` | `256` | Face size in px: `256` or `512`. The 512 weights need `--with-512` at install |
| `speaker_ai_cache` | `true` | Reuse and store results in the animation cache |
| `speaker_ai_timeout_min` | `30` | Minutes before the animation is stopped (minimum 1) |
| `speaker_ai_batch` | `false` | Batch mode default for all steps: `true` = do not run SadTalker during the recording, queue the clips for `--run-batch` (see Batch mode). Each step can override it with its own `speaker_ai_batch`: `inherit` (default), `on` or `off` |

The keys are also listed in the console menu (`o`) and in `--help`. A scenario
saved before this feature loads unchanged: missing keys get these defaults.

##### Cache

Results are stored in `.cache/speaker-ai/<key>.mp4` next to the script (the
folder is git-ignored). The key is a SHA-256 hash of the photo bytes, the
narration audio bytes, the backend name and the settings that change the
pixels: `speaker_ai_backend`, `speaker_ai_preprocess`, `speaker_ai_still`,
`speaker_ai_expression_scale`, `speaker_ai_pose_style` and
`speaker_ai_resolution`. The device, path, remote URL, token variable and
timeout are not part of the key, so a clip made on a CPU is reused on a GPU
machine. When the same photo, narration and settings come back, the recorder
prints that the cache was used and does not run the model. A missing, empty or
unreadable cached file counts as a miss and is regenerated. With
`speaker_ai_cache: false` the cache is neither read nor written. The recorder
never deletes the cache, so remove the folder yourself to free space.

##### Progress and fallback

The console shows each stage (cache lookup, generation, compositing) and the
percentage while the backend reports one. Without a percentage, it prints the
elapsed time at least every 30 seconds.

The recording is never lost. If any AI step fails, a warning names the step
and the MP4 gets the moving photo (`motion` engine) instead. This happens when:
the backend is unknown or SadTalker is not installed (the warning points to the
install script), the Remote_Server is unreachable or answers with an error,
SadTalker fails or writes no video, the animation runs longer than
`speaker_ai_timeout_min`, the scenario has no narration, or compositing fails.
Temporary files are always deleted.

##### Batch mode

On a laptop CPU, SadTalker can take a long time, and the recording command
waits for it. Batch mode moves the slow part out of the recording: the MP4 is
finished at once with the moving photo, and the AI clips are generated later
by a separate command (overnight, or on a machine with a GPU).

Batch mode only applies to `speaker_engine: "ai"`. With any other engine the
settings are ignored. Example scenario: `scenarios/ai-speaker-batch.json`.

**Settings.**

- `output.speaker_ai_batch` (`true` / `false`, default `false`) is the default
  for all steps.
- Each step with narration (`speech`) can have its own `speaker_ai_batch`:
  `inherit` (default, use the output value), `on` or `off`. Any other value
  prints a warning and counts as `inherit`.

```json
"output": { "speaker": true, "speaker_engine": "ai", "speaker_ai_batch": true },
"steps": [
  { "type": "ask", "text": "Long question", "speech": "A long narration..." },
  { "type": "title", "text": "Intro", "speech": "Short.", "speaker_ai_batch": "off" }
]
```

The first step is queued (output default), the second is animated right away.
Both keys are also in the console menu (`o` for the output, `e N` for a step)
and in `--help`. Scenarios without these keys keep the previous behavior.

**Workflow.**

1. Record as usual. When at least one narrated step is batched, the MP4 is
   exported at once with the moving photo over the whole video, so you can use
   it without waiting. The recorder saves a copy of this MP4 (`base.mp4`,
   without any speaker overlay) and a manifest in
   `.cache/speaker-ai-batch/<name>-<date>/`, then prints the number of pending
   clips and the command to run.
2. Later, run `recmeu --run-batch`. For each pending step it
   generates the AI clip, then rebuilds the final MP4 from the base copy, with
   each clip drawn during its step (position, size and margin come from the
   settings saved in the manifest). The audio and the length do not change.
   The new file replaces the previous MP4 only when it is complete. If the
   rebuild fails, the previous MP4 is kept and a warning is printed.
3. When every clip is done and the MP4 is rebuilt, the base copy, the narration
   files and the clips are deleted, and the manifest is marked `complete`.

A queued step with no narration audio is skipped with a warning. If the queue
cannot be written, the export finishes with the moving photo and a warning.

**Mixed recordings.** Steps whose effective flag is off are animated inline
during the export, as one clip per step (a step clip, not one clip over the
whole narration track). If the animation fails for such a step, the moving
photo is shown there with a warning. When no step is batched, the recorder
makes one AI clip over the whole narration track, exactly as before. The GIF is
never changed by the batch run.

**Commands.**

| Command | Action |
|---------|--------|
| `--run-batch` | Process every manifest that has pending or failed clips |
| `--run-batch MANIFEST` | Process only that `manifest.json` |
| `--list-batch` | Print, for each recording, the MP4 name, the number of pending, done and failed clips, and whether it is complete. Prints that the queue is empty when it is. It does not load the AI package |

`--run-batch` prints the progress as `[position/total]` for each clip. Both
commands run without a browser.

**Retry, resume and Ctrl+C.**

- A clip that fails is marked `failed` with the reason, and the run continues
  with the next one. The manifest is saved after every clip.
- Run `--run-batch` again to resume: `pending` and `failed` clips are processed,
  `done` ones are skipped.
- **Ctrl+C** stops the run. The clip in progress stays `pending`, finished
  clips are kept, and the next run continues from there.
- A manifest that is not valid JSON is skipped with a warning naming the file.
  If its base copy is missing, its clips are marked `failed` and the other
  manifests continue.

**Exit codes of `--run-batch`:** `0` all went well or nothing was pending,
`1` at least one clip or rebuild failed, `130` interrupted with Ctrl+C.

**Cache.** Clips use the same animation cache as the inline mode. If the same
photo, narration and settings were already generated, the cache result is
reused and SadTalker does not run.

**Disk use.** The base copy is a full-length MP4 and stays until all clips of
that recording are done, so a recording with queued clips uses about twice the
space of its MP4 until then. Failed or pending clips keep it. The
`.cache/speaker-ai-batch/` folder is git-ignored. If you no longer want a
queued recording, delete its folder there.

### Example

```json
{
  "target": { "type": "web", "url": "https://example.com/chat",
              "answer_selector": ".message.assistant" },
  "timing": { "typing_delay_ms": 45, "pause_after_step": 3 },
  "output": { "name": "demo", "mp4": true, "gif": true },
  "steps": [
    { "type": "manual", "message": "Log in, then press Enter", "until": "enter", "hide": true },
    { "type": "title",  "text": "Live demo", "subtitle": "Ask the oracle", "seconds": 4,
      "typewriter": true, "typewriter_ms": 70 },
    { "type": "ask",    "text": "What is OVH OPCP?",
      "bubble": "We ask the oracle", "bubble_target": "textarea" },
    { "type": "bubble", "text": "The answer cites its sources", "target": ".message.assistant",
      "seconds": 4 }
  ]
}
```

Missing keys get their default values when the file is loaded, so a
hand-written scenario only needs the fields it changes.

## Settings reference

**Target, web:** `url`, `input_selectors` (the first visible one is used),
`send_selector` (empty means press Enter), `answer_selector`, `ignore_https_errors`.

**Target, terminal:** `cwd` (relative to the script), `prompt` (`{cwd}`
placeholder), `title`, `font_size`, `load_profile` (load `~/.bashrc` / the
PowerShell profile). Bash only: `shell_exe` (`auto` | `wsl` | `git` | path to a
bash executable), `wsl_distro`, `user`.

**Timing:** `typing_delay_ms`, `pause_after_step` (time left for viewers to
read), `max_wait_per_answer` and `answer_stable_for` (web: an answer is
complete once it has stopped changing for this long), `manual_timeout`
(0 = wait forever).

**Output:** `name`, `width` / `height`, `mp4`, `music` (audio file mixed into
the MP4: looped, faded out at the end, path relative to the script; empty means
no sound), `music_volume` (default 0.25), `tts_engine`, `tts_language`, `tts_voice_female`,
`tts_voice_male`, `tts_speed`, `tts_volume` (see Narration), `speaker`,
`speaker_folder`, `speaker_photo`, `speaker_position`, `speaker_size`,
`speaker_margin`, `speaker_motion` (see Speaker photo), `speaker_engine` and the
`speaker_ai_*` keys, including `speaker_ai_batch` (see AI animated speaker and
Batch mode), `gif`, `gif_speed`, `gif_fps`,
`gif_width`, `delete_raw` (delete the raw `.webm`, which may still show the
hidden steps), `browser_path` (empty means use Playwright's own Chromium).

## Secrets

Mark passwords and other secrets as secret so they're never stored in a
scenario. Secret values are asked in the console **before** the recording starts (`type` steps with `secret: true`
and `secret` steps). Credential scripts such as `creds-openstack*.{sh,ps1}`
are sourced by hidden steps. Keep them out of version control.

## Included scenarios

| File                                      | Target     | Content                                   |
|-------------------------------------------|------------|-------------------------------------------|
| `oracle.json`                             | web        | Questions to the OPCP oracle chatbot      |
| `opcp-documentation-augmented-olala.json` | web        | Login + OPCP "document adapter" (augmented documentation) |
| `openstack-powershell.json`               | powershell | OpenStack CLI commands from PowerShell    |
| `openstack-bash-opcp-simulator.json`      | bash       | OpenStack CLI against the OPCP simulator  |

## How it works

- **Web:** Playwright drives Chromium and records the viewport through its
  built-in video recording.
- **Terminals:** a persistent PowerShell or bash process runs the commands. A
  marker echoed after each command shows when it has finished. The output is
  streamed into a terminal look-alike HTML page that Playwright records.
- **Export:** each step is timed. ffmpeg then drops the hidden segments,
  encodes the MP4 (H.264, at 25 fps), and builds the GIF with a palette pass,
  sped up and scaled to `gif_width`.
