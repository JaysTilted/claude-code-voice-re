# Claude Code 2.1.340 Native Voice Mode (/voice): End-to-End RE Report

**Target:** `/home/jay/.local/bin/claude` → symlink to `/home/jay/.local/share/claude/versions/2.1.340` (284MB Bun-compiled standalone ELF).
**SHA256:** `cbb5466c580f0d0dbff671571eba215867736d43af8e7b894446fd4393aac5b4`
**Method:** REA (reverse-engineer-anything skill v63, cli_package_version 7.1.0) + manual Bun module-graph extraction. `rea inspect-artifact` on the ELF returned node_count=1 (Bun standalone format has no extraction reader), so the `.bun` section (210,247,747 bytes) was extracted with `dd`, strings dumped (1,481,324 lines), and 149 embedded modules parsed out of the module table, including the native `audio-capture.node` addon (1,072,904 bytes).

All offsets below are byte offsets inside `bun-section.bin` (the `.bun` section of the ELF), unless stated otherwise.

---

## 1. Trigger

Voice mode is triggered by keybindings and the `/voice` slash command. Two distinct key paths exist: `ctrl+v` (primary voice key) and `alt+v` (alternate). The keybinding tables sit adjacent to other action bindings (`chat:sendNow`, `settings:fixUsage`, `heldMessage:alwaysDeliver`, `agents:rename`).

**Evidence:**

- `0xba64e8`: `ctrl+v` in the keybinding table alongside `chat:sendNow`, `settings:fixUsage` (primary voice trigger).
- `0xd5070d`: `alt+v` in a second keybinding table alongside `heldMessage:alwaysDeliver`, `agents:rename` (alternate voice trigger; `lastPressHadAlt` UI state at `0xc0b64f` tracks whether the last press included Alt).
- `0xfe4c63` and `0x110d005`: `/voice` command registration strings (two registration sites: command table and slash-command help).
- `0x10366bd`: feature flag `allow_voice_mode` with mode config values `[hold|tap|off]` and `/voice` subcommands `[hold|tap|off|call|hangup|mute|unmute]`.
- `0x1428c86`: onboarding hint `Use /voice for push-to-talk dictation` (shown alongside `/tui fullscreen`, `/ultrareview`).
- `0x1285c00`: `/voice` command registration block: voice call availability checks, login requirements (`Voice calls need a Claude.ai account. Run /login.`), organization policy checks (`Voice calls are disabled by your organization's policy.`), network checks, macOS SSH limitations, and the claude.ai login requirement: `Voice mode needs a claude.ai login, and Claude Code does not use one under an organization sign-in. To use voice mode, run /login and choose the account or organization that has your Claude subscription (individual, Team, or Enterprise).`
- Env var `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` gates voice calls: `Voice calls are off because CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC is set. Unset it to call.` (`0x1285c00` block).
- `0xc0b641`: UI state `voiceWarmingUp` (warming-up state shown while the mic/session initializes).

---

## 2. Audio Capture

Capture is a three-tier fallback chain, all resolved at runtime per platform:

1. **Native NAPI addon** `audio-capture.node` (loaded from `../audio-capture.node` relative to the bundle, or `./vendor/audio-capture/`), identified by the `coder-audio` identifier. This is the primary path.
2. **arecord** (ALSA) fallback, probed via `/proc/asound/cards` (`linuxAlsaCardsProbe`, `arecordProbed`).
3. **SoX** (`rec` command) fallback.

Format is S16_LE (16-bit signed little-endian PCM). Silence detection runs on the captured stream (`silenceDetection`, `isNativeRecordi...` state flags at `0xc4f167`). Platform-specific install hints are embedded: macOS via brew, Ubuntu/Debian via apt, Fedora via dnf, WSL2 via PulseAudio backend.

**Evidence:**

