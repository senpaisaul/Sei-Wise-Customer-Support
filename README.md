# Wise Voice Support Agent

A Python voice agent that handles inbound phone calls and answers Wise customer FAQs from the **"Where is my money?"** section. Off-topic questions are politely deflected to a human agent.

## Architecture

```
Caller
  │  (PSTN / phone)
  ▼
Twilio  ──── routing only ────►  FastAPI  (POST /voice)
  │                                │
  │  WebSocket (wss://)            │  TwiML → <Connect><Stream>
  │  G.711 μ-law 8 kHz             │
  ▼                                ▼
WebSocket handler  (/media-stream)
  │
  ├── VoiceActivityDetector  (silence-based end-of-speech)
  │
  ├── ElevenLabs STT  (scribe_v1)    ← transcribes caller audio
  │
  ├── OpenAI GPT-4o                  ← classifies + answers FAQ
  │     • classifier call  (is this an FAQ question?)
  │     • conversational call  (generate voice-friendly answer)
  │
  └── ElevenLabs TTS  (eleven_turbo_v2_5, ulaw_8000)
        │  raw μ-law bytes streamed back over WebSocket
        ▼
      Twilio plays audio to caller
```

| Layer | Technology | Role |
|---|---|---|
| Telephony / routing | Twilio Programmable Voice | Phone number, PSTN bridge |
| Real-time audio | Twilio Media Streams (WebSocket) | Bidirectional raw audio |
| STT | ElevenLabs Scribe v1 | Transcribe caller speech |
| NLU + response | OpenAI GPT-4o (`gpt-4o`) | Classify intent, generate answer |
| TTS | ElevenLabs Turbo v2.5 (`ulaw_8000`) | Human-quality voice synthesis |
| Web server | FastAPI + Uvicorn | Webhook + WebSocket server |

## Supported FAQs ("Where is my money?")

1. How do I check my transfer's status?
2. When will my money arrive?
3. Why does it say my transfer's complete when the money hasn't arrived yet?
4. Why is my transfer taking longer than the estimate?
5. What is a proof of payment?
6. What's a banking partner reference number?

Any other topic → polite deflection message → call ends.

## Call Flow

```
Incoming call
    │
    ▼
POST /voice  →  TwiML <Connect><Stream wss://…/media-stream>
    │
    ▼
WebSocket /media-stream
    │
    ├── [start event] → generate ElevenLabs TTS greeting → stream to caller
    │
    └── [media events] ──► VoiceActivityDetector
                              │
                              └── end-of-speech detected
                                    │
                                    ├── ElevenLabs STT  → transcript
                                    ├── GPT-4o classify → FAQ or deflect?
                                    │
                                    ├── FAQ  ──► GPT-4o answer
                                    │             └── ElevenLabs TTS → caller
                                    │                   └── "Anything else?"
                                    │                         └── loop
                                    │
                                    └── deflect / farewell
                                          └── ElevenLabs TTS → hangup
```

## Project Structure

```
voice_agent/
├── main.py          # FastAPI app — /voice webhook + /media-stream WebSocket
├── agent.py         # GPT-4o agent — classifier + multi-turn conversation
├── audio_utils.py   # μ-law ↔ PCM16 conversion, WAV wrapping, VAD
├── faq_data.py      # Wise FAQ content + system prompts
├── requirements.txt
├── .env.example
└── README.md
```

## Setup

### 1. Prerequisites

- Python 3.11+ (3.13 also works — `audioop-lts` covers the removed `audioop`)
- [Twilio account](https://console.twilio.com/) — free trial is fine
- Twilio phone number with **Voice** capability
- [OpenAI API key](https://platform.openai.com/api-keys)
- [ElevenLabs API key](https://elevenlabs.io/app/settings/api-keys)
- [`ngrok`](https://ngrok.com/) (or Cloudflare Tunnel / similar) to expose localhost

### 2. Install dependencies

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Configure environment

```bash
cp .env.example .env
# Edit .env — fill in OPENAI_API_KEY, ELEVENLABS_API_KEY, and Twilio creds
```

### 4. Start the server

```bash
python main.py
# or
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

### 5. Expose with ngrok

```bash
ngrok http 8000
```

Copy the **HTTPS** forwarding URL (e.g. `https://abc123.ngrok.io`).

### 6. Configure the Twilio webhook

1. Open [Twilio Console → Phone Numbers → Manage](https://console.twilio.com/us1/develop/phone-numbers/manage/incoming)
2. Click your phone number
3. Under **Voice & Fax → A Call Comes In**:
   - Webhook URL: `https://abc123.ngrok.io/voice`
   - HTTP method: `POST`
4. Save

### 7. Call your number and test it!

Try these questions:
- "Where is my money?" / "I sent a transfer, where is it?"
- "How do I track my transfer?"
- "Why hasn't my money arrived yet?"
- "What is a proof of payment?"
- Something off-topic like "What is your refund policy?" → deflects to human

## API Endpoints

| Method | Path | Description |
|---|---|---|
| `POST` | `/voice` | Twilio calls this when a call comes in; returns TwiML |
| `WS` | `/media-stream` | Bidirectional audio WebSocket (Twilio Media Streams) |
| `GET` | `/health` | Health check |

## Tuning

### VAD sensitivity (`audio_utils.py`)

| Constant | Default | Effect |
|---|---|---|
| `SILENCE_THRESHOLD` | `350` | Lower = more sensitive; raise if environment is noisy |
| `SILENCE_CHUNKS_NEEDED` | `60` (1.2 s) | Pause length before end-of-speech is triggered |
| `MIN_SPEECH_CHUNKS` | `10` (200 ms) | Minimum speech before VAD fires |

### Voice (`main.py` / `.env`)

Change `ELEVENLABS_VOICE_ID` to any voice from the [ElevenLabs Voice Library](https://elevenlabs.io/voice-library). Good defaults for support agents:

| Voice | ID | Character |
|---|---|---|
| Aria (default) | `9BWtsMINqrJLrRacOk9x` | Warm, natural, low latency |
| Rachel | `21m00Tcm4TlvDq8ikWAM` | Calm, professional |
| Laura | `FGY2WhTYpPnrIDTdsKH5` | Upbeat, clear |
| Charlie | `IKne3meq5aSn9XLyUdCD` | Friendly male |

### Adding FAQs

Edit the `FAQS` list in `faq_data.py` and add the new topic to both the `SYSTEM_PROMPT` and the classifier prompt in `agent.py`.

## How ElevenLabs Replaces Twilio TTS/STT

| Capability | Before (Twilio built-in) | Now (ElevenLabs) |
|---|---|---|
| **TTS** | `<Say voice="alice">` in TwiML | ElevenLabs Turbo v2.5, `ulaw_8000` output streamed over WebSocket |
| **STT** | `<Gather input="speech">` in TwiML | ElevenLabs Scribe v1, WAV upload, ~500 ms latency |
| **Audio channel** | Twilio HTTP redirects | Twilio Media Streams (persistent WebSocket, raw audio) |
| **Voice quality** | Robotic / synthetic | Human-indistinguishable neural voices |
