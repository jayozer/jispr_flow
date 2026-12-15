# JiSpr Flow

Local-first desktop dictation for macOS, Windows, and Linux. Speak into a
push-to-talk or hands-free session; local Whisper or Parakeet transcribes; deterministic
rules and an optional local LM Studio model clean the text; JiSpr inserts one
polished copy into the focused app.

Audio stays on your computer. Transcripts are sent only to your configured
local LM Studio server, if enabled. Known cloud AI endpoints are refused.

> The product is **JiSpr Flow**. The command and Python package remain
> `local-flow` and `local_flow`.

## One-click install or update on this Mac

In Finder, double-click [Install JiSpr.command](<Install JiSpr.command>).
It builds the current checkout, installs **JiSpr.app** in **Applications** and
opens it. Update your checkout first if you want changes from another branch
or machine. The installer leaves your Git branch and local edits in place.

You need Apple Silicon, full Xcode, XcodeGen, uv, LM Studio and an Apple
Development or Developer ID Application signing identity in Keychain. Open
LM Studio once to make its `lms` command available. Run the installer as
your usual Mac user. Finish any dictation before starting the update.

- **Writing models.** The installer checks installed files even when the
  models are unloaded. It downloads only missing S1-mini MLX 8-bit and
  Qwen4 35B-A3B Q4_K_M models through LM Studio. Allow about 38 GB for
  the two downloads plus space for the build. It keeps your selected
  writing backend and leaves model loading to LM Studio.
