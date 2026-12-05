"""Hardening: job queue, storage, migrations, observability (no network)."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.jobs import Worker, backoff, enqueue
from app.models import InboundMessage, Job
from app.storage import LocalStorage, S3Storage, check_key
from tests.conftest import PHONE


def _jobs() -> list[Job]:
    with SessionLocal() as db:
        return db.query(Job).order_by(Job.id).all()


def _add(kind="t", payload=None, key=None, **kw) -> int:
    with SessionLocal() as db:
        job = enqueue(db, kind, payload or {}, key=key, **kw)
        db.commit()
        return job.id


# ---------- job queue ----------
async def test_job_runs_and_is_marked_done():
    seen = []

    async def handler(p):
        seen.append(p["n"])

    _add(payload={"n": 1})
    _add(payload={"n": 2})
    assert await Worker({"t": handler}).drain() == 2
    assert seen == [1, 2]
    assert [j.status for j in _jobs()] == ["done", "done"]


async def test_failing_job_backs_off_then_dies():
    calls = 0

    async def flaky(p):
        nonlocal calls
        calls += 1
        raise RuntimeError("Claude 529 overloaded")

    jid = _add(max_attempts=3)
    w = Worker({"t": flaky})
    for attempt in (1, 2, 3):
        assert await w.run_once()
        with SessionLocal() as db:
            job = db.get(Job, jid)
            assert job.attempts == attempt and "overloaded" in job.last_error
            if attempt < 3:
                assert job.status == "queued" and job.run_at > datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1)
                assert not await w.run_once()  # backing off: not due yet
                job.run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
                db.commit()
            else:
                assert job.status == "dead"
    assert calls == 3


def test_backoff_grows_and_caps():
    assert [backoff(n).total_seconds() for n in (1, 2, 3, 4)] == [5, 10, 20, 40]
    assert backoff(30) == timedelta(minutes=10)


async def test_unknown_kind_goes_straight_to_dead():
    _add(kind="nope")
    await Worker({}).drain()
    assert _jobs()[0].status == "dead"


def test_same_key_never_runs_concurrently():
    a1 = _add(key="919800000001")
    a2 = _add(key="919800000001")
    b1 = _add(key="919800000002")
    w = Worker({})
    first = w.claim()
    assert first.id == a1
    second = w.claim()
    assert second.id == b1  # a2 waits: same sender as the running a1
    assert w.claim() is None
    with SessionLocal() as db:
        db.get(Job, a1).status = "done"
        db.commit()
    assert w.claim().id == a2


async def test_jobs_for_one_sender_run_in_order():
    order = []

    async def handler(p):
        order.append(p["n"])
        await asyncio.sleep(0)

    for n in range(5):
        _add(payload={"n": n}, key=PHONE)
    w = Worker({"t": handler})
    await asyncio.gather(*(w.drain() for _ in range(3)))  # 3 concurrent runners
    assert order == [0, 1, 2, 3, 4]


def test_stale_running_job_is_requeued():
    jid = _add()
    w = Worker({}, lease=timedelta(minutes=10))
    w.claim()
    with SessionLocal() as db:
        db.get(Job, jid).locked_at = datetime.now(timezone.utc) - timedelta(minutes=11)
        db.commit()
    assert w.requeue_stale() == 1
    assert _jobs()[0].status == "queued"


def test_scheduled_job_waits_for_run_at():
    _add(run_at=datetime.now(timezone.utc) + timedelta(days=2))  # e.g. a day-2 quote reminder
    assert Worker({}).claim() is None


def test_webhook_queues_once_and_atomically(contractor):
    from app import main
    from tests.test_flow import FakeLLM, FakeWA, no_stt, window_extraction
    from app.conversation import Conversation

    main.app.state.conversation = Conversation(FakeWA(), FakeLLM(window_extraction()), no_stt)
    payload = {"entry": [{"changes": [{"value": {
        "messages": [{"id": "wamid.A", "from": PHONE, "type": "text", "text": {"body": "hi"}}],
        "statuses": [{"id": "wamid.out", "status": "read", "recipient_id": "919876543210"}],
    }}]}]}
    with TestClient(main.app) as client:
        client.post("/webhook", json=payload)
        client.post("/webhook", json=payload)  # Meta retry
    jobs = _jobs()
    assert [(j.kind, j.key) for j in jobs if j.kind == "wa_inbound"] == [("wa_inbound", PHONE)]
    assert sum(j.kind == "wa_status" for j in jobs) == 2  # statuses are idempotent, no de-dupe needed
    with SessionLocal() as db:
        assert db.query(InboundMessage).count() == 1


# ---------- storage ----------
@pytest.mark.parametrize("key,ok", [
    ("pdfs/1/Quotation-Q-26-27-0001.pdf", True), ("media/12/ab12.ogg", True),
    ("../etc/passwd", False), ("pdfs/../../x", False), ("/abs/path", False), ("a//b", False), ("", False),
    ("pdfs/1/a b.pdf", False),
])
def test_storage_key_validation(key, ok):
    if ok:
        assert check_key(key) == key
    else:
        with pytest.raises(ValueError):
            check_key(key)


async def test_local_storage_roundtrip(tmp_path):
    s = LocalStorage(tmp_path)
    await s.put("pdfs/1/x.pdf", b"%PDF-1", "application/pdf")
    assert await s.get("pdfs/1/x.pdf") == b"%PDF-1"
    with pytest.raises(FileNotFoundError):
        await s.get("pdfs/1/missing.pdf")


async def test_s3_storage_roundtrip():
    from moto import mock_aws

    with mock_aws():
        s = S3Storage("vq-test", endpoint_url=None, region="ap-south-1", access_key_id="x", secret_access_key="y",
                      prefix="prod")
        s.client.create_bucket(Bucket="vq-test", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        await s.put("media/1/a.ogg", b"OggS", "audio/ogg")
        assert await s.get("media/1/a.ogg") == b"OggS"
        obj = s.client.head_object(Bucket="vq-test", Key="prod/media/1/a.ogg")
        assert obj["ContentType"] == "audio/ogg"
        with pytest.raises(FileNotFoundError):
            await s.get("media/1/missing.ogg")


async def test_media_goes_to_storage_with_contractor_key(contractor):
    from app.storage import get_storage
    from app.conversation import Conversation, Inbound
    from app.models import PendingMedia
    from tests.test_flow import FakeLLM, FakeWA, no_stt, window_extraction

    await Conversation(FakeWA(), FakeLLM(window_extraction()), no_stt).handle(
        Inbound("m1", PHONE, "image", media_id="img1", mime="image/jpeg"))
    with SessionLocal() as db:
        pm = db.query(PendingMedia).one()
    assert pm.storage_key.startswith(f"media/{contractor.id}/") and pm.storage_key.endswith(".jpg")
    assert (await get_storage().get(pm.storage_key)).startswith(b"\xff\xd8fakejpeg")


# ---------- migrations ----------
def test_migrations_match_models(tmp_path):
    """Fails when a model changes without a migration: run `alembic revision --autogenerate`."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine

    from app.db import Base, migrate

    url = f"sqlite:///{(tmp_path / 'm.db').as_posix()}"
    migrate(url)
    engine = create_engine(url)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    engine.dispose()
    assert diff == []


