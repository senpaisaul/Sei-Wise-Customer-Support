"""
Wise Voice Support Agent
========================
FastAPI server with two endpoints:

  POST /voice          — Twilio webhook for incoming calls.
                         Returns TwiML that opens a bidirectional
                         Media Stream WebSocket back to this server.

  WS   /media-stream   — Real-time audio bridge.
                         • Receives G.711 μ-law audio from the caller via Twilio.
                         • Transcribes with ElevenLabs STT.
                         • Generates a response with Claude (via agent.py).
                         • Synthesises speech with ElevenLabs TTS (ulaw_8000).
                         • Streams the synthesised audio back to Twilio.

Audio pipeline
--------------
  Caller mic
    → Twilio (mulaw 8 kHz, base64, WebSocket "media" events)
    → audio_utils.VoiceActivityDetector (silence-based end-of-speech)
    → ElevenLabs STT  (WAV upload → transcript)
    → Claude           (classify + answer / deflect)
    → ElevenLabs TTS  (text → mulaw_8000 stream)
    → Twilio          (base64-encoded mulaw, WebSocket "media" events)
    → Caller speaker

Conversation states per call
-----------------------------
  GREETING   → play welcome, move to LISTENING
  LISTENING  → buffer audio, VAD fires → PROCESSING
  PROCESSING → STT + Claude + TTS, then back to LISTENING (or ENDING)
  ENDING     → final message played, WebSocket closed → call hangs up
"""

import asyncio
import base64
import io
import json
import logging
import os
import re
from enum import Enum, auto
from typing import Optional

from dotenv import load_dotenv

# Must be called before any local imports so os.environ is populated
# before agent.py executes its module-level ChatOpenAI() instantiation.
load_dotenv()

from elevenlabs import ElevenLabs
from elevenlabs.client import ElevenLabs as ElevenLabsClient
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from openai import OpenAI as OpenAIClient
from twilio.twiml.voice_response import Connect, VoiceResponse

from agent import ConversationAgent
from audio_utils import VoiceActivityDetector, mulaw_to_pcm16, pcm16_to_wav

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger("wise_voice_agent")

# ---------------------------------------------------------------------------
# ElevenLabs client & config
# ---------------------------------------------------------------------------

eleven: ElevenLabsClient = ElevenLabs(api_key=os.environ["ELEVENLABS_API_KEY"])

# Voice — change to any ElevenLabs voice ID.
# Default: "Aria" — warm, conversational, low latency with turbo model.
VOICE_ID: str = os.getenv("ELEVENLABS_VOICE_ID", "9BWtsMINqrJLrRacOk9x")

# eleven_turbo_v2_5 offers the best latency for real-time conversations.
TTS_MODEL: str = os.getenv("ELEVENLABS_TTS_MODEL", "eleven_turbo_v2_5")

# OpenAI Whisper client — used for STT instead of ElevenLabs
# (elevenlabs==1.9.0 does not include the speech_to_text module)
_openai_stt = OpenAIClient(api_key=os.environ["OPENAI_API_KEY"])

# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------

app = FastAPI(title="Wise Voice Support Agent")


# ---------------------------------------------------------------------------
# Call state machine
# ---------------------------------------------------------------------------

class CallState(Enum):
    GREETING = auto()
    LISTENING = auto()
    PROCESSING = auto()
    ENDING = auto()


# Phrases that signal the caller wants to end the call
_FAREWELL_TOKENS = {
    "no", "nope", "nothing", "that's all", "that's it", "that'll be all",
    "no thanks", "no thank you", "i'm good", "im good", "all good",
    "goodbye", "bye", "thanks", "thank you", "that's everything",
}


def _is_farewell(text: str) -> bool:
    lower = text.lower()
    return any(re.search(r'\b' + re.escape(token) + r'\b', lower) for token in _FAREWELL_TOKENS)


# ---------------------------------------------------------------------------
# ElevenLabs helpers (sync, called inside asyncio.to_thread)
# ---------------------------------------------------------------------------

