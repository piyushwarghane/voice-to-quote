"""Fill a local database with a demo contractor so the dashboard has something to show.

    python -m scripts.seed_demo            # contractor +91 99999 00001
    python -m scripts.seed_demo --phone 9876543210

Runs the real conversation flow (pricing, GST, PDFs, milestones, invoices) with a scripted LLM and a
messenger that sends nothing, then back-dates the timestamps so the pilot metrics look realistic.
No network, no API keys. Log in to the dashboard with the same number: with ENVIRONMENT=dev and no
WA_ACCESS_TOKEN the login code is printed in the server log.
"""

import argparse
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from app.conversation import Conversation, Inbound
from app.db import SessionLocal, init_db
from app.models import Contractor, Milestone, Quote
from app.pipeline.phone import normalize_in_phone
from app.pipeline.schemas import Dimensions, ExtractedItem, Extraction, ReplyDecision
from app.ratecard import parse_rate_card_csv

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "rate_card_demo.csv"


def item(raw: str, desc: str, count=None, qty=None, unit=None, dims=None, rate=None) -> ExtractedItem:
    return ExtractedItem(raw_text=raw, description=desc, material=None, count=count, quantity=qty, quantity_unit=unit,
                         dims=Dimensions(length=dims[0], width=dims[1], height=None, unit=dims[2]) if dims else None,
                         rate_override=rate, notes=None)


JOBS = [
    # (customer, phone, site, items, story)
    ("Mr. Patil", "9876543210", "Baner, Pune", [
        item("kitchen base 12 running feet", "Modular kitchen base unit (BWP ply)", qty=12, unit="rft"),
        item("upar ke cabinet 10 feet", "Modular kitchen wall unit (BWP ply)", qty=10, unit="rft"),
        item("chaar light point", "Electrical point (new wiring)", count=4),
    ], "advance_paid"),
    ("Mrs. Deshmukh", "9822012345", "Kothrud, Pune", [
        item("teen khidki dedh by sava meter", "Aluminium sliding window", count=3, dims=(1.5, 1.2, "m")),
        item("grill bhi teeno pe", "MS safety grill", count=3, dims=(1.5, 1.2, "m")),
    ], "viewed"),
    ("Kulkarni ji", "9765432109", "Aundh, Pune", [
        item("wardrobe 7 by 8 feet", "Wardrobe (laminate finish)", count=1, dims=(7, 8, "ft")),
        item("POP 220 square feet", "False ceiling (gypsum)", qty=220, unit="sqft"),
    ], "confirmed"),
    ("Shinde Sir", "9890011223", "Wakad, Pune", [
        item("kitchen base 10 feet", "Modular kitchen base unit (BWP ply)", qty=10, unit="rft"),
        item("loft 8 feet", "Modular kitchen wall unit (BWP ply)", qty=8, unit="rft"),
    ], "stage_invoiced"),
    ("Mr. Joshi", "9011223344", "Hinjewadi, Pune", [
        item("5 kilowatt solar", "On-grid solar system", qty=5, unit="kw"),
    ], "accepted"),
    ("Mrs. Gokhale", "9960099887", "Panaji", [
        item("painting 900 square feet", "Wall painting (premium emulsion)", qty=900, unit="sqft"),
        item("ek jacuzzi", "Jacuzzi bathtub", count=1),  # not on the rate card: stays a draft with a question
    ], "draft"),
]


class Silent:
    """Messenger that records instead of sending."""

    def __init__(self):
        self.buttons: list[tuple[str, str]] = []
        self.n = 0

    async def send_text(self, to, text):
        pass

    async def send_buttons(self, to, body, buttons, document=None):
        self.buttons = buttons

    async def send_document(self, to, doc, caption=""):
        pass

    async def upload_media(self, doc):
        return "media-demo"

    async def send_template(self, to, name, language, components):
        self.n += 1
        return f"wamid.demo-{self.n}"

    async def download_media(self, media_id):
        raise RuntimeError("no media in the demo")


class Scripted:
    def __init__(self):
        self.next: Extraction | None = None

    async def extract(self, transcript, images, rate_card_names):
        return self.next

    async def interpret_reply(self, extraction, lines_summary, questions, reply):
        return ReplyDecision(intent="confirm", updated=None, reply_text=None)


