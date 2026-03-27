"""
Audio utility functions for the voice agent.

Handles conversion between Twilio's mulaw 8 kHz audio format and PCM16,
plus a simple energy-based Voice Activity Detector (VAD) used to detect
when a caller has finished speaking.

Twilio Media Streams deliver:
  - Encoding : audio/x-mulaw  (G.711 μ-law)
  - Sample rate: 8 000 Hz
  - Bit depth : 8-bit (1 byte per sample)
  - Channels  : 1 (mono)
  - Chunk size: 160 bytes ≈ 20 ms per chunk

ElevenLabs TTS output format used here:
  - "ulaw_8000" → raw G.711 μ-law at 8 000 Hz (no container)
    ↳ can be sent directly as Twilio media payload after base64-encoding

ElevenLabs STT input:
  - Accepts standard audio containers (WAV, MP3, etc.)
  - We wrap the buffered PCM16 bytes in a WAV container before uploading
"""

import io
import wave

try:
    import audioop  # built-in up to Python 3.12
except ModuleNotFoundError:
    import audioop_lts as audioop  # pip install audioop-lts  (Python 3.13+)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SAMPLE_RATE: int = 8_000          # Hz — both Twilio and ElevenLabs ulaw_8000
CHUNK_MS: int = 20                # Twilio delivers 20 ms chunks
SAMPLES_PER_CHUNK: int = SAMPLE_RATE * CHUNK_MS // 1000  # 160 samples

# Voice Activity Detection (VAD) thresholds
# RMS is computed on 16-bit PCM (range 0 – 32 767).
SILENCE_THRESHOLD: int = 350      # RMS below this → silence
                                  # Raise if background noise causes false triggers

# How many consecutive silent chunks signal end-of-speech (≈ 1.8 s)
SILENCE_CHUNKS_NEEDED: int = 90

# Minimum voiced chunks before we consider it real speech (≈ 200 ms)
MIN_SPEECH_CHUNKS: int = 10

# Maximum speech duration before we force-flush (≈ 30 s safety valve)
MAX_SPEECH_CHUNKS: int = 1_500


# ---------------------------------------------------------------------------
# Format conversion helpers
# ---------------------------------------------------------------------------

def mulaw_to_pcm16(mulaw_bytes: bytes) -> bytes:
    """Decode G.711 μ-law bytes to 16-bit linear PCM bytes."""
    return audioop.ulaw2lin(mulaw_bytes, 2)  # sample_width=2 → 16-bit


def pcm16_to_mulaw(pcm16_bytes: bytes) -> bytes:
    """Encode 16-bit linear PCM bytes to G.711 μ-law bytes."""
    return audioop.lin2ulaw(pcm16_bytes, 2)


def pcm16_to_wav(pcm16_bytes: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    """
    Wrap raw 16-bit PCM bytes in a WAV container.

    Returns the complete WAV file as bytes (suitable for ElevenLabs STT upload).
    """
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)        # mono
        wf.setsampwidth(2)        # 16-bit → 2 bytes per sample
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16_bytes)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Energy-based VAD helper
# ---------------------------------------------------------------------------

def rms(pcm16_bytes: bytes) -> float:
    """
    Return the RMS (root-mean-square) energy of a 16-bit PCM chunk.

    Higher values indicate louder / more active audio.
    Returns 0.0 for empty input.
    """
    if not pcm16_bytes:
        return 0.0
    return audioop.rms(pcm16_bytes, 2)


class VoiceActivityDetector:
    """
    Stateful, chunk-by-chunk VAD.

    Usage::

        vad = VoiceActivityDetector()
        for mulaw_chunk in twilio_stream:
            pcm = mulaw_to_pcm16(mulaw_chunk)
            if vad.process(pcm):
                wav = pcm16_to_wav(vad.flush())
                # send wav to STT …

    The detector accumulates voiced audio and returns True exactly once
    when it decides the caller has finished speaking.  Call ``flush()``
    immediately afterwards to retrieve the buffered PCM bytes and reset
    the detector for the next utterance.
    """

    def __init__(self) -> None:
        self._buffer: list[bytes] = []
        self._speech_chunks: int = 0
        self._silence_chunks: int = 0
        self._in_speech: bool = False

    # ------------------------------------------------------------------

    def process(self, pcm16_chunk: bytes) -> bool:
        """
        Feed one PCM16 chunk.

        Returns True when end-of-speech is detected (caller paused long
        enough after speaking).  The caller must then call ``flush()``.
        """
        energy = rms(pcm16_chunk)
        is_voiced = energy > SILENCE_THRESHOLD

        if is_voiced:
            self._buffer.append(pcm16_chunk)
            self._speech_chunks += 1
            self._silence_chunks = 0
            self._in_speech = True
        else:
            if self._in_speech:
                # Pad with a little silence so STT doesn't clip the tail
                self._buffer.append(pcm16_chunk)
                self._silence_chunks += 1

                # Forced flush on very long utterances
                if self._speech_chunks >= MAX_SPEECH_CHUNKS:
                    return True

                # Normal end-of-speech detection
                if (
                    self._silence_chunks >= SILENCE_CHUNKS_NEEDED
                    and self._speech_chunks >= MIN_SPEECH_CHUNKS
                ):
                    return True

        return False

    def flush(self) -> bytes:
        """Return buffered PCM16 bytes and reset state."""
        audio = b"".join(self._buffer)
        self._buffer.clear()
        self._speech_chunks = 0
        self._silence_chunks = 0
        self._in_speech = False
        return audio

    def reset(self) -> None:
        """Discard buffered audio and reset state (e.g. when agent starts speaking)."""
        self._buffer.clear()
        self._speech_chunks = 0
        self._silence_chunks = 0
        self._in_speech = False
