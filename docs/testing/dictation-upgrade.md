# Dictation upgrade checks

## Synthetic replay on Apple Silicon

On December 12, 2026, JiSpr processed 36 short English clips on one Mac.
The macOS Samantha, Daniel and Karen voices each read the same 12 phrases
at 175 words per minute. Inputs were mono 16 kHz signed 16-bit PCM.

| Warm local model | Median dispatch | 95th percentile | Recognition edits per 405 words | Exact final terms |
| --- | ---: | ---: | ---: | ---: |
| MLX Whisper Small English | 47.0 ms | 92.6 ms | 6 | 27 of 30 |
| MLX Whisper Large v3 Turbo | 93.7 ms | 124.9 ms | 1 | 29 of 30 |

Each model processed every recording once. Timing started with a captured
buffer and included peak scanning, pending audio save, profile lookup, local
recognition, rules and delivery to a fake text sink. It excluded device shutdown,
real hotkey queues, Accessibility calls, LM Studio, actual pasting and rendering.
The 95th percentile is the 35th sorted observation of 36. Recognition edits
use case-folded word edit distance on the raw transcript. Exact terms count
case-sensitive matches in the final text.

The app profile contained all ten expected technical terms and names. This
favors recognition on these particular phrases. All six renditions across
the two models of “Send the report on Friday, sorry, Thursday before lunch”
retained the request and ended up specifying Thursday. Evaluate real voices
and unanticipated names separately before choosing a default model.

With parakeet-mlx 0.8.1, direct PCM and FFmpeg input produced identical log-mel
features on all 36 recordings. The median times were 1.2 ms and 24.6 ms,
respectively. This check used the real MLX frontend with a simulated decoder.
It excluded model inference and temporary file creation. The Parakeet v3 and
Ultra weights were not installed.

## Manual checks before rollout

1. In Guided Setup, compare the same three phrases with two installed models.
   Cancel a comparison during loading. Confirm previous dictation resumes once
   the model is released and no practice audio appears in history or recovery.
2. Enable live preview. Hold Fn, pause, then complete the sentence. Check for
   one insertion on release. Repeat with Escape, then Stop during recognition.
   Check that neither canceled run types or presses Enter.
3. Dictate in TextEdit and in a browser field. Move focus while processing.
   Check Held and Paste Last. Verify undo and raw restore in the original
   field, including an emoji. Modify the text and confirm replacement is refused.
4. With clipboard preservation on, copy rich text, dictate, then paste into a
   separate document. Repeat while copying a new item during JiSpr's paste.
   The newer item should win.
5. Give a code editor a literal app profile. Try a relative path and a spoken
   Enter command. Switch to another app and confirm normal settings return.
   Test local translation, unavailable LM Studio and short cleanup deadlines.
6. In hands-free mode, compare fixed and adaptive pauses with hesitations and
   background noise. Track splits as well as last-word-to-dispatch latency.
   Test Apple Dictation with installed and missing locales on macOS 26 or later.
7. Compare Parakeet v3 and Ultra with vocabulary boosting off and on. Check
   false positives on similar-sounding ordinary words. For a larger corpus,
   use the [private benchmark workflow](../../benchmarks/README.md).
