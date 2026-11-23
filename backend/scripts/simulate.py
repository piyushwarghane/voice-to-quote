"""Try the quote flow in your terminal, without WhatsApp. Uses real Claude (needs ANTHROPIC_API_KEY).

    python -m scripts.simulate

Type a site note in Hinglish (as if it were a transcribed voice note), then reply to the read-back.
Commands:  /photo <path>   attach a site photo      /audio <path>   transcribe a voice file (needs SARVAM_API_KEY)
           /confirm        press the first button (✅ Sahi hai / 📤 Customer ko bhejo)
           /accept         act as the customer: tap Accept on the last quote_sent template
           /customer <msg> act as the customer: send a text message            /quit
Mention a 10-digit customer number in the note (or type it after confirming) to test sending.
"""

import asyncio
import shutil
import sys
from pathlib import Path

from sqlalchemy import select

from app.config import settings
from app.conversation import Conversation, Inbound
from app.db import SessionLocal, init_db
from app.models import Contractor
from app.pipeline.llm import ClaudeLLM
from app.pipeline.stt import transcribe
from app.ratecard import parse_rate_card_csv
from app.whatsapp.client import Doc

PHONE = "919999900000"
SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "rate_card_demo.csv"


class ConsoleMessenger:
    def __init__(self) -> None:
        self.last_buttons: list[tuple[str, str]] = []
        self.last_template: tuple[str, list[dict]] | None = None  # (customer phone, components)

    @staticmethod
    def _who(to: str) -> str:
        return "🤖" if to == PHONE else f"🤖 → customer +{to}:"

    async def send_text(self, to: str, text: str) -> None:
        print(f"\n{self._who(to)} {text}\n")

    @staticmethod
    def _save(doc: Doc) -> Path:
        """Write the PDF somewhere you can open it (the app itself keeps it in app.storage)."""
        out = settings.data_dir / "sim-pdfs" / doc.filename
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(doc.data)
        return out.resolve()

    async def send_buttons(self, to: str, body: str, buttons: list[tuple[str, str]], document: Doc | None = None) -> None:
        self.last_buttons = buttons
        doc = f"   📄 PDF: {self._save(document)}\n" if document else ""
        print(f"\n🤖 {body}\n{doc}   [buttons: {' | '.join(t for _, t in buttons)}]  (type /confirm)\n")

    async def send_document(self, to: str, doc: Doc, caption: str = "") -> None:
        print(f"\n🤖 📄 {caption}\n   PDF: {self._save(doc)}\n")

    async def upload_media(self, doc: Doc) -> str:
        return f"sim-media-{doc.filename}"

    async def send_template(self, to: str, name: str, language: str, components: list[dict]) -> str:
        self.last_template = (to, components)
        body = [p["text"] for c in components if c["type"] == "body" for p in c["parameters"]]
        hint = "  (type /accept)" if name == "quote_sent" else ""
        print(f"\n{self._who(to)} [template {name}/{language}] {' | '.join(body)}{hint}\n")
        return f"wamid.sim-{name}-{to}"

    async def download_media(self, media_id: str) -> tuple[bytes, str]:
        p = Path(media_id)
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".ogg": "audio/ogg",
                ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav"}.get(p.suffix.lower(), "application/octet-stream")
        return p.read_bytes(), mime


def ensure_demo_contractor() -> None:
    with SessionLocal() as db:
        if db.scalar(select(Contractor).where(Contractor.wa_phone == PHONE)):
            return
        c = Contractor(wa_phone=PHONE, business_name="Shree Ganesh Interiors & Fabrication", owner_name="Demo",
                       address="Shop 4, Kothrud, Pune 411038", gstin="27ABCDE1234F1Z5", state_code="27",
                       gst_scheme="regular", upi_vpa="shreeganesh@upi")
        db.add(c)
        db.flush()
        c.rate_items.extend(parse_rate_card_csv(SAMPLE.read_text(encoding="utf-8"), c.id))
        db.commit()
        print(f"Created demo contractor with {len(c.rate_items)} rate-card items.")


async def main() -> None:
    init_db()
    ensure_demo_contractor()
    wa = ConsoleMessenger()
    convo = Conversation(wa, ClaudeLLM(), transcribe)
    print(__doc__)
    n = 0
    while True:
        try:
            line = input("👷 > ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            continue
        n += 1
        mid = f"sim-{n}"
        if line == "/quit":
            break
        if line == "/accept":
            if not wa.last_template:
                print("(no quote sent to a customer yet)")
                continue
            to, comps = wa.last_template
            payload = next(c["parameters"][0]["payload"] for c in comps if c.get("sub_type") == "quick_reply")
            await convo.handle(Inbound(mid, to, "button", button_id=payload))
        elif line.startswith("/customer "):
            if not wa.last_template:
                print("(no quote sent to a customer yet)")
                continue
            await convo.handle(Inbound(mid, wa.last_template[0], "text", text=line.partition(" ")[2]))
        elif line == "/confirm":
            if not wa.last_buttons:
                print("(no buttons to press)")
                continue
            await convo.handle(Inbound(mid, PHONE, "button", button_id=wa.last_buttons[0][0]))
        elif line.startswith("/photo ") or line.startswith("/audio "):
            cmd, _, p = line.partition(" ")
            p = p.strip().strip('"')
            if not Path(p).exists():
                print("file not found")
                continue
            kind = "image" if cmd == "/photo" else "audio"
            await convo.handle(Inbound(mid, PHONE, kind, media_id=p))
        else:
            await convo.handle(Inbound(mid, PHONE, "text", text=line))


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    if not shutil.which("ffmpeg"):
        print("(ffmpeg not found: /audio sends files unsplit)")
    print(f"Data dir: {settings.data_dir.resolve()}")
    asyncio.run(main())