- `0x12865d3`: audio-capture reference block: NAPI addon loading (`../audio-capture.node`), vendor path (`./vendor/audio-capture/`), `coder-audio` identifier, S16_LE format, `arecord` probe, `/proc/asound/cards`, SoX `rec` command, platform-specific install instructions, WSL2 PulseAudio backend.
- `0xc4217e`: first `arecord` hit in the binary (ALSA fallback path).
- `0xc4f167`: state table: `arecordProbed`, `linuxAlsaCardsProbe`, `nativeRecordingActive`, `activeRecorder`, `forwardedStartGeneration`, `silenceDetection`, `isNativeRecordi` (recording state machine flags).
- Extracted module `extracted-modules/audio-capture.node` (1,072,904 bytes): the native addon itself, extracted from the Bun module graph.
- `0x14c1200`: `Couldn't start recording. Check that your microphone is accessible.` (user-facing error when all capture tiers fail).
- `0x1285c00` block: `Call ended. The microphone or speaker is gone. Connect one, then run /voice call.` (runtime device-loss handling).

---

## 3. Transcription

Dictation transcription runs over a WebSocket connection to Anthropic's speech-to-text endpoint. The pipeline uses a compressed whisper model (`tengu_compressed_whisper`) and streams audio chunks live.

**Pipeline (voice_stream lifecycle, `0x1285500`):**

1. `[voice_stream] Connecting to` the endpoint.
2. `[voice_stream] WebSocket connected`.
3. `[voice_stream] Sending initial KeepAlive` then `[voice_stream] Sending periodic KeepAlive` (21 KeepAlive hits in the binary).
4. `[voice_stream] Sending audio chunk:` per captured chunk.
5. `[voice_stream] Promoting unreported interim before` / `Promoting unreported interim to final (unknown transcription error chars pending)`: interim transcripts are promoted to final when the stream ends.
6. `[voice_stream] Finalize resolved via` then `[voice_stream] Sending CloseStream (finalize)`.
7. Error paths: `[voice_stream] Server error:`, `[voice_stream] TranscriptError: post_closestream_endpoint`, `[voice_stream] Message received (unstructured error frame (keys:`, `[voice_stream] Ignored a frame that is not a message`, `ws closeConnection closed: code`.
- `[voice_stream] Dropping audio chunk after CloseStream: safety_timeout` (late chunks dropped after finalize).

**WebSocket protocol (`0xfe4c4d`):**

- Endpoint: `/api/ws/speech_to_text/voice_stream`.
- Message types: `{"type":"CloseStream"}` (3 hits), `{"type":"KeepAlive"}`.
- Server events: `voice-kept-text`, `voice-auto-stop`.
- Stop conditions: `dictation stopped: the terminal detached`, `dictation stopped: the prompt lost focus`, `dictation stopped after dictation stopped at its with no new words` (silence-based auto-stop).

**Model/telemetry:**

- `0xe3181c`: `tengu_compressed_whisper` in the tool/command table (the compressed whisper model used for dictation).
- `0xde6195`: `voice_transcription_connection_failed_cli` (5 total `voice_transcription` hits; connection-failure telemetry).
- `0x14c1200`: `tengu_voice_silent_drop_replay` and `tengu_voice_recording_completed` telemetry events.

**Voice calls (real-time, distinct from dictation):** use `VOICE_STREAM_BASE_URL` (`0xba1322`), opus codec (285 hits, `0xba7b19`), and `HostVoiceCall` (`0xba6896`) with `voice:callMute` (`0xba62f6`) and `voice:callHangUp` (`0xba6ad3`). `speechSynthesis` appears at 4 locations (first at `0xccfff6`) for TTS output in calls.

---

## 4. Prompt Injection

When transcription finalizes, the transcript is injected directly into the prompt input. In hold mode, the prompt is submitted automatically when the hold-to-talk key is released.

**Flow (`0x14c1200`):**

