# VaaniDesk

VaaniDesk is a voice-first college fest registration desk. Students can browse
events and register by speaking in English, Hindi, or Hinglish. The screen
shows the conversation and event cards, while SQLite stores event and
registration data locally.

## Live demo

**https://stonewall-moustache-recopy.ngrok-free.dev**

The live demo is provided through an ngrok tunnel and remains available while
the local VaaniDesk server and tunnel stay running.

## Features

- Browser microphone input with speech-to-text through Gemini.
- Conversational event browsing and registration through Gemini chat models.
- Speech responses through edge-tts, with on-screen captions.
- SQLite persistence, seeded event data, capacity checks, duplicate prevention,
  conflict detection, and atomic registration swaps.
- Printable event-list fallback when voice service is unavailable.
- Read-only event and metrics endpoints.

## Requirements

- Python 3.12+
- A Gemini API key for speech recognition and dialog
- Internet access for Gemini and edge-tts voice services
- A modern browser with microphone access

## Setup

Run these commands from the project directory:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Set your Gemini API key in the same terminal where you will run the server:

```bash
export GEMINI_API_KEY="your_gemini_api_key"
```

On Windows PowerShell:

```powershell
$env:GEMINI_API_KEY="your_gemini_api_key"
python run.py
```

Restart the server after setting the key. Verify configuration with
`http://127.0.0.1:8000/health`; `voice_available` must be `true`.

Do not add API keys to source files or commit them to version control.

## Run

```bash
source .venv/bin/activate
python run.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000), allow microphone access,
then select the microphone button to start or stop listening. The server binds
to `127.0.0.1:8000` by default. Stop it with **Ctrl+C**.

Microphone access generally requires a secure browser context: `localhost` is
allowed, but accessing the app from another device or hostname may require
HTTPS.

## Configuration

Settings are read from environment variables when the application starts.

| Variable | Default | Description |
| --- | --- | --- |
| `GEMINI_API_KEY` | unset | Gemini API key; required for voice processing |
| `GEMINI_STT_MODEL` | `gemini-3.5-flash-lite` | Gemini speech-to-text model |
| `GEMINI_DIALOG_MODEL` | `gemini-3.5-flash-lite` | Primary Gemini dialog model |
| `GEMINI_FALLBACK_MODEL` | `gemini-3.5-flash-lite` | Gemini dialog fallback model |
| `Vaanidesk_HOST` | `127.0.0.1` | Server bind address |
| `Vaanidesk_PORT` | `8000` | Server port |
| `VaaniDesk_DATABASE` | `vaniidesk.db` | SQLite database path |
| `VaaniDesk_LOG_DIR` | `logs` | Application log directory |
| `VaaniDesk_SEED` | `true` | Seed venues, guests, and events on startup |
| `VaaniDesk_DEMO_MODE` | `true` | Demo-mode setting exposed by the health endpoint |
| `VaaniDesk_FORCE_OFFLINE` | `false` | Disable Gemini voice processing |
| `VaaniDesk_VAD_ENDPOINT_SECONDS` | `0.8` | Silence duration that ends an utterance |
| `VaaniDesk_VAD_MAX_SECONDS` | `15` | Maximum utterance duration |

Boolean settings accept `1`, `true`, `yes`, or `on` for true; other supplied
values are treated as false. The application uses an RMS-based voice activity
detector if optional Silero VAD dependencies are not installed.

## HTTP endpoints

| Endpoint | Purpose |
| --- | --- |
| `GET /` | VaaniDesk web interface |
| `GET /health` | Application and voice-service status |
| `GET /api/events` | Seeded event list with registration counts and available slots |
| `GET /api/metrics` | Read-only registration and conversation metrics |
| `WS /ws/desk` | Live audio, transcript, status, event cards, and voice responses |

## Tests

Activate the virtual environment and run:

```bash
pytest -q
```

The suite covers API health and event responses, registration rules, conflict
detection, atomic swaps, and voice-activity endpointing.

## Project layout

```text
run.py                 Application entry point
src/
  agent.py             Dialog and Gemini tool-calling
  audio.py             Audio conversion, VAD, STT, and TTS
  config.py            Environment-based settings
  db.py                SQLite schema, queries, and metrics
  main.py              FastAPI app and HTTP endpoints
  seed.py              Static venues, guests, and events
  tools.py             Registration and event operations
  ws.py                Desk WebSocket handling
  static/              Browser UI assets
tests/                 Pytest suite
requirements.txt       Python dependencies
VaaniDesk_PRD.md       Product requirements and acceptance criteria
```
