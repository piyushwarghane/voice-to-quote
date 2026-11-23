"""Speech-to-text via Sarvam. Long voice notes are split into short WAV chunks with ffmpeg first,
because Sarvam's synchronous endpoint only accepts short clips."""

import asyncio
import logging
import shutil
import tempfile
from pathlib import Path

import httpx

from app.config import settings

log = logging.getLogger(__name__)

SARVAM_STT_URL = "https://api.sarvam.ai/speech-to-text"


class STTError(RuntimeError):
    pass


async def _split_to_wav_chunks(src: Path, out_dir: Path, seconds: int) -> list[Path]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        log.warning("ffmpeg not found; sending audio unsplit (long notes may be rejected)")
        return [src]
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(src),
        "-ac", "1", "-ar", "16000", "-f", "segment", "-segment_time", str(seconds),
        str(out_dir / "chunk%03d.wav"),
    )
    if await proc.wait() != 0:
        raise STTError("ffmpeg failed to convert audio")
    return sorted(out_dir.glob("chunk*.wav"))


async def _transcribe_chunk(client: httpx.AsyncClient, path: Path) -> str:
    mime = "audio/wav" if path.suffix == ".wav" else "audio/ogg"
    with path.open("rb") as f:
        resp = await client.post(
            SARVAM_STT_URL,
            headers={"api-subscription-key": settings.sarvam_api_key},
            data={"model": settings.sarvam_stt_model, "mode": settings.sarvam_stt_mode, "language_code": "unknown"},
            files={"file": (path.name, f, mime)},
        )
    if resp.status_code >= 400:
        raise STTError(f"Sarvam STT {resp.status_code}: {resp.text[:300]}")
    return resp.json().get("transcript", "").strip()


async def transcribe(audio_path: Path) -> str:
    if not settings.sarvam_api_key:
        raise STTError("SARVAM_API_KEY is not set")
    with tempfile.TemporaryDirectory() as tmp:
        chunks = await _split_to_wav_chunks(audio_path, Path(tmp), settings.stt_chunk_seconds)
        async with httpx.AsyncClient(timeout=60) as client:
            parts = [await _transcribe_chunk(client, c) for c in chunks]
    return " ".join(p for p in parts if p)
