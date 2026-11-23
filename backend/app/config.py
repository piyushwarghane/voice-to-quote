from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Storage
    database_url: str = "sqlite:///./data/voicequote.db"
    data_dir: Path = Path("./data")

    # WhatsApp Cloud API (Meta)
    wa_access_token: str = ""
    wa_phone_number_id: str = ""
    wa_verify_token: str = "change-me"
    wa_app_secret: str = ""  # used to verify X-Hub-Signature-256; leave empty only in local dev
    wa_api_version: str = "v23.0"
    wa_waba_id: str = ""  # WhatsApp Business Account id; only scripts/create_templates.py needs it
    wa_app_id: str = ""  # Meta app id; for the resumable upload of the template's sample PDF
    wa_template_lang: str = "en"  # language code the customer templates were approved under

    # Public https base for customer links (pay page, PDF). Must match the URL in the approved template.
    public_base_url: str = "http://localhost:8000"

    # Speech-to-text (Sarvam)
    sarvam_api_key: str = ""
    sarvam_stt_model: str = "saaras:v4"
    sarvam_stt_mode: str = "transcribe"  # transcribe | translate | verbatim | translit | codemix
    stt_chunk_seconds: int = 25  # Sarvam's sync API accepts short clips; longer notes are split with ffmpeg

    # Claude
    anthropic_model: str = "claude-opus-5-5"  # extraction from voice / photos / paper bills
    anthropic_reply_model: str = "claude-haiku-5-5"  # interpreting confirm / correction replies

    # Business rules
    match_threshold: float = 80.0  # rapidfuzz score (0-100) needed to accept a rate-card match
    pending_media_minutes: int = 15  # photos sent this long before a voice note are attached to it

    # Admin API
    admin_token: str = "change-me-admin"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def pdf_dir(self) -> Path:
        return self.data_dir / "pdfs"


settings = Settings()
