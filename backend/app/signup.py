"""Contractor registration over WhatsApp, open to any number that is not a contractor or a customer.

One question at a time; the answers wait in a `Signup` row until the person confirms, then a `Contractor` is
created. Steps: business name → owner name → state → GST scheme (→ GSTIN) → UPI ID → summary.
The advance % is optional and not asked here: the contractor sets it later in the dashboard settings; until
then the customer is asked for one full payment.
Typing "cancel" at any step drops the half-finished registration. Validation reuses the dashboard's rules
(state codes, GSTIN shape and state prefix, UPI ID shape).
"""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Contractor, Signup
from app.payments.upi import valid_vpa
from app.pipeline.bill import clean_gstin, valid_gstin
from app.pipeline.states import state_code, state_name
from app.register import is_register_text
from app.whatsapp.client import Messenger

PREFIX = "su"  # button ids: su:yes, su:no, su:gst:<scheme>, su:ok, su:edit

SCHEME_LABELS = {"regular": "GST registered (regular)", "composition": "Composition scheme",
                 "unregistered": "GST registered nahi"}
CANCEL_RE = re.compile(r"^\s*(cancel|band\s*karo|rehne\s*do|stop|nahi\s*chahiye)\s*[.!]*\s*$", re.I)
SKIP_RE = re.compile(r"^\s*(skip|baad\s*mein|later|nahi\s*hai|abhi\s*nahi)\s*[.!]*\s*$", re.I)
MAX_NAME = 80

INTRO = (
    "🙏 Namaste! *Mannchaha* mein swagat hai.\n"
    "Main contractors ke liye WhatsApp pe kaam karta hoon: voice note se quotation, GST bill, "
    "customer ko bhejna aur payment ka hisaab.\n\n"
    "Kya aap contractor ke roop mein register karna chahte hain? (2 minute lagenge)"
)
DECLINED = ("Theek hai 🙏. Agar kisi contractor ne aapko quotation bheja hai, toh us message ke buttons "
            "(Accept / Question) use kijiye.")
CANCELLED = "❌ Registration cancel kar diya. Dobara shuru karne ke liye kuch bhi likhiye."

QUESTIONS = {
    "business": "1/5 🏢 Aapke *business ka naam* kya hai? (yeh quotation aur bill pe chhapega)\n_Jaise: Sharma Interiors_",
    "owner": "2/5 👤 Aapka *poora naam*?",
    "state": "3/5 📍 Aap kis *state* mein kaam karte hain?\n_Jaise: Maharashtra_",
    "gst": "4/5 🧾 Aapka *GST registration*?",
    "gstin": "🧾 Apna *GSTIN* bhejiye (15 characters).\n_Jaise: 27ABCDE1234F1Z5_",
    "upi": ("5/5 💳 Aapka *UPI ID*? Customer isi pe payment karega.\n_Jaise: sharma@okaxis_\n"
            "💡 *Business UPI ID* sabse achha chalta hai (PhonePe Business, Google Pay for Business, Paytm for "
            "Business, BharatPe: free). Personal UPI ID pe kuch apps link se payment rok dete hain; tab customer "
            "QR scan karke dega.\n"
            "(Abhi nahi hai toh *skip* likhiye.)"),
}


def summary(d: dict) -> str:
    lines = [
        "📋 *Check kijiye:*",
        f"🏢 Business: {d['business_name']}",
        f"👤 Naam: {d['owner_name']}",
        f"📍 State: {state_name(d['state_code'])}",
        f"🧾 GST: {SCHEME_LABELS[d['gst_scheme']]}" + (f" ({d['gstin']})" if d.get("gstin") else ""),
        f"💳 UPI: {d.get('upi_vpa') or '— (baad mein dashboard se daal sakte hain)'}",
    ]
    return "\n".join(lines)


async def ask(wa: Messenger, phone: str, step: str, data: dict) -> None:
    if step == "intro":
        await wa.send_buttons(phone, INTRO, [(f"{PREFIX}:yes", "✅ Register karo"), (f"{PREFIX}:no", "❌ Nahi")])
    elif step == "gst":
        await wa.send_buttons(phone, QUESTIONS["gst"], [
            (f"{PREFIX}:gst:regular", "GST registered"),
            (f"{PREFIX}:gst:composition", "Composition"),
            (f"{PREFIX}:gst:unregistered", "GST nahi hai"),
        ])
    elif step == "confirm":
        await wa.send_buttons(phone, summary(data), [(f"{PREFIX}:ok", "✅ Sahi hai"), (f"{PREFIX}:edit", "✏️ Dobara bharo")])
    else:
        await wa.send_text(phone, QUESTIONS[step])