def _tts_to_mulaw(text: str) -> bytes:
    """
    Call ElevenLabs TTS synchronously and return raw μ-law 8 kHz bytes.

    ElevenLabs "ulaw_8000" output is raw G.711 μ-law — the exact format
    Twilio expects in Media Stream "media" events.
    """
    logger.info("TTS ← %r", text[:80])
    audio_generator = eleven.text_to_speech.convert(
        voice_id=VOICE_ID,
        text=text,
        model_id=TTS_MODEL,
        output_format="ulaw_8000",
        voice_settings={
            "stability": 0.45,
            "similarity_boost": 0.80,
            "style": 0.20,
            "use_speaker_boost": True,
        },
    )
    return b"".join(audio_generator)


def _stt_from_wav(wav_bytes: bytes) -> str:
    """
    Transcribe a WAV file using OpenAI Whisper and return the transcript.
    Returns an empty string on failure.
    """
    try:
        audio_file = io.BytesIO(wav_bytes)
        audio_file.name = "utterance.wav"  # Whisper requires a filename hint
        result = _openai_stt.audio.transcriptions.create(
            model="whisper-1",
            file=audio_file,
            language="en",
        )
        transcript = (result.text or "").strip()
        logger.info("STT → %r", transcript)
        return transcript
    except Exception as exc:
        logger.error("STT error: %s", exc)
        return ""


# ---------------------------------------------------------------------------
# Twilio /voice webhook
# ---------------------------------------------------------------------------

@app.post("/voice")
async def incoming_call(request: Request) -> Response:
    """
    Entry point for every inbound call.

    Returns TwiML that instructs Twilio to open a bidirectional Media Stream
    WebSocket to wss://<host>/media-stream.
    """
    # Prefer the X-Forwarded-Host header (set by ngrok / reverse proxies).
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "localhost")
    ws_url = f"wss://{host}/media-stream"
    logger.info("Incoming call — Media Stream URL: %s", ws_url)

    vr = VoiceResponse()
    connect = Connect()
    connect.stream(url=ws_url)
    vr.append(connect)

    return Response(content=str(vr), media_type="application/xml")


# ---------------------------------------------------------------------------
# WebSocket /media-stream — real-time audio handler
# ---------------------------------------------------------------------------

