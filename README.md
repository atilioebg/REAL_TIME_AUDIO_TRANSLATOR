# 🎙️ Real-Time Audio Translator

> **Simultaneous Portuguese → English translation for online meetings**, powered by the [Gemini Multimodal Live API](https://ai.google.dev/gemini-api/docs/live) and routed through a virtual audio cable (VB-Cable) directly into Google Meet, Microsoft Teams, or any conferencing platform.

---

## Table of Contents

- [Overview](#overview)
- [How It Works](#how-it-works)
- [Architecture](#architecture)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Running](#running)
- [Project Structure](#project-structure)
- [Module Reference](#module-reference)
- [Audio Pipeline Deep Dive](#audio-pipeline-deep-dive)
- [Tuning & Optimization](#tuning--optimization)
- [Troubleshooting](#troubleshooting)
- [Known Limitations](#known-limitations)

---

## Overview

This middleware sits between your physical microphone and any online meeting platform. It captures your voice in **Brazilian Portuguese**, streams it to Google's **Gemini 3.1 Flash Live** model via WebSocket, receives the translated **English** audio response, and injects it directly into the meeting via a virtual audio device (VB-Cable).

The other meeting participants hear you speaking fluent, natural English — in near real-time.

```
You (speaking PT-BR) → [Middleware] → Gemini API → [Middleware] → Meeting (EN audio)
```

---

## How It Works

The system is an **async Python middleware** with three main concurrent loops:

1. **Microphone Loop** — `sounddevice.InputStream` captures audio at 16 kHz / 16-bit mono.
2. **VAD Loop** — Each 32ms audio frame is analyzed by the **Silero VAD** (ONNX) model locally to detect speech vs. silence.
3. **Gemini Loop** — Detected speech frames are streamed via **WebSocket** to Gemini. When silence is detected (after the hang-time), a `turnComplete` signal triggers the model to respond. The translated English audio arrives as base64-encoded PCM chunks and is played through VB-Cable.

### State Machine (VAD)

```
         speech detected
SILENCE ──────────────────► SPEAKING ─────► sends frames to Gemini
   ▲                             │
   │     hangtime expires        │ silence detected
   │◄────────────────────── HANG ◄──────────────────
                             │
                    still in hangtime?
                    sends silence frames, waits for speech resumption
```

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                         main.py (entry point)                       │
│   Loads .env  ·  Lists devices  ·  Starts MeetingTranslator         │
└────────────────────────────┬────────────────────────────────────────┘
                             │
┌────────────────────────────▼────────────────────────────────────────┐
│                    translator_core.py                               │
│                                                                     │
│  ┌──────────────┐    audio_in_queue     ┌──────────────────────┐   │
│  │ Microphone   │ ──── PCM frames ────► │                      │   │
│  │ (InputStream)│                       │  GeminiLiveClient    │   │
│  └──────┬───────┘                       │  (WebSocket stream)  │   │
│         │                               │                      │   │
│  ┌──────▼───────┐                       └──────────┬───────────┘   │
│  │ VADController│   END_TURN_SENTINEL              │               │
│  │  (Silero VAD)│ ──────────────────────────────►  │               │
│  └──────────────┘                                  │               │
│                                    audio_out_queue │               │
│  ┌──────────────┐ ◄──── PCM chunks ───────────────-┘               │
│  │  Speaker     │                                                   │
│  │ (OutputStream│  → VB-Cable Input → Meeting Platform             │
│  │  + Jitter    │                                                   │
│  │  Buffer)     │                                                   │
│  └──────────────┘                                                   │
└─────────────────────────────────────────────────────────────────────┘
```

---

## Requirements

### System
- **Windows 10/11** (tested; Linux/macOS may work with minor adjustments)
- **Python 3.10+**
- **[VB-Audio Virtual Cable](https://vb-audio.com/Cable/)** (free) — virtual audio router
- **Google AI Studio API Key** — [Get one here](https://aistudio.google.com/apikey)

### Python Dependencies

```
sounddevice==0.5.5
numpy==2.4.4
websockets==16.0
onnxruntime==1.24.4
python-dotenv==1.2.2
```

---

## Installation

### 1. Install VB-Audio Virtual Cable

1. Download [VBCABLE_Driver_Pack45.zip](https://vb-audio.com/Cable/) (free).
2. Extract the ZIP.
3. Right-click `VBCABLE_Setup_x64.exe` → **Run as Administrator**.
4. Click **Install Driver** and restart your PC.

After rebooting:
- `CABLE Input (VB-Audio Virtual Cable)` → appears in **Playback** devices.
- `CABLE Output (VB-Audio Virtual Cable)` → appears in **Recording** devices.

### 2. Clone / Download the Project

```powershell
cd C:\path\to\your\projects
git clone <repo-url> REAL_TIME_AUDIO_TRANSLATOR
cd REAL_TIME_AUDIO_TRANSLATOR
```

### 3. Create a Virtual Environment

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

### 4. Install Python Dependencies

```powershell
pip install -r requirements.txt
```

> **Note:** The Silero VAD model (`silero_vad.onnx`) is bundled in the repository. If it is missing, it will be downloaded automatically on first run.

---

## Configuration

### 1. Create your `.env` file

```powershell
Copy-Item .env.example .env
```

Then edit `.env`:

```env
# [REQUIRED] Your Google AI Studio API Key
GEMINI_API_KEY=your_api_key_here

# Physical microphone name or index (leave blank to use system default)
# Example: MIC_NAME=Headset
# Example: MIC_NAME=43   ← use the device index shown in the device list
MIC_NAME=

# Virtual cable output device name (default works for standard VB-Cable install)
CABLE_NAME=CABLE Input

# Seconds of continuous silence before sending translation request to Gemini
# Lower = faster response but may cut sentences. Higher = more natural.
# Recommended: 2.0
HANGTIME_S=2.0

# Enable real-time VAD debug output in terminal (0 = off, 1 = on)
DEBUG_VAD=0
```

### 2. Find your device names/indices

```powershell
.\venv\Scripts\Activate.ps1
python -c "from src.translator.audio_utils import list_devices; list_devices()"
```

Look for your physical headset under **INPUT** and `CABLE Input` under **OUTPUT**. Note their index numbers and set `MIC_NAME` accordingly.

### 3. Configure your Meeting Platform

**Microsoft Teams:**
- Go to Settings → Devices → **Microphone** → Select `CABLE Output (VB-Audio Virtual Cable)`.
- Keep your headset/speakers as the **Speaker** device.

**Google Meet:**
- During a call: ⋮ → Settings → Audio → **Microphone** → Select `CABLE Output (VB-Audio Virtual Cable)`.

> ⚠️ Only change the **Microphone** setting. Keep your real speaker/headset for listening.

---

## Running

```powershell
# Activate virtual environment
.\venv\Scripts\Activate.ps1

# Start the translator
python main.py
```

You will see the audio device list, your configuration, and then:

```
[TRANSLATOR] [MIC]  Tradução simultânea ativa. Fale em Português. Ctrl+C para parar.
```

**Start speaking in Portuguese.** The meeting participants will hear English.

Press `Ctrl+C` to stop gracefully.

---

## Project Structure

```
REAL_TIME_AUDIO_TRANSLATOR/
│
├── src/
│   └── translator/               ← Python package (all core modules)
│       ├── __init__.py
│       ├── audio_utils.py        # Device discovery and audio format constants
│       ├── gemini_client.py      # Gemini Live API WebSocket client
│       ├── translator_core.py    # Core orchestrator: mic + speaker streams + queues
│       └── vad_engine.py         # Silero VAD wrapper (ONNX) + VADController
│
├── models/
│   └── silero_vad.onnx           # Pre-bundled VAD model (auto-downloaded if missing)
│
├── docs/
│   ├── VBCABLE_SETUP.md          # Step-by-step VB-Cable installation guide
│   ├── parametros_sucesso_feminino.txt   # Saved config for female voice (Aoede)
│   └── parametros_sucesso_masculino.txt  # Saved config for male voice (Charon)
│
├── tests/
│   └── test_mics.py              # Microphone diagnostic script
│
├── assets/
│   └── VBCABLE_Driver_Pack45.zip # VB-Audio Virtual Cable driver installer
│
├── main.py                       # Entry point: loads config, starts MeetingTranslator
├── requirements.txt              # Python dependencies
├── .env.example                  # Configuration template
├── .env                          # Your local configuration (not committed to git)
├── .gitignore
└── README.md
```

---

## Module Reference

### `main.py`
Entry point. Loads `.env`, displays available audio devices, validates configuration, and starts the `MeetingTranslator` via `asyncio.run()`. Handles `Ctrl+C` for graceful shutdown.

### `src/translator/translator_core.py` — `MeetingTranslator`
The main orchestrator. Manages:
- **`sounddevice.InputStream`** — Captures mic audio at 16 kHz, 512 samples/block (~32ms).
- **`sounddevice.OutputStream`** — Plays translated audio at 24 kHz, 1200 samples/block (~50ms), routed to VB-Cable.
- **`_mic_callback()`** — Called by PortAudio in a dedicated audio thread. Passes frames to `VADController`. Implements **echo suppression**: ignores the mic while the AI is speaking or within 1 second after AI speech ends.
- **`_speaker_callback()`** — Implements a **Jitter Buffer with Hysteresis**: waits for 5 chunks to accumulate before starting playback, then plays continuously until the buffer empties. A `_out_remainder` buffer stores any leftover bytes between callbacks to ensure perfect audio continuity (eliminates the "chipmunk" speed artifact).
- Two async queues:
  - `audio_in_queue` — PCM frames (bytes) or `END_TURN_SENTINEL`.
  - `audio_out_queue` — PCM chunks from Gemini (bytes).

### `src/translator/gemini_client.py` — `GeminiLiveClient`
Manages the WebSocket connection to the Gemini Multimodal Live API.

Key constants:
| Constant | Value | Description |
|---|---|---|
| `GEMINI_MODEL` | `gemini-3.1-flash-live-preview` | Live streaming model |
| `GEMINI_API_VERSION` | `v1beta` | API version |
| `GEMINI_VOICE` | `Charon` (or `Aoede`) | Text-to-speech voice |
| `OUTPUT_SAMPLE_RATE` | `22050` | Hz — Gemini output sample rate |

Protocol flow:
1. Connects to `wss://generativelanguage.googleapis.com/...`
2. Sends SETUP message (model, voice, system instruction, audio-only modality).
3. Waits for `setupComplete` ACK.
4. Starts two concurrent tasks:
   - **`_send_task`** — Reads from `audio_in_queue`, batches frames into 100ms chunks (3200 bytes at 16kHz), sends as base64 JSON. On `END_TURN_SENTINEL`, sends `{"clientContent": {"turnComplete": true}}`.
   - **`_recv_task`** — Parses incoming JSON, extracts base64 PCM audio from `serverContent.modelTurn` or `serverContent.modelDraft`, decodes, and puts into `audio_out_queue`.
5. **Auto-reconnect** with exponential backoff (up to 30s) on any WebSocket failure.

### `src/translator/audio_utils.py`
Audio constants and device utilities:

| Constant | Value | Description |
|---|---|---|
| `SAMPLE_RATE` | 16,000 Hz | Mic capture rate (required by Silero VAD and Gemini input) |
| `CHANNELS` | 1 | Mono |
| `DTYPE` | `int16` | PCM 16-bit |
| `BLOCKSIZE` | 512 samples | ~32ms per callback |

Functions: `list_devices()`, `find_device()`, `get_input_device()`, `get_output_device()`, `validate_device()`.

### `src/translator/vad_engine.py` — `SileroVAD` + `VADController`
Local, CPU-based Voice Activity Detection using the **Silero VAD** model via ONNX Runtime.

**`SileroVAD.predict(pcm_int16)`**:
1. Computes RMS volume. If below threshold (< 300), returns `0.0` (silence).
2. If RMS > 200, bypasses the neural network and returns `0.99` (loud = speech). This ensures maximum sensitivity.
3. Otherwise, runs the ONNX model and maintains LSTM state between calls.

**`VADController`** — state machine:
- `SILENCE` → `SPEAKING` when speech detected.
- `SPEAKING` → `HANG` when silence starts (still sends frames).
- `HANG` → `SPEAKING` if speech resumes.
- `HANG` → `SILENCE` + emits `end_turn` if silence persists beyond `hangtime_s`.

---

## Audio Pipeline Deep Dive

```
Microphone (16kHz PCM int16)
         │
         ▼  [512 samples = ~32ms per frame]
  ┌─────────────┐
  │  SileroVAD  │  ← ONNX model, CPU-only, ~1ms latency
  │  (VAD score)│
  └──────┬──────┘
         │ speech? → queue PCM frame
         │ silence hangtime expired? → queue END_TURN_SENTINEL
         ▼
  ┌─────────────────────┐
  │   audio_in_queue    │
  └──────────┬──────────┘
             │
             ▼  [batched to 3200 bytes = 100ms]
  ┌──────────────────────────┐
  │  Gemini Live API (wss://)│  ← PCM int16 @ 16kHz, base64 JSON
  │  gemini-3.1-flash-live   │
  │  Voice: Charon / Aoede   │
  └──────────┬───────────────┘
             │ [PCM int16 @ 24kHz, base64 chunks ~7680 bytes each]
             ▼
  ┌─────────────────────┐
  │   audio_out_queue   │
  └──────────┬──────────┘
             │
             ▼  [Jitter Buffer: waits for 5 chunks ~1s before playing]
  ┌─────────────────────────────┐
  │  sounddevice OutputStream   │  ← 24kHz, 1200 samples/block (50ms)
  │  + _out_remainder buffer    │     zero byte loss
  └──────────┬──────────────────┘
             │
             ▼
  CABLE Input (VB-Audio Virtual Cable)
             │
             ▼
  CABLE Output → Meeting Platform (Teams / Google Meet)
             │
             ▼
  Remote participants hear English 🇬🇧
```

---

## Tuning & Optimization

### Voices Available (Gemini)

Change `GEMINI_VOICE` in `src/translator/gemini_client.py`:

| Voice | Gender | Style |
|---|---|---|
| `Aoede` | Female | Clear, expressive — **best for stability** |
| `Charon` | Male | Professional, balanced |
| `Fenrir` | Male | Deep, authoritative |
| `Puck` | Male | Younger, animated |

### Latency vs. Stability Trade-offs

| Parameter | File | Lower value | Higher value |
|---|---|---|---|
| `HANGTIME_S` | `.env` | Faster response, may cut sentences | More natural, higher latency |
| Jitter buffer (chunks) | `src/translator/translator_core.py` | Lower latency, risk of glitches | Smoother audio, more delay |
| Send chunk size (bytes) | `src/translator/gemini_client.py` | Lower latency | More stable |

**Recommended (stable) configuration** — saved in `docs/parametros_sucesso_masculino.txt`:
- `HANGTIME_S=2.0`
- Jitter buffer: 5 chunks
- Send chunk: 3200 bytes (100ms)
- Voice: Charon
- Output sample rate: 24,000 Hz

### Debug Mode

Enable real-time VAD diagnostics:

```env
DEBUG_VAD=1
```

Terminal will show:
```
[VAD] Estado=SPEAKING  Prob=0.99  Vol=  1842.3  Enviar=True  FimTurno=False
```

This is essential for diagnosing microphone sensitivity issues.

---

## Troubleshooting

| Symptom | Likely Cause | Fix |
|---|---|---|
| No audio output | VB-Cable not installed or wrong device name | Reinstall VB-Cable as Administrator; check `CABLE_NAME` in `.env` |
| Speech not detected | Mic too quiet or wrong device | Enable `DEBUG_VAD=1`; check `Vol` values; adjust `MIC_NAME` |
| Audio sounds fast/chipmunk | Sample rate mismatch | Ensure `OUTPUT_SAMPLE_RATE = 24000` in `src/translator/translator_core.py` |
| Audio distorted | Incorrect sample rate | Do NOT use 16000 Hz for output; keep at 24000 Hz |
| Long delay (4+ seconds) | Hangtime too high | Lower `HANGTIME_S` to 1.0–1.5 in `.env` |
| Gemini says "I'm ready" | System instruction issue | Update `SYSTEM_INSTRUCTION` in `src/translator/gemini_client.py` |
| Echo / feedback loop | Echo suppression disabled | Check `_mic_callback` logic and `_last_ai_speech_time` threshold |
| WebSocket disconnects | Network instability | Auto-reconnect is built-in; check internet connection |
| Model not found error | Wrong model name | Use `gemini-3.1-flash-live-preview` with `v1beta` API version |

---

## Known Limitations

- **Windows only** — Tested exclusively on Windows 10/11. VB-Cable is Windows-specific. Linux/macOS would require a different virtual audio solution (e.g., PulseAudio on Linux).
- **One-way translation** — Translates only your speech (PT-BR → EN). Does not translate remote participants' speech.
- **API latency** — Irreducible 1–3 second latency from Gemini's server-side processing. This is a network + model constraint, not a code issue.
- **VAD sensitivity** — The RMS-based fallback in `SileroVAD` is aggressive (detects any sound above RMS 200). In noisy environments, background sounds may trigger the translator.
- **No speaker separation** — If multiple people are speaking near the microphone, all voices will be captured and translated.

---

## License

This project is for personal use. The Silero VAD model is used under its original license ([Apache 2.0](https://github.com/snakers4/silero-vad/blob/master/LICENSE)).

---

*Built with ❤️ using Python, Gemini Live API, Silero VAD, and VB-Audio Virtual Cable.*
