import os
import tempfile
from pathlib import Path

# Configure an isolated data dir + DB before any app module reads settings.
_TMP = Path(tempfile.mkdtemp(prefix="vq-test-"))
os.environ["DATA_DIR"] = str(_TMP)
# TEST_DATABASE_URL runs the suite on Postgres instead (job-claim locking and migrations differ there):
#   docker run -d --rm --name vq-pg-test -p 55432:5432 -e POSTGRES_USER=vq -e POSTGRES_PASSWORD=vq postgres:16-alpine
#   TEST_DATABASE_URL=postgresql+psycopg://vq:vq@localhost:55432/vq .venv/Scripts/python -m pytest -q
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["WA_APP_SECRET"] = ""
# Pin values a real backend/.env would otherwise leak in: a production verify token, and an https base
# URL (which makes dashboard cookies Secure, so the http TestClient drops them).
os.environ["WA_VERIFY_TOKEN"] = "change-me"
os.environ["PUBLIC_BASE_URL"] = "http://localhost:8000"
os.environ["PRIVACY_CONTACT_EMAIL"] = ""
os.environ["ADMIN_TOKEN"] = "test-admin"
os.environ["RUN_WORKER_IN_APP"] = "false"  # tests drain the queue explicitly
os.environ["STORAGE_BACKEND"] = "local"
os.environ["SENTRY_DSN"] = ""
os.environ["ENVIRONMENT"] = "test"  # not "dev": dev without a WhatsApp token logs login codes instead of sending

from decimal import Decimal  # noqa: E402

import pytest  # noqa: E402

from sqlalchemy import delete  # noqa: E402

from app.db import Base, SessionLocal, engine, init_db  # noqa: E402
from app.models import Contractor, RateItem  # noqa: E402
from app.ratecard import parse_rate_card_csv  # noqa: E402

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "rate_card_demo.csv"
PHONE = "919811122233"


@pytest.fixture(scope="session", autouse=True)
def migrated_db():
    init_db()  # runs the Alembic migrations, exactly as production does
    yield


@pytest.fixture(autouse=True)
def fresh_db(migrated_db):
    with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(delete(table))
    yield


@pytest.fixture
def contractor():
    with SessionLocal() as db:
        c = Contractor(wa_phone=PHONE, business_name="Test Interiors", state_code="27", gst_scheme="regular",
                       gstin="27ABCDE1234F1Z5", upi_vpa="test@upi")
        db.add(c)
        db.flush()
        c.rate_items.extend(parse_rate_card_csv(SAMPLE.read_text(encoding="utf-8"), c.id))
        db.commit()
        return c


@pytest.fixture
def rate_card(contractor) -> list[RateItem]:
    with SessionLocal() as db:
        return list(db.get(Contractor, contractor.id).rate_items)


def item(**kw):
    from app.pipeline.schemas import ExtractedItem

    base = dict(raw_text="", description="", material=None, count=None, quantity=None, quantity_unit=None,
                dims=None, rate_override=None, notes=None)
    base.update(kw)
    return ExtractedItem(**base)


def dims(l, w=None, unit="ft", h=None):
    from app.pipeline.schemas import Dimensions

    return Dimensions(length=l, width=w, height=h, unit=unit)


D = Decimal