@app.websocket("/media-stream")
async def media_stream(websocket: WebSocket) -> None:
    """
    Bidirectional Twilio Media Stream handler.

    Twilio protocol messages received (JSON):
      {"event": "connected", ...}
      {"event": "start",     "start":  {"streamSid": "MZ…", "callSid": "CA…"}}
      {"event": "media",     "media":  {"payload": "<base64 mulaw>"}}
      {"event": "stop",      ...}

    Twilio protocol messages sent (JSON):
      {"event": "media",  "streamSid": "MZ…", "media": {"payload": "<base64 mulaw>"}}
      {"event": "clear",  "streamSid": "MZ…"}     ← flush Twilio's playback buffer
      {"event": "mark",   "streamSid": "MZ…", "mark": {"name": "<label>"}}
    """
    await websocket.accept()
    logger.info("WebSocket accepted")

    # Per-call state
    stream_sid: Optional[str] = None
    agent = ConversationAgent()
    vad = VoiceActivityDetector()
    state = CallState.GREETING
    is_agent_speaking = False   # guard: ignore caller audio while TTS is playing

    # -----------------------------------------------------------------------
    # Inner async helpers  (close over websocket / stream_sid)
    # -----------------------------------------------------------------------

    async def _send_mulaw(audio_bytes: bytes) -> None:
        """
        Send μ-law audio to Twilio in 1-second chunks, sleeping between each.

        Sending the full audio in one shot followed by a long sleep causes
        Twilio to close the WebSocket (it sees 20+ seconds of server silence
        as an abandoned stream). Chunking at 1-second intervals keeps the
        connection alive while still pacing delivery to match real-time playback.
        1-second chunks are large enough to play smoothly (no word-by-word stutter).
        """
        nonlocal is_agent_speaking
        is_agent_speaking = True

        CHUNK = 8_000  # 1 second of mulaw at 8 kHz (8000 bytes/sec)
        for i in range(0, len(audio_bytes), CHUNK):
            slice_ = audio_bytes[i : i + CHUNK]
            await websocket.send_text(
                json.dumps({
                    "event": "media",
                    "streamSid": stream_sid,
                    "media": {"payload": base64.b64encode(slice_).decode()},
                })
            )
            # Sleep exactly as long as this slice plays — keeps us in sync
            # with Twilio's playback and yields the event loop each second.
            await asyncio.sleep(len(slice_) / 8_000)

        # Extra 400 ms after the last chunk so the tail of the audio finishes
        # playing before the mic opens.
        await asyncio.sleep(0.4)
        vad.reset()
        is_agent_speaking = False

    async def speak(text: str) -> None:
        """Generate TTS with ElevenLabs and stream to caller."""
        mulaw_audio = await asyncio.to_thread(_tts_to_mulaw, text)
        await _send_mulaw(mulaw_audio)

    async def process_utterance(pcm16_bytes: bytes) -> CallState:
        """
        Full pipeline for one caller utterance:
          PCM16 bytes → WAV → ElevenLabs STT → Claude → ElevenLabs TTS → send.

        Returns the next CallState.
        """
        # 1. Speech-to-Text
        wav_bytes = pcm16_to_wav(pcm16_bytes)
        transcript = await asyncio.to_thread(_stt_from_wav, wav_bytes)

        if not transcript:
            await speak(
                "I'm sorry, I didn't quite catch that. "
                "Could you please repeat your question?"
            )
            return CallState.LISTENING

        # 2. Detect farewell mid-conversation
        if _is_farewell(transcript):
            await speak(
                "You're very welcome! Thank you for calling Wise support. "
                "Have a wonderful day. Goodbye!"
            )
            return CallState.ENDING

        # 3. Claude agent — classify + respond
        response_text, should_deflect = await asyncio.to_thread(
            agent.respond, transcript
        )

        # 4. Speak the response
        await speak(response_text)

        if should_deflect:
            return CallState.ENDING

        # 5. Ask if there's anything else
        await speak("Is there anything else I can help you with today?")
        return CallState.LISTENING

    # -----------------------------------------------------------------------
    # Main receive loop
    # -----------------------------------------------------------------------

    try:
        async for raw_message in websocket.iter_text():
            msg = json.loads(raw_message)
            event = msg.get("event")

            # ── connected ──────────────────────────────────────────────────
            if event == "connected":
                logger.info("Twilio Media Stream connected")

            # ── start ──────────────────────────────────────────────────────
            elif event == "start":
                stream_sid = msg["start"]["streamSid"]
                call_sid = msg["start"].get("callSid", "unknown")
                logger.info("Stream started — SID: %s  Call: %s", stream_sid, call_sid)

                # Generate and play the opening greeting
                state = CallState.GREETING
                greeting = await asyncio.to_thread(agent.get_greeting)
                await speak(greeting)
                state = CallState.LISTENING

            # ── media (caller audio) ───────────────────────────────────────
            elif event == "media":
                if state not in (CallState.LISTENING, CallState.PROCESSING):
                    continue  # discard audio during GREETING / ENDING

                if is_agent_speaking:
                    # Drop caller audio while agent is speaking (simplex).
                    # For barge-in support this is where you'd add interruption
                    # detection logic.
                    continue

                # Decode μ-law → PCM16 and feed VAD
                mulaw_payload = base64.b64decode(msg["media"]["payload"])
                pcm16_chunk = mulaw_to_pcm16(mulaw_payload)

                end_of_speech = vad.process(pcm16_chunk)

                if end_of_speech:
                    pcm16_audio = vad.flush()
                    state = CallState.PROCESSING
                    state = await process_utterance(pcm16_audio)

                    if state == CallState.ENDING:
                        logger.info("Call ending — closing WebSocket")
                        await websocket.close()
                        return

            # ── stop ───────────────────────────────────────────────────────
            elif event == "stop":
                logger.info("Twilio sent stop event — call ended by network")
                break

    except WebSocketDisconnect:
        logger.info("WebSocket disconnected")
    except Exception as exc:
        logger.exception("Unhandled error in media-stream: %s", exc)
    finally:
        logger.info("Session cleaned up for stream %s", stream_sid)


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------

@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Dev entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", 8000)),
        reload=True,
    )