# ---------- observability ----------
def test_sentry_scrubber_drops_customer_data():
    from app.observability import _scrub

    event = {
        "request": {"url": "https://x/webhook", "data": '{"from": "919876543210", "text": "..."}', "cookies": "c"},
        "exception": {"values": [{"stacktrace": {"frames": [{"function": "handle", "vars": {"msg": "secret"}}]}}]},
    }
    out = _scrub(event, {})
    assert "data" not in out["request"] and "cookies" not in out["request"]
    assert "vars" not in out["exception"]["values"][0]["stacktrace"]["frames"][0]


# ---------- failure handling ----------
async def test_whatsapp_down_does_not_rerun_the_conversation(contractor):
    """If every send fails, the message must not be retried (that would re-run Claude and create
    duplicate drafts); the job finishes and the error is logged."""
    from app.conversation import Conversation, Inbound
    from app.models import Quote
    from app.worker import build_handlers
    from tests.test_flow import FakeLLM, FakeWA, no_stt, window_extraction

    class DownWA(FakeWA):
        async def send_text(self, to, text):
            raise RuntimeError("503 from graph.facebook.com")

        async def send_buttons(self, *a, **kw):
            raise RuntimeError("503 from graph.facebook.com")

    llm = FakeLLM(window_extraction())
    convo = Conversation(DownWA(), llm, no_stt)
    with SessionLocal() as db:
        enqueue(db, "wa_inbound", {"wa_message_id": "w1", "from_phone": PHONE, "kind": "text", "text": "teen khidki"},
                key=PHONE)
        db.commit()
    await Worker(build_handlers(convo)).drain()
    assert _jobs()[0].status == "done" and _jobs()[0].attempts == 1
    with SessionLocal() as db:
        assert db.query(Quote).count() <= 1


def _graph(responses):
    """MockTransport that replays (status, json, headers) tuples and records calls."""
    import httpx

    calls = []
    it = iter(responses)

    def handler(request):
        calls.append(request)
        item = next(it)
        if isinstance(item, Exception):
            raise item
        status, body, headers = item
        return httpx.Response(status, json=body, headers=headers or {})

    return httpx.MockTransport(handler), calls


async def test_whatsapp_client_retries_transient_errors():
    import httpx

    from app.whatsapp.client import WhatsAppCloud

    transport, calls = _graph([
        (503, {"error": "busy"}, None),
        httpx.ConnectError("reset"),
        (429, {"error": "slow down"}, {"retry-after": "0"}),
        (200, {"messages": [{"id": "wamid.OK"}]}, None),
    ])
    wa = WhatsAppCloud(transport=transport, retries=3, retry_base_seconds=0)
    assert await wa.send_template("919876543210", "quote_sent", "en", []) == "wamid.OK"
    assert len(calls) == 4


