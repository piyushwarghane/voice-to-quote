"""Thin WhatsApp Cloud API client. `Messenger` is the interface the app depends on, so tests and the
local simulator can swap in a fake."""

import asyncio
import logging
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.config import settings

log = logging.getLogger(__name__)

MAX_BODY = 1024  # WhatsApp interactive body limit


@dataclass(frozen=True)
class Doc:
    """A file to send. Bytes, not a path: PDFs live in object storage, not on this container's disk."""

    data: bytes
    filename: str
    mime: str = "application/pdf"


class Messenger(Protocol):
    async def send_text(self, to: str, text: str) -> None: ...

    async def send_buttons(
        self, to: str, body: str, buttons: list[tuple[str, str]], document: Doc | None = None
    ) -> None: ...

    async def send_document(self, to: str, doc: Doc, caption: str = "") -> None: ...

    async def send_image(self, to: str, doc: Doc, caption: str = "") -> None: ...

    async def upload_media(self, doc: Doc) -> str: ...

    async def send_template(self, to: str, name: str, language: str, components: list[dict]) -> str:
        """Send an approved template (required outside the 24 h window). Returns the wamid."""
        ...

    async def download_media(self, media_id: str) -> tuple[bytes, str]: ...


RETRY_STATUS = {429, 500, 502, 503, 504}


class WhatsAppCloud:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, retries: int = 3,
                 retry_base_seconds: float = 1.0) -> None:
        self.base = f"https://graph.facebook.com/{settings.wa_api_version}"
        self.headers = {"Authorization": f"Bearer {settings.wa_access_token}"}
        self.transport = transport  # tests inject httpx.MockTransport
        self.retries = retries
        self.retry_base_seconds = retry_base_seconds

    async def _request(self, method: str, url: str, *, what: str, timeout: float = 30, **kw) -> httpx.Response:
        """One Graph call, retried on rate limits / Meta-side errors / network blips (with backoff).
        Retrying a single send is far cheaper than the job queue re-running the whole conversation
        step (LLM call, new draft). 4xx other than 429 are our bug or bad input: not retried."""
        attempt = 0
        while True:
            delay = self.retry_base_seconds * 2 ** attempt
            try:
                async with httpx.AsyncClient(timeout=timeout, transport=self.transport) as c:
                    r = await c.request(method, url, headers=self.headers, **kw)
            except httpx.TransportError as e:
                if attempt >= self.retries:
                    raise
                log.warning("WhatsApp %s network error (%s), retrying", what, e)
            else:
                if r.status_code not in RETRY_STATUS or attempt >= self.retries:
                    if r.status_code >= 400:
                        log.error("WhatsApp %s failed %s: %s", what, r.status_code, r.text[:500])
                        r.raise_for_status()
                    return r
                log.warning("WhatsApp %s got %s, retrying", what, r.status_code)
                if r.headers.get("retry-after", "").isdigit():
                    delay = max(delay, float(r.headers["retry-after"]))
            attempt += 1
            await asyncio.sleep(min(delay, 30))

    async def _post_message(self, payload: dict) -> str:
        payload = {"messaging_product": "whatsapp", **payload}
        r = await self._request("POST", f"{self.base}/{settings.wa_phone_number_id}/messages", what="send",
                                json=payload)
        return (r.json().get("messages") or [{}])[0].get("id", "")

    async def send_text(self, to: str, text: str) -> None:
        # WhatsApp text limit is 4096 chars
        for i in range(0, len(text), 4000):
            await self._post_message({"to": to, "type": "text", "text": {"body": text[i : i + 4000]}})

    async def send_buttons(
        self, to: str, body: str, buttons: list[tuple[str, str]], document: Doc | None = None
    ) -> None:
        if len(body) > MAX_BODY:
            await self.send_text(to, body)
            body = "Upar wala draft sahi hai?"
        interactive: dict = {
            "type": "button",
            "body": {"text": body},
            "action": {
                "buttons": [{"type": "reply", "reply": {"id": bid, "title": title[:20]}} for bid, title in buttons[:3]]
            },
        }
        if document is not None:  # one message: PDF on top, buttons below
            media_id = await self.upload_media(document)
            interactive["header"] = {"type": "document", "document": {"id": media_id, "filename": document.filename}}
        await self._post_message({"to": to, "type": "interactive", "interactive": interactive})

    async def upload_media(self, doc: Doc) -> str:
        up = await self._request(
            "POST", f"{self.base}/{settings.wa_phone_number_id}/media", what="media upload", timeout=60,
            data={"messaging_product": "whatsapp", "type": doc.mime},
            files={"file": (doc.filename, doc.data, doc.mime)},
        )
        return up.json()["id"]

    async def send_document(self, to: str, doc: Doc, caption: str = "") -> None:
        media_id = await self.upload_media(doc)
        await self._post_message(
            {"to": to, "type": "document", "document": {"id": media_id, "filename": doc.filename, "caption": caption}}
        )

    async def send_image(self, to: str, doc: Doc, caption: str = "") -> None:
        media_id = await self.upload_media(doc)
        await self._post_message({"to": to, "type": "image", "image": {"id": media_id, "caption": caption}})

    async def send_template(self, to: str, name: str, language: str, components: list[dict]) -> str:
        return await self._post_message(
            {"to": to, "type": "template",
             "template": {"name": name, "language": {"code": language}, "components": components}}
        )

    async def download_media(self, media_id: str) -> tuple[bytes, str]:
        info = (await self._request("GET", f"{self.base}/{media_id}", what="media lookup")).json()
        # The download URL is short-lived and needs the same Bearer header (whatsapp-cloud-api skill)
        blob = await self._request("GET", info["url"], what="media download", timeout=60)
        return blob.content, info.get("mime_type", "application/octet-stream")
