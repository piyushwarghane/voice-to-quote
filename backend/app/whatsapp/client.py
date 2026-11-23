"""Thin WhatsApp Cloud API client. `Messenger` is the interface the app depends on, so tests and the
local simulator can swap in a fake."""

import logging
from pathlib import Path
from typing import Protocol

import httpx

from app.config import settings

log = logging.getLogger(__name__)

MAX_BODY = 1024  # WhatsApp interactive body limit


class Messenger(Protocol):
    async def send_text(self, to: str, text: str) -> None: ...

    async def send_buttons(self, to: str, body: str, buttons: list[tuple[str, str]]) -> None: ...

    async def send_document(self, to: str, path: Path, caption: str = "") -> None: ...

    async def download_media(self, media_id: str) -> tuple[bytes, str]: ...


class WhatsAppCloud:
    def __init__(self) -> None:
        self.base = f"https://graph.facebook.com/{settings.wa_api_version}"
        self.headers = {"Authorization": f"Bearer {settings.wa_access_token}"}

    async def _post_message(self, payload: dict) -> None:
        payload = {"messaging_product": "whatsapp", **payload}
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(f"{self.base}/{settings.wa_phone_number_id}/messages", headers=self.headers, json=payload)
        if r.status_code >= 400:
            log.error("WhatsApp send failed %s: %s", r.status_code, r.text[:500])
            r.raise_for_status()

    async def send_text(self, to: str, text: str) -> None:
        # WhatsApp text limit is 4096 chars
        for i in range(0, len(text), 4000):
            await self._post_message({"to": to, "type": "text", "text": {"body": text[i : i + 4000]}})

    async def send_buttons(self, to: str, body: str, buttons: list[tuple[str, str]]) -> None:
        if len(body) > MAX_BODY:
            await self.send_text(to, body)
            body = "Upar wala quote sahi hai?"
        await self._post_message(
            {
                "to": to,
                "type": "interactive",
                "interactive": {
                    "type": "button",
                    "body": {"text": body},
                    "action": {
                        "buttons": [{"type": "reply", "reply": {"id": bid, "title": title[:20]}} for bid, title in buttons[:3]]
                    },
                },
            }
        )

    async def send_document(self, to: str, path: Path, caption: str = "") -> None:
        async with httpx.AsyncClient(timeout=60) as c:
            with path.open("rb") as f:
                up = await c.post(
                    f"{self.base}/{settings.wa_phone_number_id}/media",
                    headers=self.headers,
                    data={"messaging_product": "whatsapp", "type": "application/pdf"},
                    files={"file": (path.name, f, "application/pdf")},
                )
        up.raise_for_status()
        media_id = up.json()["id"]
        await self._post_message(
            {"to": to, "type": "document", "document": {"id": media_id, "filename": path.name, "caption": caption}}
        )

    async def download_media(self, media_id: str) -> tuple[bytes, str]:
        async with httpx.AsyncClient(timeout=60) as c:
            meta = await c.get(f"{self.base}/{media_id}", headers=self.headers)
            meta.raise_for_status()
            info = meta.json()
            blob = await c.get(info["url"], headers=self.headers)
            blob.raise_for_status()
        return blob.content, info.get("mime_type", "application/octet-stream")