async def seed(phone: str) -> None:
    init_db()
    with SessionLocal() as db:
        if db.scalar(select(Contractor).where(Contractor.wa_phone == phone)):
            sys.exit(f"Contractor +{phone} already exists. Use another --phone, or delete data/voicequote.db.")
        c = Contractor(wa_phone=phone, business_name="Sharma Interiors & Fabrication", owner_name="Rajesh Sharma",
                       address="Shop 4, Sai Complex, Baner Road, Pune 411045", gstin="27ABCDE1234F1Z5", state_code="27",
                       gst_scheme="regular", upi_vpa="sharmainteriors@okhdfcbank",
                       milestones=[{"name": "Advance", "percent": "40", "aliases": []},
                                   {"name": "Carcass", "percent": "40", "aliases": ["material", "carcass"]},
                                   {"name": "Handover", "percent": "20", "aliases": ["balance", "final"]}])
        db.add(c)
        db.flush()
        c.rate_items.extend(parse_rate_card_csv(SAMPLE.read_text(encoding="utf-8"), c.id))
        db.commit()

    wa, llm = Silent(), Scripted()
    convo = Conversation(wa, llm, transcribe=None)
    seq = 0

    async def say(sender: str, text: str | None = None, button: str | None = None):
        nonlocal seq
        seq += 1
        kind = "button" if button else "text"
        await convo.handle(Inbound(f"demo-{phone}-{seq}", sender, kind, text=text, button_id=button))

    def tap(prefix: str) -> str:
        bid = next(b for b, _ in wa.buttons if b.startswith(prefix))
        wa.buttons = []
        return bid

    now = datetime.now(timezone.utc)
    for i, (name, cust, site, items, story) in enumerate(JOBS):
        cust = normalize_in_phone(cust)
        llm.next = Extraction(customer_name=name, customer_phone=cust, site_address=site, site_state=None,
                              items=items, ambiguities=[])
        await say(phone, f"{name}, {site}")
        if story == "draft":
            continue
        await say(phone, "haan sahi hai")
        if story == "confirmed":
            continue
        await say(phone, button=tap("send:"))
        with SessionLocal() as db:
            q = db.scalars(select(Quote).where(Quote.contractor_id == c.id).order_by(Quote.id.desc())).first()
            token, qid = q.public_token, q.id
        if story == "viewed":
            with SessionLocal() as db:
                q = db.get(Quote, qid)
                q.status, q.viewed_at = "viewed", now - timedelta(hours=5)
                db.commit()
            continue
        await say(cust, button=f"accept:{token}")
        if story == "advance_paid":
            with SessionLocal() as db:
                ms = db.scalar(select(Milestone).where(Milestone.quote_id == qid, Milestone.seq == 1))
            await say(phone, button=f"msp:{ms.id}")
        if story == "stage_invoiced":
            await say(phone, f"{name.split()[0]} ka carcass ho gaya")
            if any(b.startswith("ms:") for b, _ in wa.buttons):
                await say(phone, button=tap("ms:"))
            await say(phone, button=tap("confirm:"))
            await say(phone, button=tap("send:"))

    # Spread the history over the last few weeks (oldest job first)
    with SessionLocal() as db:
        quotes = db.scalars(select(Quote).where(Quote.contractor_id == c.id).order_by(Quote.id)).all()
        for n, q in enumerate(quotes):
            start = now - timedelta(days=3 * (len(quotes) - n), hours=n)
            shift = start - q.created_at.replace(tzinfo=q.created_at.tzinfo or timezone.utc)
            for f in ("created_at", "sent_at", "viewed_at", "accepted_at", "paid_at"):
                v = getattr(q, f)
                if v is not None:
                    v = v.replace(tzinfo=v.tzinfo or timezone.utc)
                    # a few minutes from voice note to send, a day or two to accept
                    extra = {"sent_at": timedelta(minutes=4 + 3 * n), "accepted_at": timedelta(days=1, hours=n)}.get(f, timedelta())
                    setattr(q, f, v + shift + extra)
            for m in db.scalars(select(Milestone).where(Milestone.quote_id == q.id)):
                if m.paid_at:
                    m.paid_at = (q.accepted_at or now) + timedelta(days=2)
        db.commit()
        print(f"Seeded +{phone}: {len(quotes)} quotes/invoices, {len(JOBS)} customers, "
              f"{len(c.rate_items)} rate-card rows.")
    print("Start the API (uvicorn app.main:app) and the dashboard (cd ../dashboard && npm run dev),")
    print(f"then log in with {phone[2:]}: the code appears in the API log (ENVIRONMENT=dev, no WA_ACCESS_TOKEN).")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phone", default="9999900001")
    args = ap.parse_args()
    phone = normalize_in_phone(args.phone)
    if not phone:
        sys.exit("--phone must be an Indian mobile number")
    asyncio.run(seed(phone))


if __name__ == "__main__":
    main()
