import os
import tempfile
from pathlib import Path

# Configure an isolated data dir + DB before any app module reads settings.
_TMP = Path(tempfile.mkdtemp(prefix="vq-test-"))
os.environ["DATA_DIR"] = str(_TMP)
os.environ["DATABASE_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["WA_APP_SECRET"] = ""
os.environ["ADMIN_TOKEN"] = "test-admin"

from decimal import Decimal  # noqa: E402

import pytest  # noqa: E402

from app.db import Base, SessionLocal, engine, init_db  # noqa: E402
from app.models import Contractor, RateItem  # noqa: E402
from app.ratecard import parse_rate_card_csv  # noqa: E402

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "rate_card_demo.csv"
PHONE = "919811122233"


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    init_db()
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