async def test_whatsapp_client_does_not_retry_client_errors():
    import httpx

    from app.whatsapp.client import WhatsAppCloud

    transport, calls = _graph([(401, {"error": "bad token"}, None), (200, {}, None)])
    wa = WhatsAppCloud(transport=transport, retries=3, retry_base_seconds=0)
    with pytest.raises(httpx.HTTPStatusError):
        await wa.send_text("919876543210", "hi")
    assert len(calls) == 1


async def test_whatsapp_client_gives_up_after_retries():
    import httpx

    from app.whatsapp.client import WhatsAppCloud

    transport, calls = _graph([(500, {}, None)] * 3)
    wa = WhatsAppCloud(transport=transport, retries=2, retry_base_seconds=0)
    with pytest.raises(httpx.HTTPStatusError):
        await wa.send_text("919876543210", "hi")
    assert len(calls) == 3


def test_home_page_is_public_and_names_the_business(monkeypatch):
    from app import main
    from app.config import settings

    with TestClient(main.app) as client:
        r = client.get("/")
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]
        assert "<h1>Mannchaha</h1>" in r.text and 'href="/privacy"' in r.text
        assert "Message the Mannchaha WhatsApp number." in r.text  # no email set
        # Meta domain verification: the tag must be in the home page's <head>.
        head = r.text.split("</head>")[0]
        assert '<meta name="facebook-domain-verification" content="qdb06cq6ru8u9925p0rsm5h7kumz4y">' in head
        assert "facebook-domain-verification" not in client.get("/privacy").text

        monkeypatch.setattr(settings, "meta_domain_verification", "")
        assert "facebook-domain-verification" not in client.get("/").text

        monkeypatch.setattr(settings, "privacy_contact_email", "a<b>@example.com")
        monkeypatch.setattr(settings, "public_base_url", "https://example.in/")
        r = client.get("/")
        assert 'href="mailto:a&lt;b&gt;@example.com"' in r.text  # escaped
        assert 'href="https://app.example.in/"' in r.text


def test_privacy_page_is_public_and_names_contact(monkeypatch):
    from app import main
    from app.config import settings

    with TestClient(main.app) as client:
        r = client.get("/privacy")
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]
        assert "Privacy policy" in r.text and 'id="delete"' in r.text
        assert "Sarvam" in r.text and "Anthropic" in r.text  # processors are named
        assert "message to the Mannchaha WhatsApp number" in r.text  # no email set

        monkeypatch.setattr(settings, "privacy_contact_email", "a<b>@example.com")
        r = client.get("/privacy")
        assert 'href="mailto:a&lt;b&gt;@example.com"' in r.text  # escaped


def test_public_pages_share_the_responsive_light_and_dark_style():
    from app import main

    with TestClient(main.app) as client:
        for path in ("/", "/privacy", "/register"):
            r = client.get(path)
            assert 'name="viewport" content="width=device-width,initial-scale=1"' in r.text  # phone layout
            assert "@media (prefers-color-scheme:dark)" in r.text  # dark mode follows the device
            assert 'class="nav"' in r.text and 'href="/privacy"' in r.text
            assert "<script" not in r.text and "fonts.googleapis" not in r.text  # nothing third-party


def test_prod_compose_keeps_uploaded_files_on_the_backed_up_volume():
    # backend/.env is copied from a laptop (DATA_DIR=./data); compose must point DATA_DIR at the volume,
    # or files live in the container layer: lost on rebuild and missed by deploy/backup.sh.
    from pathlib import Path

    import yaml

    compose = yaml.safe_load((Path(__file__).resolve().parents[2] / "docker-compose.prod.yml").read_text())
    app = compose["services"]["app"]
    data_dir = app["environment"]["DATA_DIR"]
    assert f"appdata:{data_dir}" in app["volumes"]


def test_public_site_serves_its_icons():
    from app import main

    with TestClient(main.app) as client:
        for path, kind, magic in (("/favicon.ico", "image/x-icon", b"\x00\x00\x01\x00"),
                                  ("/apple-touch-icon.png", "image/png", b"\x89PNG"),
                                  ("/icon.svg", "image/svg+xml", b"<svg")):
            r = client.get(path)
            assert r.status_code == 200 and r.headers["content-type"].startswith(kind) and r.content.startswith(magic)
        page = client.get("/").text
        assert 'rel="icon" href="/favicon.ico"' in page and 'rel="apple-touch-icon"' in page


def test_register_page_links_to_whatsapp_with_the_signup_message(monkeypatch):
    from app import main
    from app.config import settings

    with TestClient(main.app) as client:
        assert 'href="/register"' in client.get("/").text  # hero, band, nav and footer
        monkeypatch.setattr(settings, "wa_display_number", "")
        r = client.get("/register")
        assert r.status_code == 200 and "opens soon" in r.text and "wa.me" not in r.text

        monkeypatch.setattr(settings, "wa_display_number", "+91 98765 43210")
        r = client.get("/register")
        assert 'href="https://wa.me/919876543210?text=Namaste%21%20Mujhe%20Mannchaha%20par' in r.text
        assert "+91 98765 43210" in r.text and "<svg" in r.text and "viewBox" in r.text  # QR for laptops
        monkeypatch.setattr(settings, "wa_display_number", "15558981806")
        assert "+1 555-898-1806" in client.get("/register").text