- **Permissions.** The installer uses the existing app's signing certificate.
  If it cannot match that identity it stops before replacing JiSpr. On
  releases that support permission checks, it compares Microphone,
  Accessibility and Input Monitoring before and after the swap. Lost access
  or a launch failure triggers a rollback. First installs still require
  your [macOS approvals](#4-grant-permissions-then-restart-the-app).
- **Cleanup.** After launch, the installer keeps the previous app as a ZIP in
  `~/Library/Application Support/JiSpr/Rollback/`. It moves older managed
  backups and obsolete project disk images to Trash. It also checks the
  Applications folders, Desktop, Downloads and Xcode build folders for other
  JiSpr copies at the same version or earlier. It skips links and newer builds.
  The installer leaves personal settings, speech models and history in place.

For a preview without downloading, building or replacing the app, run
`"./Install JiSpr.command" --dry-run` from the repository root.

## Ultra-fast local setup: Parakeet + S1-mini MLX

For responsive English dictation on Apple Silicon, pair **Parakeet v3** for
speech recognition with **S1-mini by Superwhisper, MLX 8-bit** for writing
polish. Parakeet turns your voice into text; S1-mini removes fillers, handles
self-corrections, and formats punctuation and spoken numbers. Both run locally.

After [building and launching JiSpr](#new-machine-start-here):

1. In LM Studio, download and load
   [S1-mini MLX 8-bit](https://huggingface.co/mlx-community/S1-mini-MLX-8bit),
   then start the local server under **Developer → Start Server**.
2. Open JiSpr **Settings → Models → Speech Recognition**. Set Preset to
   **custom**, Backend to **mlx-parakeet**, Model to
   `mlx-community/parakeet-tdt-0.6b-v3`, and Language to **en**.
3. Under **Writing Polish**, select Backend **lmstudio**, click **Refresh**,
   and explicitly choose **S1-mini by Superwhisper (s1-mini-mlx)**, or the
   corresponding S1-mini MLX identifier shown by your server.
4. Click **Save Changes**, wait for **Ready**, then hold **Fn** to dictate.

This setup uses the **custom** recognition preset. For a lighter speech
model, choose the existing **fast** preset (Whisper Small English) and
keep S1-mini selected for polish. See [S1-mini's supported behavior and
limits](#s1-mini-by-superwhisper-english-writing-polish) before using custom
instructions or rewriting features.

For hardware planning, allow **16 GB of unified memory**, or **24 GB** for
comfortable multitasking. These are recommendations, not measured minimums.
Actual response time depends on the Mac, recording length, and whether models
are already loaded. End-to-end speed comparisons remain to be measured.

## Automatic writing model routing

Use **Automatic (auto)** to keep routine English dictation on S1-mini and
use Qwen4 for rewrites. This is optional and leaves speech recognition alone.

1. Start the local LM Studio server. Load both models to avoid a cold start.
2. In **Settings → Models → Writing Polish → Backend**, choose **Automatic (auto)**.
3. Click **Refresh**. Set **English cleanup** to `s1-mini-mlx` and **Rewriting**
   to `qwen/qwen4-35b-a3b`, or use the corresponding IDs on your server.
   Set the recognition language to **en** for routine English dictation.
4. Click **Save Changes**. After dictating, see **Settings → Advanced →
   Last Dictation → Writing route** for the result and cleanup time.

JiSpr checks the current task, language, style and cleanup level locally.
It applies per-app overrides before choosing a model. There is no extra
model call to classify a sentence. Saying “email” in a sentence doesn't
switch models. Choosing the email style does.

| Task or setting | Default route |
|---|---|
| Developer Mode or cleanup off | Skip model cleanup |
| Spoken key actions, code commands, dictionary additions or snippet triggers | Local rules |
| Translation, automatic transforms, custom instructions or styles, high cleanup or email style | Qwen4 |
| Non-English or automatic language detection | Qwen4 because the language of each utterance is unconfirmed |
| Light or medium English cleanup with standard default, chat, casual or professional style | S1-mini |
| Explicit voice commands or edits to selected text | Qwen4 |

Each dictation uses at most one writing model. S1-mini can split long text
into chunks. If the chosen model times out, fails or changes protected details,
JiSpr uses local rules for the dictation. A failed selection edit leaves the
selection intact. Switch back to **lmstudio** for the saved single model or
**rules** to skip model polish.

On [24 synthetic English examples](benchmarks/README.md#automatic-writing-comparison),
automatic routing matched 23 references exactly and retained all 31 protected
terms. Median warm cleanup took 34 ms. Speech recognition, model loading and
insertion are separate costs.

## Tune dictation on this Mac

See the [synthetic replay results and manual checks](docs/testing/dictation-upgrade.md)
for a comparison of Small English and Turbo on the same clips.

- **Compare speech models.** Open **Guided Setup & Models → Compare on My Voice**.
  Record up to three short phrases of 15 seconds each. Include a typical sentence,
  a correction and a few names. Select verified local models for your language.
  Compare exact spellings alongside median recognition time. The app pauses
  dictation during recording and comparison. Audio stays in memory and is
  discarded when you clear or close the comparison. Your active model stays
  selected until you explicitly apply a different one.
- **Watch the delay.** In **Settings → Advanced → Last Dictation**, check the time
  from key release or detected end of speech through insertion dispatch. Queue
  includes capture shutdown and recovery work. The total excludes the destination
  app's rendering time. A model's recognition time alone excludes cleanup and paste.
  JiSpr warms local MLX Whisper folders and loaded Parakeet models on their inference
  workers. Appearance changes apply without rebuilding the engine.
- **Limit cleanup time.** In **Models**, set `live_polish_timeout` in seconds.
  For example, try `0.3` with a responsive local model. If time runs out, JiSpr
  uses the rule-based text once and discards late output. The default `0` keeps
  the normal server timeout. This limit applies to live dictation.
- **See drafts while holding Fn.** Choose **Writing → Streaming → live-preview**.
  The pill displays provisional text. Release the key for one final recognition
  of the full recording. Drafts never type into the field. In hands-free mode
  **Advanced → Adaptive pauses** starts at 360 ms and allows more time after
  hesitations, up to your silence cutoff. Shorter configured cutoffs still win.
- **Teach the app your vocabulary.** Add a bundle identifier, such as
  `com.apple.dt.Xcode`, in **App Modes**. Choose a cleanup level and style or
  inherit the defaults. Add relevant spellings, one per line. When context styles
  are enabled, these terms and approved corrections for that exact app can guide
  recognition. JiSpr limits app hints to 32 terms and 500 characters before
  adding the global dictionary. Profiles live in `app_profiles.json`.
- **Dictate code and paths.** Choose **Developer Mode** (`cleanup_level = "literal"`)
  globally or for one app. This retains the recognizer's text and bypasses cleanup,
  substitutions, translation, snippets, dictionary commands and spoken key actions.
  The global setting takes precedence over app overrides. Recognition itself can
  still add punctuation or mishear a term.
- **Translate locally.** In **Writing**, set a target language such as `French`.
  Enable cleanup and choose **Automatic (auto)** or a single general-purpose
  model in LM Studio. Leave the target empty to switch translation off.
  Rules, an unavailable model or S1-mini alone leave the original language intact.
- **Insert today's date or copied text.** Snippets can include `{date}` (YYYY-MM-DD),
  `{time}` (24-hour HH:MM) or `{clipboard}` (plain text, up to 32,000 characters).
  A matching spoken trigger expands the template after cleanup. Clipboard
  expansions skip saved dictation history and stay out of the writing request.
  They can still appear in session review and the destination app.

### Recover a dictation

If the destination app, accessible field or caret changes during processing,
JiSpr holds the result when it can detect the change. **Copied** means the text
is on the clipboard. Use the menu bar's **Last Dictation → Paste Last** or
**Copy Last** to recover it. The last result is kept in memory for this engine
session. **Undo Last Dictation** and **Restore Raw Transcript** require an
unchanged, verifiable insertion at the caret in the original field. These actions
decline when the target lacks the required Accessibility support, an existing
selection was replaced or the dictation included key actions.

**Writing → Preserve clipboard** restores the previous macOS pasteboard after a
short wait unless another copy intervenes. It is optional because some apps
take longer to consume a paste. Clipboard-only delivery leaves the text available.

### Optional Apple speech engine

On macOS 26 or later, install a language in **System Settings → Keyboard →
Dictation**. In JiSpr's **Models**, choose the custom preset and **Apple
Dictation**, then set a specific language such as `en` or `en-US`. The bundled
helper uses installed on-device speech assets. It accepts microphone audio and
mono 16-bit WAV input. It never downloads language packs. Switch to a different
local engine if your language isn't installed. The Python adapter uses
`JISPR_APPLE_SPEECH_HELPER`, which the native app sets automatically.

## New machine? Start here

**The native macOS app (JiSpr) is the primary way to run this.** The Python
`local-flow` engine underneath it is a component, not the finished product — stop
after `uv sync` and you have the engine only, not the app.

**1. Get the actual latest.** There are no tagged releases, so "latest" is always
the tip of `main`:

```bash
git clone https://github.com/jayozer/jispr_flow.git   # fresh machine
# ...or, in an existing clone:
git checkout main && git pull
```

**2. Verify you really have it** — a fork or a stale branch looks just like a good
clone. All four must be true:

```bash
git remote -v              # points at github.com/jayozer/jispr_flow
                           # (if it's your fork, add an `upstream` remote or re-clone)
git branch --show-current  # prints: main
git status                 # says "up to date with 'origin/main'"
ls macos/JiSpr             # exists — this directory IS the native app
```

If `macos/JiSpr/` is missing you do **not** have the app; fix the remote/branch above.

**3. Install the bundled app** with the [one-click installer](#one-click-install-or-update-on-this-mac).
For a development build running the engine from this checkout, use the following command.

```bash
./script/bootstrap.sh
```

It checks prerequisites (full Xcode, `uv`, `xcodegen`), installs the engine,
generates the Xcode project, then builds and launches JiSpr.app. See
[Native macOS app (JiSpr)](#native-macos-app-jispr) for the step-by-step version and
the manual follow-up (LM Studio, permissions, model selection).

## Quick start: Apple Silicon Mac

> This runs the **dictation engine directly from the command line** — no app. For
> the native menu-bar app (recommended), see
> [New machine? Start here](#new-machine-start-here).

Requirements: [uv](https://docs.astral.sh/uv/), macOS microphone permissions,
and optionally [LM Studio](https://lmstudio.ai/) with a local instruct model
loaded and its server running.

```bash
git clone <repository-url>
cd jispr_flow
uv sync --all-extras
uv run local-flow setup
```

For the recommended accurate local setup, edit
`~/.config/local-flow/config.toml` or use the native Settings app:

```toml
asr_profile = "accuracy"
asr_language = "en"

# Optional local-LLM cleanup. Use rules to run without LM Studio.
polish_backend = "lmstudio"
lmstudio_model = ""

floating_pill = true
pill_style = "compact"
hotkey = "fn"
```

Then verify and run:

```bash
uv run local-flow check
uv run local-flow demo
uv run local-flow run --pill
```

Hold **Fn**, speak, and release. Press **Esc** while recording to discard.
The first MLX run downloads the selected model once; later launches use the
local cache.

Without a prior `uv sync`, the equivalent one-shot command is:

```bash
uv run --extra mlx-asr --extra audio --extra desktop local-flow run --pill
```

### S1-mini by Superwhisper (English writing polish)

S1-mini works after Whisper or Parakeet: speech recognition produces text,
then S1-mini cleans up that text locally through LM Studio.

1. In LM Studio, download and load
   [S1-mini MLX 8-bit](https://huggingface.co/mlx-community/S1-mini-MLX-8bit)
   for the Apple Silicon setup above, and start the local server. The official
   [S1-mini GGUF](https://huggingface.co/superwhisper/s1-mini-GGUF), such as
   `s1-mini-q4_k_m.gguf`, is also supported. Switching between these formats
   does not require a JiSpr code change.
2. In JiSpr **Settings → Models → Writing Polish**, keep Backend set to
   **lmstudio**, click **Refresh**, and select **S1-mini by Superwhisper**.
3. Click **Save Changes**. JiSpr restarts its engine to apply the selection.
   After updating JiSpr's source, rebuild/relaunch the app first with
   `./script/build_and_run.sh`.

JiSpr recognizes model ids such as `s1-mini`, `s1-mini-mlx`, `superwhisper/s1-mini`, and
`s1-mini-q4_k_m.gguf`. Keep `s1-mini` in its standard model name; arbitrary
custom aliases are not detected. CLI users set `LOCAL_FLOW_LMSTUDIO_MODEL`
to the exact id exposed by their LM Studio server. Select an explicit id
when several models are available; Auto-select uses the first server-listed model.

JiSpr supplies the exact S1-mini prompt, temperature zero, and non-thinking
assistant prefix automatically. It uses LM Studio's
[raw completion endpoint](https://lmstudio.ai/docs/developer/openai-compat/completions),
so the LM Studio chat thinking toggle does not affect JiSpr's requests.

The following limits apply when S1-mini is your only writing model.
[Automatic routing](#automatic-writing-model-routing) sends rewrites and
multilingual tasks to a second model.

- **English only.** A configured non-English ASR language uses rules. `auto`
  does not identify the transcript language for polish; use S1-mini with English
  dictation, or select a multilingual general-purpose model for mixed languages.
- Built-in **default**, **professional**, **casual**, **chat**, and **email** styles
  map to S1-mini's supported controls. Default/professional/casual allow lists;
  chat uses prose; email enables email layout. Cleanup **none** stays verbatim;
  light/medium use S1-mini normalization; high uses the same normalization with
  a warning because S1-mini does not offer general rewriting.
- Focused-field context is not sent to S1-mini. Custom system instructions or
  edited/custom styles use rules with a warning instead of silently ignoring
  those instructions. Select Gemma or another general-purpose model to use them.
- Utterances containing spoken commands, code-syntax commands, dictionary
  additions, or snippet triggers use rules so those phrases survive. Dictionary
  spelling is still enforced; a model response that removes a matched dictionary
  term or invents a command is rejected.
- Longer transcripts split at sentence boundaries into at most 16 requests, each
  with at most 800 UTF-8 bytes of transcript (a conservative token bound).
  Oversized single sentences and emails requiring multiple requests use rules.
  Partial, malformed, timed-out, or failed output falls back for the entire
  utterance, with no partial insertion. Empty output is accepted only for
  filler/noise input; meaningful speech is retained if the model returns blank.
- General transforms and command mode require a general-purpose model. If
  S1-mini is selected, those actions report an actionable error; auto-transform
  keeps the cleaned transcript and warns. Select Gemma again to restore its
  existing polish, context, and rewriting behavior.

No new Python dependencies or bundled model weights are required. The weights
remain managed by LM Studio. Model terms are in the publisher's
[license](https://huggingface.co/superwhisper/s1-mini/blob/main/LICENSE).

## What a session does

```mermaid
flowchart LR
    Idle[Idle bar] -->|hold Fn| Record[Record audio]
    Record -->|release Fn| ASR[Local ASR]
    ASR --> Rules[Cleanup rules]
    Rules --> Polish[LM Studio or rules-only]
    Polish --> Personalize[Dictionary + aliases + snippets]
    Personalize --> Insert[Paste one copy]
    Insert --> Success[Success, then idle]
```

The compact floating surface stays as a thin idle bar. It expands while
recording, shows processing after release, briefly confirms success, and then
returns to idle. Use `--no-pill` to hide it or set
`LOCAL_FLOW_PILL_STYLE=expanded` for the larger labeled version.

In the native macOS app, **Settings → Appearance → Position → Living Caret**
moves the indicator beside your text cursor while recording, processing, and
confirming insertion, then hides it while idle. It uses macOS Accessibility
to locate the caret and falls back to the bottom of the screen when an app
does not expose a usable caret. Set `pill_position = "caret"` in TOML or
`LOCAL_FLOW_PILL_POSITION=caret` to select it outside Settings. The default is
`"bottom"`; the Python `local-flow run` recording pill keeps its bottom-center
position. Living Caret shows status and microphone activity throughout dictation.

### Guided setup and model downloads

On first launch, the native app opens **Welcome to JiSpr**. Choose your language
and speech model, then explicitly download its files or verify a compatible
existing cache. Model cards show hardware requirements, size, and readiness;
downloads show byte progress with Cancel and Retry. Audio and text stay local.

Choose **Apply and continue** to save the verified local model and language.
Browsing and downloading leave your preferences unchanged. New setups can use
local rules for cleanup without configuring LM Studio. The next pages walk
through Accessibility, Input Monitoring, and Microphone access, then a practice
dictation. Click **Start practice** and say anything. When JiSpr inserts your
words in the practice field, **Finish setup** becomes available. Editing the
result keeps Finish enabled. **Try again** clears the field for a fresh attempt.

Choose **Later** to pause setup. Reopen it through **JiSpr → Guided Setup &
Models…**, or use **Settings → Models → Manage Models…** for downloads. Deferred
setup does not start the engine automatically; Start Dictation remains available
in the menu. A completed setup resumes normal startup on the next launch.

Downloaded models live under the local data directory's `models/` folder. Model
files are pinned and verified before use. A cancelled transfer is discarded and
Retry starts a fresh transfer; compatible complete caches can be reused offline.
See the [setup and download test notes](docs/testing/guided-setup-model-downloads-v1.md)
for supported models, failure behavior, and the manual checklist.

### Teach Me Once

In the native app, choose **Teach Me Once…** from JiSpr's menu after a dictation.
Edit the wording in its review window and click **Review Changes**. JiSpr offers
short word or phrase replacements; click **Remember** only for the ones you want
to reuse. **This app** limits a correction to the dictation's destination app;
**Everywhere** applies it across apps. A new dictation leaves your current edits
in place and offers **Load latest**.

Remembered corrections take effect on the next dictation without restarting.
Use **Undo last learn**, **Forget**, or **Undo last forget** to reverse a decision.
Learning affects future output; **Copy corrected text** lets you reuse the edited
version yourself. Verbatim cleanup (`cleanup_level = "none"`) keeps learned
replacements off.

This first version learns exact words and short phrases from changes made in
JiSpr's review window. It does not watch edits in other apps. Recent review text
is held in memory independently of saved history and is cleared when the engine
host exits. Only approved phrase rules are saved in `corrections.json` in the
local data directory. Dictionary entries, snippets, and settings keep their
existing files. Insertions, deletions, number-only changes, and ambiguous edits
are not offered as reusable rules. Reviews of very long passages are rejected
with an explanation; use a shorter dictation for learning. In sentence-streaming
mode the review shows the most recent inserted chunk.

The [Teach Me Once implementation and test notes](docs/testing/teach-me-once-v1.md)
include its manual checklist and branch rollback instructions.

LM Studio does **not** run Whisper. JiSpr runs MLX/faster-whisper directly for
speech recognition and uses LM Studio only for optional text cleanup and
transforms.

Parakeet v3 is also loaded directly by JiSpr; LM Studio never receives audio.
Live 16 kHz PCM goes directly to MLX. File imports and sample-rate conversion
still require FFmpeg (`brew install ffmpeg`). To use the custom backend, install
the adapter with the other extras:

```bash
uv sync --all-extras
```

```toml
asr_profile = "custom"
asr_backend = "mlx-parakeet"
asr_model = "mlx-community/parakeet-tdt-0.6b-v3"
asr_language = "auto"
```

Parakeet v3 detects its supported languages automatically. With
`parakeet_boost = true`, the adapter uses beam search to favor up to 64
prioritized terms. Test it with your own phrases because it can add latency
and bias similar words. Dictionary enforcement still runs after cleanup.
The optional [Parakeet Ultra MLX conversion by ramakairi](https://huggingface.co/ramakairi/parakeet-ultra-mlx)
is based on [Moondream's Parakeet Ultra](https://huggingface.co/moondream/parakeet-ultra)
and listed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Guided Setup verifies its pinned configuration and weights before selection.

## Recognition profiles

| Profile | Model | Best for |
|---|---|---|
| `accuracy` | MLX Whisper Large-v3-Turbo | recommended accuracy/speed balance on the evaluated Mac |
| `fast` | MLX Whisper Small.en | lowest latency and memory use |
| `custom` | configured backend and model | faster-whisper, multilingual, or custom paths |

```toml
asr_profile = "fast"
# or
asr_profile = "accuracy"
```

On one 11.3-second technical sample, Turbo reduced WER from `0.190` to
`0.048` versus Small.en while median transcription increased from `0.129s`
to `0.153s`. Results depend on hardware and voice; reproduce them with:

```bash
uv run local-flow benchmark-asr sample.wav --profile fast \
  --reference "expected words" --json /tmp/fast.json
uv run local-flow benchmark-asr sample.wav --profile accuracy \
  --reference "expected words" --json /tmp/accuracy.json
```

See [MLX evaluation](docs/asr/MLX_EVALUATION.md) for the complete methodology.

## Model benchmark

`benchmark-models` freezes one ASR transcript per recording, then sends that
byte-identical text through each requested LM Studio model. Raw audio,
transcripts, and review sheets belong under the ignored `benchmarks/private/`
directory.

```bash
uv run local-flow benchmark-models benchmarks/private/corpus.jsonl \
  --output benchmarks/private/parakeet-v3 \
  --polisher gemma-4-26B-A4B-it-UD-Q4_K_M.gguf \
  --polisher Qwen3.5-35B-A3B-Q4_K_M.gguf \
  --polisher Qwen3.5-9B-Q4_K_M.gguf
```

Complete the generated blind review sheet before applying `--reviews` together
with the saved `--benchmark-report`; JiSpr evaluates those exact saved outputs
without calling ASR or LM Studio again. It never emits a recommendation before
every output has a safety decision. To compare Whisper Turbo with the winner,
rerun the same manifest with
`--asr-backend mlx-whisper --asr-model mlx-community/whisper-large-v3-turbo`.
See [the benchmark guide](benchmarks/README.md) for the full procedure.

## Names, vocabulary, and corrections

JiSpr uses three safe correction layers:

1. dictionary terms bias Whisper before decoding;
2. the local polish model is told the canonical spellings;
3. dictionary and snippet rules enforce the final output.

The dictionary fixes exact spelling and casing. Use snippets as explicit
aliases for pronunciation-dependent ASR results; JiSpr intentionally avoids
broad fuzzy autocorrect that could change valid words.

`~/.local/share/local-flow/dictionary.json`:

```json
{
  "terms": ["JiSpr Flow", "PostgreSQL", "Kubernetes"]
}
```

`~/.local/share/local-flow/snippets.json`:

```json
{
  "snippets": {
    "juiceflow": "JiSpr Flow",
    "GSPR Flow": "JiSpr Flow",
    "sig block": "Best regards,\nJay"
  }
}
```

You can also say `add JiSpr Flow to the dictionary`, or review terms mined
from local history:

```bash
uv run local-flow learn
uv run local-flow learn --add 1 2
```

## Everyday commands

| Command | Purpose |
|---|---|
| `uv run local-flow run --pill` | push-to-talk dictation with the macOS bar |
| `uv run local-flow run --mode hands-free` | VAD-controlled dictation |
| `uv run local-flow check` | inspect models, LM Studio, microphone, and desktop setup |
| `uv run local-flow transcribe memo.m4a --polish` | transcribe an existing audio file |
| `uv run local-flow history` | list local dictation history |
| `uv run local-flow history --retry 1` | re-polish and insert a previous rough transcript |
| `uv run local-flow recover` | process audio preserved after a crash |
| `uv run local-flow transform Polish --selection` | rewrite selected text in place |
| `uv run local-flow pad --window` | open the local Markdown scratchpad |
| `uv run local-flow stats` | show local words, streaks, and app statistics |
| `uv run local-flow tray` | start the menu-bar app |
| `uv run local-flow settings` | open native macOS Settings & Personalization |
| `uv run local-flow benchmark-models …` | freeze ASR and compare local polishers |

Run `uv run local-flow --help` or `<command> --help` for every option.

## Native macOS app (JiSpr)

The native SwiftUI menu-bar app under `macos/JiSpr` is the recommended way to run
JiSpr on macOS. It drives the same local Python dictation engine behind a
redesigned menu bar and Settings UI, with Launch at Login and recovery if the
engine stops unexpectedly. It lives as a waveform icon in the menu bar (no Dock
icon); closing Settings leaves it running there — use the icon's **Quit JiSpr**
action to stop the app.

> **Fast path:** from a checkout on the latest `main`, `./script/bootstrap.sh` does
> step 1 (engine install) and the `xcodegen generate` + build/launch of step 3 in
> one command. It only *checks* for full Xcode — it does **not** run the one-time
> `sudo xcode-select` / `xcodebuild -license accept` commands in step 3, so do those
> first if you haven't. The numbered steps remain the manual equivalent, plus the
> parts a script can't do (LM Studio, permissions, model selection).

### Requirements

- Apple Silicon Mac, macOS 14 or later
- [uv](https://docs.astral.sh/uv/)
- **Full Xcode** (not just the Command Line Tools) — required to build the app
- [LM Studio](https://lmstudio.ai) for writing polish (optional — without it,
  JiSpr falls back to deterministic rules-only cleanup)

### 1. Build the dictation engine

```bash
uv sync --all-extras      # audio + asr + desktop + tray extras
uv run local-flow check   # optional: verify mic / ASR / clipboard / LM Studio
```

Plain `uv sync` installs only the core (`httpx`). Without `--all-extras` the
engine cannot capture the microphone or run local speech recognition.

### 2. Set up LM Studio (writing polish)

For the [ultra-fast local setup](#ultra-fast-local-setup-parakeet--s1-mini-mlx),
select **S1-mini MLX 8-bit** using the steps above. Gemma remains an option for
general rewriting and custom instructions; the example below installs it.

LM Studio downloads models from Hugging Face, which **requires authentication** —
anonymous downloads return `HTTP 403`.

1. Authenticate with Hugging Face (any one of):
   - Add a Hugging Face **Read** token in LM Studio's settings, or
   - `launchctl setenv HF_TOKEN <token>`, then fully quit and reopen LM Studio, or
   - `uv run hf auth login`
2. Download a model, for example:
   ```bash
   uv run hf download lmstudio-community/gemma-4-12B-it-MLX-4bit \
     --local-dir ~/.cache/lm-studio/models/lmstudio-community/gemma-4-12B-it-MLX-4bit
   ```
3. In LM Studio, load the model and start the local server:
   **Developer → Start Server** (defaults to `http://localhost:1234`).

### 3. Build and launch JiSpr.app

Building the SwiftUI app needs full Xcode. Point the toolchain at it and accept
the license (one time):

```bash
sudo xcode-select -s /Applications/Xcode.app/Contents/Developer
sudo xcodebuild -license accept
sudo xcodebuild -runFirstLaunch
```

Then build and run — the Debug build is wired to this repo's `.venv` engine:

```bash
xcodegen generate --spec macos/JiSpr/project.yml   # first time / after project.yml changes
./script/build_and_run.sh --verify
```

### 4. Grant permissions, then restart the app

For daily use, launch the bundled release from **Applications**. The Debug
build runs the engine from the project environment, which can receive separate
macOS permission checks.

1. Open **JiSpr → Settings → General → Permissions**. Click **Request Access**
   for each missing item. Allow Microphone for recording, Accessibility for
   insertion and Input Monitoring for the Fn shortcut.
2. Use **Open Settings** for a permission you previously denied. If the
   Accessibility or Input Monitoring list still points to an older copy,
   remove that JiSpr entry and use **+** to add `/Applications/JiSpr.app`.
3. Quit JiSpr completely and reopen it from **Applications**. Confirm that
   the Fn warning clears, then try a short dictation in an empty text field.

To check the installed app without recording, quit JiSpr first. The following
command asks the app to report its own macOS permission status and exit.

```bash
report=$(mktemp -t jispr-permissions)
open -g -W --stdout "$report" /Applications/JiSpr.app --args --check-permissions
cat "$report"
```

### 5. Configure the models in Settings

JiSpr has **two independent model stages** — don't confuse them:

| Stage | Where | Value |
|---|---|---|
| Speech recognition (voice → text) | Settings → Models → **Speech Recognition** | Backend `mlx-parakeet`, model `mlx-community/parakeet-tdt-0.6b-v3`; or a Whisper preset |
| Writing polish (text → clean text) | Settings → Models → **Writing Polish** | [Automatic routing](#automatic-writing-model-routing) for S1-mini and Qwen4, `lmstudio` for one model, or `rules` |

- If a speech model won't fully load under the **custom** preset, switch
  **Preset → accuracy**.
- For a single model, set **Writing Polish** to `lmstudio`, click **Refresh**, and
  **explicitly select** your polish model (e.g. `s1-mini-mlx`). Leaving it
  blank auto-selects the first loaded model, which can be the wrong one when an
  embedding model is also loaded in LM Studio.

### Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Model download fails with **HTTP 403** | Not a network/proxy issue — Hugging Face requires auth. Add an `HF_TOKEN` or log in (step 2). |
| `xcodebuild` reports "requires Xcode" or a license error | Only Command Line Tools are active. Run the `xcode-select` + `-license accept` commands (step 3). |
| *"Fn hotkey needs permission"* despite **Granted** | Quit and relaunch JiSpr — grants only apply to a freshly launched process (step 4). |
| Polish output looks unchanged (rules-only) | LM Studio server isn't running, or the wrong LM Studio model is selected (steps 2 & 5). |

### Packaging a beta build (optional)

The Debug build resolves the engine from this checkout's `.venv/bin/local-flow`.
The Release pipeline bundles that engine and its Python runtime into the app:

```bash
./script/package_beta.sh
```

Without a Developer ID certificate this produces an ad-hoc DMG for local
validation only. With Developer ID and a notarytool Keychain profile it creates
the signed, notarized friend beta. See
[Beta distribution](docs/BETA_DISTRIBUTION.md). The legacy `local-flow tray` and
`local-flow settings` commands remain available as fallbacks during beta testing.

## Important settings

Copy [.env.example](.env.example) for the complete annotated list. Environment
variables override [local-flow.example.toml](local-flow.example.toml), which
overrides application defaults.

| Setting | Values / purpose |
|---|---|
| `LOCAL_FLOW_ASR_PROFILE` | `accuracy`, `fast`, or `custom` |
| `LOCAL_FLOW_POLISH_BACKEND` | `auto` by task, `lmstudio` for one model, or deterministic `rules` |
| `LOCAL_FLOW_NORMALIZER_MODEL` | English cleanup model in automatic mode, default `s1-mini-mlx` |
| `LOCAL_FLOW_REWRITE_MODEL` | General model in automatic mode, default `qwen/qwen4-35b-a3b` |
| `LOCAL_FLOW_LMSTUDIO_MODEL` | Single model for `lmstudio`. An empty value auto-selects |
| `LOCAL_FLOW_LMSTUDIO_SYSTEM_PROMPT` | optional extra cleanup instructions |
| `LOCAL_FLOW_MODE` | `push-to-talk` or `hands-free` |
| `LOCAL_FLOW_HOTKEY` | `fn`, `space`, `f9`, or another supported key |
| `LOCAL_FLOW_CLEANUP_LEVEL` | `none`, `light`, `medium`, or `high` |
| `LOCAL_FLOW_INSERT_METHOD` | `auto`, `paste`, `type`, or `clipboard` |
| `LOCAL_FLOW_PILL_POSITION` | native macOS app: `bottom` or `caret` (Living Caret) |
| `LOCAL_FLOW_MIC_PRIORITY` | comma-separated device-name preferences |
| `LOCAL_FLOW_VAD_PRESET` | `normal` or `whisper` for quiet speech |
| `LOCAL_FLOW_DATA_DIR` | personalization, history, notes, and recovery data |

Personal data defaults to `~/.local/share/local-flow`. Do not commit `.env`,
history, dictionaries, notes, or generated audio.

## Permissions and common fixes

On macOS, grant the process you launch—your terminal for CLI use, or **JiSpr**
for the native beta—**Microphone**, **Accessibility**, and **Input Monitoring**
access under System Settings → Privacy & Security, then restart it.
In JiSpr, open **General → Permissions** and click **Request Access** to make
the app appear in the corresponding macOS privacy list.

Settings writes validated TOML only. Legacy `.env` settings remain read-only
until migrated with `uv run local-flow migrate-config --apply`; true
parent-process overrides always remain read-only.

- No bar: run with `--pill` and confirm `LOCAL_FLOW_FLOATING_PILL=true`.
- Bar appears but no recording: check Microphone and Input Monitoring access.
- Text reaches the clipboard but not the app: grant Accessibility access or
  set `LOCAL_FLOW_INSERT_METHOD=clipboard` and paste manually.
- LM Studio unavailable: dictation still inserts rules-only text; start its
  local server when you want model polish.
- Unexpected spelling: add the canonical dictionary term and an exact snippet
  alias for the observed ASR output.
- Process interrupted after capture: run `uv run local-flow recover`.
- Wayland: use hands-free mode and clipboard insertion; global hotkeys and
  synthetic typing are commonly blocked by the compositor.

### Living Caret manual checks

These checks require the native macOS app and real Accessibility access;
headless tests do not establish app compatibility or permission behavior.
The [2026-10-27 live QA results](docs/testing/living-caret-v1-live-qa.md) cover
TextEdit, Safari, a second display, cancellation, and engine recovery, with
bottom fallback observed in the ChatGPT window.

1. In **Appearance**, enable the recording pill, select **Living Caret**, and
   save. Confirm the preview changes and the idle indicator disappears.
2. In TextEdit, place the caret in a document, hold Fn, and speak. Confirm the
   indicator appears near the caret, responds to your voice, shows processing
   after release, confirms insertion, and hides again without taking focus.
3. Repeat in a browser text field and a supported editor. Move the caret and
   test near all screen edges and on a second display; the indicator should
   stay visible without covering the insertion point or capturing clicks.
4. Try a terminal, an app without readable caret bounds, and denied
   Accessibility access. Confirm fallback feedback appears at the bottom of
   the screen and the app remains responsive. Dictation still needs its usual
   microphone, hotkey, and insertion permissions.
5. Switch between compact/expanded styles, cancel with Esc, pause/restart the
   engine, and return to **Bottom of screen**. Confirm each state clears and
   bottom placement retains its usual idle behavior after relaunch.

## Documentation

- [Architecture 2.0](architecture20.md): complete pipeline, thread model,
  advanced features, configuration groups, platform behavior, and recovery.
- [Adapter overview](docs/architecture.md): short code-oriented architecture.
- [MLX evaluation](docs/asr/MLX_EVALUATION.md): benchmark harness and results.
- [Roadmap](ROADMAP.md): product sequencing and remaining work.
- [Contributor guide](AGENTS.md): repository conventions and validation.

## Development

```bash
uv run pytest
uv run ruff check .
uv run local-flow demo
```

MIT licensed. JiSpr Flow is not affiliated with or derived from Wispr Flow or
any other proprietary dictation product.