async def handle(wa: Messenger, db: Session, phone: str, kind: str, text: str | None,
                 button_id: str | None) -> Contractor | None:
    """One message from a number that is neither a contractor nor a customer. Returns the new Contractor once
    registration completes (the caller then sends the how-to hint), else None."""
    su = db.scalar(select(Signup).where(Signup.wa_phone == phone))
    text = (text or "").strip()
    button = button_id or ""
    parts = button.split(":") if button.startswith(PREFIX + ":") else []

    if su is None:
        su = Signup(wa_phone=phone, step="intro", data={})
        db.add(su)
        db.commit()
        await ask(wa, phone, "intro", su.data)
        return None

    async def go(step: str, data: dict | None = None) -> None:
        if data is not None:
            su.data = data
        su.step = step
        db.commit()
        await ask(wa, phone, step, su.data)

    if kind == "text" and CANCEL_RE.match(text):
        db.delete(su)
        db.commit()
        await wa.send_text(phone, CANCELLED)
        return None

    step, data = su.step, dict(su.data or {})

    # The site's "Register" message sent again mid-way: ask the current question again (it is not an answer)
    if kind == "text" and is_register_text(text):
        await ask(wa, phone, step, data)
        return None

    # Buttons
    if parts:
        action = parts[1] if len(parts) > 1 else ""
        if step == "intro" and action == "yes":
            await go("business")
            return None
        if step == "intro" and action == "no":
            db.delete(su)
            db.commit()
            await wa.send_text(phone, DECLINED)
            return None
        if step == "gst" and action == "gst" and len(parts) == 3 and parts[2] in SCHEME_LABELS:
            data["gst_scheme"] = parts[2]
            if parts[2] == "unregistered":
                data["gstin"] = None
                await go("upi", data)
            else:
                await go("gstin", data)
            return None
        if step == "confirm" and action == "edit":
            await go("business", {})
            return None
        if step == "confirm" and action == "ok":
            return await _create(wa, db, su)
        # A stale or wrong button: repeat the current question.
        await ask(wa, phone, step, data)
        return None

    if kind != "text" or not text:
        prefix = "✍️ Registration ke liye kripya *likhkar* jawab dijiye."
        if step in ("intro", "gst", "confirm"):
            prefix = "👇 Kripya upar ke buttons mein se chuniye."
        await wa.send_text(phone, prefix)
        await ask(wa, phone, step, data)
        return None

    # Typed answers
    if step == "intro":
        # Any text before tapping a button: show the offer again (greetings, questions, a customer typing).
        await ask(wa, phone, "intro", data)
        return None
    if step in ("business", "owner"):
        if len(text) < 2 or len(text) > MAX_NAME or not re.search(r"\w", text):
            await wa.send_text(phone, f"⚠️ Naam 2 se {MAX_NAME} characters ka hona chahiye.")
            await ask(wa, phone, step, data)
            return None
        data["business_name" if step == "business" else "owner_name"] = re.sub(r"\s+", " ", text)
        await go("owner" if step == "business" else "state", data)
        return None
    if step == "state":
        code = state_code(text)
        if not code:
            await wa.send_text(phone, "⚠️ Yeh state samajh nahi aaya. Poora naam likhiye, jaise *Maharashtra* ya *Karnataka*.")
            return None
        data["state_code"] = code
        await go("gst", data)
        return None
    if step == "gst":
        await wa.send_text(phone, "👇 Kripya upar ke buttons mein se chuniye.")
        await ask(wa, phone, "gst", data)
        return None
    if step == "gstin":
        g = clean_gstin(text)
        if not g or not valid_gstin(g):
            await wa.send_text(phone, "⚠️ Yeh GSTIN sahi nahi lag raha. 15 characters ka hota hai, jaise *27ABCDE1234F1Z5*. "
                                      "Dobara check karke bhejiye.")
            return None
        if g[:2] != data.get("state_code"):
            await wa.send_text(phone, f"⚠️ Is GSTIN ke pehle do ank ({g[:2]}) aapke state "
                                      f"({state_name(data.get('state_code'))}, {data.get('state_code')}) se match nahi karte.\n"
                                      "Sahi GSTIN bhejiye, ya *cancel* likhkar dobara shuru kijiye.")
            return None
        data["gstin"] = g
        await go("upi", data)
        return None
    if step == "upi":
        if SKIP_RE.match(text):
            data["upi_vpa"] = None
        elif valid_vpa(text.replace(" ", "")):
            data["upi_vpa"] = text.replace(" ", "").lower()
        else:
            await wa.send_text(phone, "⚠️ UPI ID aisa dikhta hai: *naam@bank* (jaise sharma@okaxis). Dobara bhejiye, ya *skip* likhiye.")
            return None
        await go("confirm", data)
        return None
    if step == "confirm":
        await wa.send_text(phone, "👇 Sahi hai toh *✅ Sahi hai* dabaiye, warna *✏️ Dobara bharo*.")
        await ask(wa, phone, "confirm", data)
        return None
    # Unknown step (e.g. "advance" from an older version's row): start the questions again.
    await go("business", {})
    return None


async def _create(wa: Messenger, db: Session, su: Signup) -> Contractor | None:
    d = dict(su.data or {})
    required = ("business_name", "owner_name", "state_code", "gst_scheme")
    if any(not d.get(k) for k in required):
        su.step, su.data = "business", {}
        db.commit()
        await wa.send_text(su.wa_phone, "⚠️ Kuch jawab chhoot gaye. Shuru se bhariye.")
        await ask(wa, su.wa_phone, "business", {})
        return None
    existing = db.scalar(select(Contractor).where(Contractor.wa_phone == su.wa_phone))
    if existing is not None:  # a double tap on ✅, or created meanwhile by an admin
        db.delete(su)
        db.commit()
        return None
    c = Contractor(
        wa_phone=su.wa_phone,
        business_name=d["business_name"],
        owner_name=d["owner_name"],
        state_code=d["state_code"],
        gst_scheme=d["gst_scheme"],
        gstin=d.get("gstin") or None,
        upi_vpa=d.get("upi_vpa") or None,
        advance_percent=None,  # optional; set later in the dashboard settings
    )
    db.add(c)
    db.delete(su)
    db.commit()
    await wa.send_text(
        su.wa_phone,
        f"✅ *Registration ho gaya!* {c.business_name} ab Mannchaha pe hai.\n\n"
        "📒 *Pehle apna rate card bhejiye:* apni rate list ya purane quotation ki photo/PDF bhejkar "
        "*rate card banao* likhiye. Main items aur rate padhkar aapse confirm karunga.\n"
        "(Ya dashboard pe CSV daal sakte hain: app.mannchaha.com)\n\n"
        "💰 Advance lete hain? Dashboard ke *Settings* mein advance % daal dijiye (optional). "
        "Tab tak customer se poora payment ek saath manga jayega.",
    )
    return c
