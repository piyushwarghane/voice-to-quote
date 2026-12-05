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
    # Meta Business Settings → Domains → mannchaha.com → "Add a meta-tag". Public by design (it is in the page);
    # empty = no tag. Only the home page carries it.
    meta_domain_verification: str = "qdb06cq6ru8u9925p0rsm5h7kumz4y"
    # The WhatsApp number contractors message (digits, e.g. 919876543210) for the site's "Register" button
    # (wa.me link + QR on /register). Empty = the page says registration opens soon.
    wa_display_number: str = ""
    privacy_contact_email: str = ""  # shown on /privacy for data requests; empty = "message us on WhatsApp"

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

    # Phase 4 follow-ups (days after sending; times are moved into 10:00-19:00 IST). JSON lists in .env.
    quote_valid_days: int = 15  # printed on the PDF; an unanswered quote expires this long after sending
    quote_nudge_days: list[int] = [2, 5]  # quote_reminder to a customer who hasn't accepted or replied
    payment_reminder_days: list[int] = [3, 7]  # payment_reminder on an unpaid invoice

    # Blob storage (app.storage): local | s3 (AWS S3 or Cloudflare R2)
    storage_backend: str = "local"
    s3_bucket: str = ""
    s3_endpoint_url: str = ""  # R2: https://<account_id>.r2.cloudflarestorage.com ; empty for AWS
    s3_region: str = ""  # R2: auto ; AWS: ap-south-1
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_prefix: str = ""

    # Job queue (app.jobs)
    run_worker_in_app: bool = True  # false when a separate `python -m app.worker` process runs jobs
    worker_concurrency: int = 4

    # Observability
    sentry_dsn: str = ""
    environment: str = "dev"

    # Admin API
    admin_token: str = "change-me-admin"

    # Dashboard login (Phase 5): a code sent on WhatsApp, then a session cookie
    auth_secret: str = "change-me-auth-secret"  # HMAC key for stored code/session hashes; set a long random value
    login_code_minutes: int = 10
    login_codes_per_hour: int = 5  # per phone number
    login_code_attempts: int = 5  # wrong guesses before a code is burnt
    session_days: int = 30
    # Secure cookie flag. Default: on when PUBLIC_BASE_URL is https. The dashboard proxies /api/* to this
    # app (dashboard/next.config.ts), so the cookie is first-party on the dashboard's own domain.
    cookie_secure: bool | None = None


settings = Settings()