- `[voice] finishRecording: stopping recording, transitioning to processing`.
- `[voice] Recording stopped chunks); replaying on fresh connection` (buffered chunks replayed if the connection dropped).
- `[voice] Final transcript assembled`.
- `[voice] Injecting transcript (` followed by error event `voice_transcription_finalize_failed`.
- `0x10348ca`: `Submit the prompt when hold-to-talk is released (hold mode only)` (the setting that controls auto-submit on release).
- `0xcdc83b`: `prompt_injected` in the event/action table (telemetry for the injection step).
- `0x10006ca`: `dictation stopped: the prompt changed, [voice] text sent or edited, finishingtypedIntoEmpty` (stop conditions tied to prompt state: if the user edits the prompt while dictating, dictation finishes; typing into an empty prompt is handled).
- `0xc0b7d9`: `voiceError` UI state; `0xc0b65e`: `voiceFooterHintUnderCap` (footer hint shown under the character cap).

**Env var:** `CLAUDE_CODE_VOICE_FORWARD_INTERIMS_TYPED` (`0xba0bc5`) controls whether interim transcripts are forwarded as typed text into the prompt input (live typing effect) versus only injected at finalize.

---

## 5. Hold-vs-Tap Modes

Two interaction modes, selected via `allow_voice_mode` config (`0x10366bd`), values `[hold|tap|off]`:

- **Hold mode:** hold the key (ctrl+v / alt+v) to speak; recording starts immediately on key-down (`[voice] handleKeyEvent: idle, starting recording session immediately`); on release, recording finishes and the prompt is submitted (`Submit the prompt when hold-to-talk is released (hold mode only)`, `0x10348ca`). Release-timer fallback: `[voice] No auto-repeat seen, arming release timer via fallback` (`0x14c1200`) handles terminals that don't deliver key-release events.
- **Tap mode:** tap once to start recording, tap again to send. Toggle flow: `[voice] toggle: finishing recording` / `[voice] toggle: starting recording` (`0x14c1200`). Tap mode has timeout guards: `[voice] Toggle timeout auto-finishing` and `[voice] Toggle max-duration cap auto-finishing` (`0x14c1200`).
- **Off:** voice mode disabled via config.
- `/voice` subcommands: `[hold|tap|off|call|hangup|mute|unmute]` (`0x10366bd`).
- Dictation language setting exists; unsupported language falls back to English (`0x12865d3` block).

---

## 6. Agent-View Behavior

Hold mode also works in agent view (the Orca/agent session view). The recording state machine handles terminal handover and focus changes:

- `[voice] terminal handed over, finishing` (terminal handover finishes dictation).
- `dictation stopped: the terminal detached` / `dictation stopped: the prompt lost focus` (`0x14c1200`).
- `[voice] Focus timeout tearing down session` (focus lost long enough tears the session down).
- `[voice] Focus gained, starting recording session` (regaining focus restarts recording).
- `[voice] cancelRecording: discarding without submit` (cancel path discards the transcript).
- `0xc0b783`: `voiceOnRow1` UI state (voice indicator on the first row of the input area).
- `0xce2784`: `speech_balloon` (the UI element that renders voice activity).
- `0xc62a87`: `voiceSessionBegan` in the session event table (marks session start for telemetry).

---

## Appendix: REA tooling used

- `rea inspect-artifact` on the ELF: `inspect-summary.json` (node_count=1, root only; Bun standalone has no extraction reader).
- `rea extract-artifact` failed on ELF (`Artifact format has no extraction reader: elf`), so the `.bun` section was extracted manually with `dd` and the module table parsed with `parse_modules.py` / `extract_all.py` (149 modules extracted, 42 zstd-compressed modules decompressed with Python zstandard stream_reader).
- `rea analyze-javascript-application` failed on the ELF (`accepts only a directory or an .asar file`), so modules were extracted to a directory first.
- REA skill installed at `~/.claude/skills/reverse-engineer-anything/` (SKILL.md + references/), MCP server registered in `~/.claude.json`, `claude mcp list` shows `rea: ... /rea mcp - ✔ Connected`.