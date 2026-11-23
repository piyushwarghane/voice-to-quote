---
name: sarvam-stt
description: Sarvam AI speech-to-text API facts for transcribing contractor voice notes (Hinglish, Marathi, other Indian languages) — endpoint, models (saaras:v4), modes, language codes, keyterms, formats, the ~30 s sync limit and the batch API. Load before changing backend/app/pipeline/stt.py or anything about voice-note transcription.
---

# Sarvam speech-to-text: project reference

Our code is `backend/app/pipeline/stt.py`. It is configured by `SARVAM_API_KEY`, `SARVAM_STT_MODEL` (default `saaras:v4`) and `SARVAM_STT_MODE` (default `transcribe`).

Source docs (checked 2026-11-24): https://docs.sarvam.ai/api-reference-docs/speech-to-text/transcribe

## Sync REST endpoint
- `POST https://api.sarvam.ai/speech-to-text`, `multipart/form-data`, header `api-subscription-key: <key>`
- **Form fields:**
  - `file` (required)
  - `model`: `saaras:v4` is the default and recommended. `saaras:v3` is legacy. `saarika:*` is no longer listed; we migrated off `saarika:v2.5`.
  - `mode` (saaras v3/v4 only): `transcribe` (default), `translate` (to English), `verbatim`, `translit` (romanised), `codemix`
  - `language_code`: `unknown` (auto-detect) or BCP-47, e.g. `hi-IN`, `mr-IN`, `en-IN`, `gu-IN`, `ta-IN`, `te-IN`, `kn-IN`, `ml-IN`, `bn-IN`, `pa-IN`, `od-IN`, …
  - `keyterms` (**saaras:v4 only**): JSON array of ≤ 50 terms, each ≤ 64 chars, to boost recognition
  - `with_timestamps`: chunk-level only
  - `input_audio_codec`: needed only for raw PCM
- **Formats:** WAV, MP3, AAC, AIFF, OGG, OPUS, FLAC, MP4/M4A, AMR, WMA, WebM, PCM (16 kHz only). WhatsApp voice notes (OGG/Opus) are accepted directly.
- **Response:** `{request_id, transcript, language_code, timestamps?, language_probability?}`

## Duration limit
- The sync endpoint is for audio **under about 30 seconds**. We split audio with ffmpeg into `STT_CHUNK_SECONDS=25` mono 16 kHz WAV chunks and join the transcripts.
- Without ffmpeg the file is sent whole, and long notes may fail.
- Longer audio can use the **Batch API** (async, separate pricing, supports diarization). Consider it if chunk boundaries start cutting numbers in half. Splitting on silence (ffmpeg `silencedetect`) is the cheaper fix.

## Recommended improvements (not yet implemented)
1. **Pass `keyterms`.** Send the contractor's rate-card item names and aliases (up to 50) so trade words like "BWP ply", "UPVC" and "carcass" are transcribed correctly. This means `transcribe(path, keyterms)` and changing `Conversation` to pass `[r.name for r in c.rate_items]`.
2. **Mode choice for the LLM step.** Evaluate `transcribe` (native script) against `translit` (romanised Hinglish) against `codemix` on the golden voice-note set. Claude reads all of them, but romanised text makes the "🎙️ Suna: …" echo readable for the contractor.
3. **Store `language_code`** on the quote, so replies and PDFs can use the contractor's language.
4. Keep spoken numbers intact. The extraction prompt handles dedh, sava, saadhe and paune, but STT may already have converted them to digits. Test both.

## Testing
- Unit tests never call Sarvam. `Conversation` takes `transcribe` as an injected callable, so tests pass `no_stt`.
- For real checks, run `python -m scripts.simulate` and use `/audio <file>`.
- Build a golden set of 10–20 real contractor notes with expected item JSON, and measure numeric accuracy.
